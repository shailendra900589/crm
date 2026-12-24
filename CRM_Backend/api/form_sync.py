"""Single write path for BDM form answers → Lead.custom_data + FormSubmission + verification."""

from __future__ import annotations

import re

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from .models import CustomForm, FormSubmission, FormSubmissionHistory, Lead, LeadDocument

# Only exact demo seed patterns — never wipe real BDM answers
_SEED_GST_RE = re.compile(r"^GST\d{1,4}000$", re.I)


def is_seed_junk_value(field_id: str, value) -> bool:
    """True only for classic demo placeholders (GST4000 / Retail on seed fields)."""
    if value in (None, "", [], {}):
        return False
    fid = (field_id or "").lower()
    s = str(value).strip()
    # Exact seed GST pattern only (GST1000, GST4000, …) — not real GSTINs
    if _SEED_GST_RE.match(s):
        return True
    # Seed business_type default
    if fid in ("business_type", "business") and s.lower() == "retail":
        return True
    # Mobile/phone field wrongly holding seed "Retail"
    if ("mobile" in fid or "phone" in fid) and s.lower() == "retail":
        return True
    return False


def scrub_seed_form_junk(lead: Lead, *, sync_submission: bool = True) -> bool:
    """
    Remove ONLY demo seed placeholder values from lead.custom_data.
    Never deletes a key just because it is named gst_number/business_type —
    Amazon forms reuse those field_ids with real Merchant Name / Mobile data.
    """
    data = dict(lead.custom_data or {})
    if not data:
        return False
    changed = False
    for key in list(data.keys()):
        if is_seed_junk_value(key, data.get(key)):
            data.pop(key, None)
            changed = True
    if not changed:
        return False
    lead.custom_data = data
    lead.save(update_fields=["custom_data", "updated_at"])
    if sync_submission:
        form = project_form_for_lead(lead)
        if form:
            FormSubmission.objects.filter(lead=lead, custom_form=form).update(answers=data)
    return True


def project_form_for_lead(lead: Lead) -> CustomForm | None:
    form = getattr(lead.project, "custom_form", None)
    if form is None:
        form = CustomForm.objects.filter(project=lead.project, is_active=True).first()
    return form


def _normalize_answers_to_field_ids(answers: dict | None, schema: list) -> dict:
    """Map answers keyed by label / slug back onto schema field_ids."""
    if not answers:
        return {}
    by_id = {f.get("field_id"): f for f in schema if f.get("field_id")}
    by_label = {}
    by_slug = {}
    for f in schema:
        fid = f.get("field_id")
        if not fid:
            continue
        label = (f.get("label") or "").strip()
        if label:
            by_label[label.lower()] = fid
        by_slug[slugify(label) or fid] = fid
        by_slug[fid.lower()] = fid

    out = {}
    for key, val in answers.items():
        k = str(key)
        if parse_option_capture_key(k):
            out[k] = "" if val in (None, "") else val
            continue
        if val in (None, ""):
            continue
        if k in by_id:
            out[k] = val
            continue
        fid = by_label.get(k.lower()) or by_slug.get(slugify(k)) or by_slug.get(k.lower())
        if fid:
            out[fid] = val
        else:
            # Keep unknown keys (won't hurt); sync will filter to schema when possible
            out[k] = val
    return out


def form_product(answers, schema):
    """Extract only an explicit product selection, never infer it from a project."""
    if not isinstance(answers, dict):
        return ""
    keys = [f.get("field_id") for f in schema or [] if isinstance(f, dict)
            and slugify(f.get("label") or "") in ("product", "product-name", "selected-product")]
    for key in [*keys, "product_name", "product", "product_id"]:
        value = answers.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("id")
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value if v)
        if type(value) in (str, int) and str(value).strip():
            return str(value).strip()
    return ""


def lead_product_name(lead, sub):
    if lead.product_id:
        return lead.product.name
    answers = resolved_answers(lead, sub) if sub else lead.custom_data
    form = sub.custom_form if sub else getattr(lead.project, "custom_form", None)
    value = form_product(answers, form.schema if form else [])
    if value.isdecimal() and len(value) < 19:
        return next((item.name for item in lead.project.products.all() if item.pk == int(value)), None)
    return value or None


def resolved_answers(lead, submission=None, form=None):
    """Read through partial legacy photo snapshots without rewriting audit data."""
    if submission and submission.lead_id != lead.pk:
        submission = None
    if submission is not None and hasattr(submission, "_display_answers"):
        return submission._display_answers
    form = form or (submission.custom_form if submission else project_form_for_lead(lead))
    schema = [f for f in (form.schema if form else []) or [] if isinstance(f, dict) and f.get("field_id")]
    result = {}

    def fill(source):
        if not isinstance(source, dict):
            return
        normalized = _normalize_answers_to_field_ids(source, schema)
        # Older mobile clients also used lower_snake_case labels as keys.
        labels = {slugify(f.get("label") or ""): f["field_id"] for f in schema}
        ids = {f["field_id"] for f in schema}
        for key in list(normalized):
            if key not in ids and not parse_option_capture_key(key):
                slug = slugify(key.replace("_", " "))
                if slug and slug in labels:
                    normalized.setdefault(labels[slug], normalized.pop(key))
        # Exact IDs take precedence over any old label keys.
        for field in schema:
            fid = field["field_id"]
            if fid in source:
                normalized[fid] = source[fid]
        for key, value in normalized.items():
            if value not in (None, "", [], {}) and not (isinstance(value, str) and not value.strip()):
                result.setdefault(key, value)

    if submission:
        fill(submission.answers)
    fill(lead.custom_data)
    if submission:
        submission._merchant_profile_fields = []
        # Only consult the latest intentional save, never older edits or unsubmitted photos.
        text_ids = {f["field_id"] for f in schema if f.get("type") not in ("file", "step_break")}
        if not text_ids.intersection(result):
            if hasattr(submission, "_saved_snapshot"):
                snapshot = submission._saved_snapshot
            else:
                snapshot = submission.history.exclude(
                    action__in=["file_upload", "document_upload"]
                ).order_by("-submitted_at", "-id").values_list("answers", flat=True).first()
            fill(snapshot)
        # A legacy photo-only record can still have an independently saved merchant.
        if not text_ids.intersection(result):
            merchant = lead.merchant
            identity = {
                "merchant name": merchant.name, "merchant contact number": merchant.mobile,
                "merchant mobile number": merchant.mobile, "merchant mobile": merchant.mobile,
                "mobile": merchant.mobile, "mobile number": merchant.mobile,
                "shop name": merchant.brand_name, "city": merchant.city,
            }
            for field in schema:
                label = re.sub(r"[^a-z0-9]+", " ", str(field.get("label") or "").lower()).strip()
                if field.get("type") not in ("file", "step_break") and identity.get(label) and field["field_id"] not in result:
                    result[field["field_id"]] = identity[label]
                    submission._merchant_profile_fields.append(field["field_id"])
        submission._display_answers = result
    return result


CAPTURE_MARK = "__date__"
CAPTURE_KINDS = {"date", "datetime", "time"}


def option_capture_key(field_id: str, option: str) -> str:
    return f"{field_id}{CAPTURE_MARK}{option}"


def parse_option_capture_key(key: str):
    if not isinstance(key, str):
        return None
    idx = key.find(CAPTURE_MARK)
    if idx <= 0:
        return None
    field_id = key[:idx]
    option = key[idx + len(CAPTURE_MARK) :]
    if not field_id or option == "":
        return None
    return field_id, option


def selected_options_for_field(field: dict, answers: dict) -> list[str]:
    fid = field.get("field_id")
    raw = answers.get(fid) if fid else None
    if field.get("type") == "multiselect":
        return [str(x) for x in raw] if isinstance(raw, list) else []
    if raw is None or raw == "":
        return []
    return [str(raw)]


def iter_active_captures(field: dict, answers: dict):
    field_id = field.get("field_id")
    if not field_id:
        return
    selected = set(selected_options_for_field(field, answers))
    for rule in field.get("option_rules") or []:
        kind = rule.get("capture") or ""
        option = rule.get("option")
        if kind not in CAPTURE_KINDS or option not in selected:
            continue
        yield rule, kind, option_capture_key(field_id, option)


def capture_answer_label(rule: dict, option: str) -> str:
    custom = (rule.get("capture_label") or "").strip()
    return custom or f"Date for {option}"


def capture_display_label(schema, key: str) -> str | None:
    parsed = parse_option_capture_key(key)
    if not parsed:
        return None
    field_id, option = parsed
    for field in schema or []:
        if field.get("field_id") != field_id:
            continue
        parent = field.get("label") or field_id
        for rule in field.get("option_rules") or []:
            if rule.get("option") != option:
                continue
            custom = (rule.get("capture_label") or "").strip()
            return f"{parent} · {custom}" if custom else f"{parent} · {option}"
        return f"{parent} · {option}"
    return None


def validate_option_captures(field: dict, answers: dict) -> list[str]:
    from datetime import datetime

    errors = []
    for rule, kind, key in iter_active_captures(field, answers):
        raw = answers.get(key)
        label = capture_answer_label(rule, rule.get("option") or "")
        empty = raw is None or (isinstance(raw, str) and not str(raw).strip())
        required = rule.get("capture_required")
        if required is None:
            required = True
        if empty:
            if required:
                errors.append(f"{label} is required")
            continue
        text = str(raw).strip()
        try:
            if kind == "date":
                datetime.strptime(text, "%Y-%m-%d")
            elif kind == "time":
                datetime.strptime(text, "%H:%M")
            else:
                datetime.strptime(text[:16], "%Y-%m-%dT%H:%M")
        except ValueError:
            errors.append(f"{label} must be a valid date")
    return errors


def prune_inactive_option_captures(schema, answers: dict) -> dict:
    if not isinstance(answers, dict):
        return answers
    out = dict(answers)
    for field in schema or []:
        fid = field.get("field_id")
        if not fid or fid not in out:
            continue
        prefix = f"{fid}{CAPTURE_MARK}"
        active = {key for _rule, _kind, key in iter_active_captures(field, out)}
        for key in list(out.keys()):
            if isinstance(key, str) and key.startswith(prefix) and key not in active:
                out.pop(key, None)
    return out


def merge_form_answers(lead: Lead, answers: dict | None, form: CustomForm | None = None) -> dict:
    """Merge incoming answers with existing custom_data; preserve prior file URLs; drop seed junk only."""
    form = form or project_form_for_lead(lead)
    raw_schema = (form.schema if form else None) or []
    schema: list[dict] = [f for f in raw_schema if isinstance(f, dict)] if isinstance(raw_schema, list) else []
    schema_ids = {f.get("field_id") for f in schema if f.get("field_id")}

    incoming = _normalize_answers_to_field_ids(answers, schema)
    merged = dict(lead.custom_data or {})

    # Strip only placeholder junk from existing data
    for key in list(merged.keys()):
        if is_seed_junk_value(key, merged.get(key)):
            merged.pop(key, None)

    merged.update(incoming)

    # Keep a schedule date already saved when this submit left that key out.
    for field in schema:
        for _rule, _kind, key in iter_active_captures(field, merged):
            if key in incoming:
                continue
            prev = (lead.custom_data or {}).get(key)
            if prev not in (None, "", [], {}):
                merged[key] = prev

    # Preserve prior file URLs if omitted on re-submit
    for f in schema:
        if f.get("type") == "file" and f.get("field_id"):
            fid = f["field_id"]
            if not merged.get(fid) and (lead.custom_data or {}).get(fid):
                prev = lead.custom_data[fid]
                if not is_seed_junk_value(fid, prev):
                    merged[fid] = prev

    # Drop leftover seed junk after merge
    for key in list(merged.keys()):
        if is_seed_junk_value(key, merged.get(key)):
            merged.pop(key, None)

    # If schema is known, keep schema fields (+ media URLs). Never drop non-empty user answers
    # that match schema. Orphan keys outside schema are kept if they look like real fills
    # (helps when Admin recently changed field_ids).
    if schema_ids:
        active_captures = set()
        for field in schema:
            for _rule, _kind, key in iter_active_captures(field, merged):
                active_captures.add(key)
        cleaned = {}
        for k, v in merged.items():
            if v in (None, "", [], {}):
                continue
            if is_seed_junk_value(k, v):
                continue
            if k in schema_ids or k in active_captures:
                cleaned[k] = v
            elif isinstance(v, str) and ("/media/" in v or v.startswith("http")):
                cleaned[k] = v
            elif k in incoming:
                # Explicitly submitted — keep even if schema drifted
                cleaned[k] = v
        merged = cleaned
    if schema:
        merged = prune_inactive_option_captures(schema, merged)
    return merged


def answer_preview(answers: dict | None, schema: list | None = None, limit: int = 8) -> list[dict]:
    """Human-readable snippets for dashboards / verification desk."""
    answers = answers or {}
    schema = schema or []
    labels = {f.get("field_id"): (f.get("label") or f.get("field_id") or "") for f in schema if f.get("field_id")}
    types = {f.get("field_id"): f.get("type") for f in schema if f.get("field_id")}
    items = []
    for key, val in answers.items():
        if parse_option_capture_key(key):
            continue
        if val in (None, "", [], {}):
            continue
        if is_seed_junk_value(key, val):
            continue
        label = labels.get(key) or str(key).replace("_", " ").title()
        ftype = types.get(key)
        if ftype == "file" or (
            isinstance(val, str)
            and (val.startswith("http://") or val.startswith("https://") or val.startswith("/media/"))
        ):
            display = "File uploaded"
        elif isinstance(val, (list, dict)):
            display = str(val)[:80]
        else:
            display = str(val)[:80]
        items.append({"field_id": key, "label": label, "value": display})
        if len(items) >= limit:
            break
    for key, val in answers.items():
        if val in (None, "", [], {}):
            continue
        cap_label = capture_display_label(schema, key)
        if not cap_label:
            continue
        if isinstance(val, str):
            display = val.replace("T", " ")[:16]
        else:
            display = str(val)[:80]
        items.append({"field_id": key, "label": cap_label, "value": display})
    return items


def _apply_submission_location(sub: FormSubmission, location: dict | None, update_fields: list[str] | None = None):
    if not isinstance(location, dict):
        return
    lat = location.get("latitude")
    lng = location.get("longitude")
    if lat is None or lng is None:
        return
    from .geo import parse_captured_datetime

    sub.latitude = lat
    sub.longitude = lng
    sub.location_accuracy = location.get("accuracy")
    if location.get("address"):
        sub.location_address = str(location["address"])[:300]
    if location.get("city"):
        sub.location_city = str(location["city"])[:120]
    if location.get("state"):
        sub.location_state = str(location["state"])[:120]
    sub.location_source = str(location.get("source") or "gps")[:32]
    sub.location_captured_at = parse_captured_datetime(location.get("captured_at"))
    if update_fields is not None:
        for col in (
            "latitude",
            "longitude",
            "location_accuracy",
            "location_address",
            "location_city",
            "location_state",
            "location_source",
            "location_captured_at",
        ):
            if col not in update_fields:
                update_fields.append(col)


@transaction.atomic
def sync_lead_form_data(
    lead: Lead,
    answers: dict | None = None,
    *,
    actor=None,
    form: CustomForm | None = None,
    bump_submitted_at: bool = True,
    ensure_verification: bool = True,
    mark_docs_pending: bool = True,
    preserve_submitter: bool = False,
    action: str = FormSubmissionHistory.Action.SUBMITTED,
    meta: dict | None = None,
    location: dict | None = None,
) -> FormSubmission | None:
    """
    Persist form answers end-to-end without losing who originally submitted & when:
      Lead.custom_data ← merged answers
      FormSubmission ← create or update while preserving first_submitted_* (and submitted_* on admin/ops edits)
      FormSubmissionHistory ← append-only audit snapshot
      VerificationWork ← open/update queue item
    """
    form = form or project_form_for_lead(lead)
    if not form:
        if answers is not None:
            lead.custom_data = merge_form_answers(lead, answers, None)
            lead.save(update_fields=["custom_data", "updated_at"])
        return None

    # Photo processing may outlast another save. Serialize writes and read the
    # current answers only after acquiring the lead lock.
    lead.custom_data = Lead.objects.select_for_update().values_list("custom_data", flat=True).get(pk=lead.pk)
    existing = FormSubmission.objects.filter(lead=lead, custom_form=form).first()
    old_answers = dict(lead.custom_data) if isinstance(lead.custom_data, dict) else {}
    if action == FormSubmissionHistory.Action.FILE_UPLOAD:
        # A file upload is a one-field patch, never a full form submission.
        # Preserve even legacy keys and answers absent from a partial lead cache.
        merged = dict(existing.answers) if existing and isinstance(existing.answers, dict) else {}
        for key, value in old_answers.items():
            if key not in merged or value not in (None, "", [], {}):
                merged[key] = value
        field_id = meta["field_id"]
        merged[field_id] = answers[field_id]
    else:
        merged = merge_form_answers(lead, answers if answers is not None else old_answers, form)
    lead.custom_data = merged
    lead.save(update_fields=["custom_data", "updated_at"])

    effective_actor = actor or getattr(lead, "bdm", None)
    now = timezone.now()
    prev_answers = None

    if existing is None:
        sub = FormSubmission(
            lead=lead,
            custom_form=form,
            submitted_by=effective_actor,
            first_submitted_by=effective_actor,
            last_updated_by=effective_actor,
            answers=merged,
            submitted_at=now,
            first_submitted_at=now,
        )
        _apply_submission_location(sub, location)
        sub.save()
        created = True
    else:
        created = False
        sub = existing
        prev_answers = dict(existing.answers or {}) if isinstance(existing.answers, dict) else None
        sub.answers = merged
        update_fields = ["answers"]
        if not sub.first_submitted_by_id and (sub.submitted_by_id or effective_actor):
            sub.first_submitted_by = sub.submitted_by or effective_actor
            update_fields.append("first_submitted_by")
        if not sub.first_submitted_at and sub.submitted_at:
            sub.first_submitted_at = sub.submitted_at
            update_fields.append("first_submitted_at")
        if effective_actor:
            sub.last_updated_by = effective_actor
            update_fields.append("last_updated_by")
        if not preserve_submitter:
            if effective_actor and sub.submitted_by_id != getattr(effective_actor, "id", None):
                sub.submitted_by = effective_actor
                update_fields.append("submitted_by")
            if bump_submitted_at:
                sub.submitted_at = now
                update_fields.append("submitted_at")
        # Save/refresh submission GPS if supplied (preserve existing GPS when desktop/admin edits without location)
        if location and location.get("latitude") is not None and location.get("longitude") is not None:
            if not preserve_submitter or sub.latitude is None or sub.longitude is None:
                _apply_submission_location(sub, location, update_fields=update_fields)
        sub.save(update_fields=update_fields)

    history_meta = dict(meta or {})
    if location and location.get("latitude") is not None and location.get("longitude") is not None:
        history_meta.setdefault(
            "location",
            {
                "latitude": float(location["latitude"]),
                "longitude": float(location["longitude"]),
                "accuracy": location.get("accuracy"),
                "address": location.get("address") or "",
                "city": location.get("city") or "",
                "state": location.get("state") or "",
                "source": location.get("source") or "gps",
            },
        )

    answers_changed = True if created else (merged != prev_answers)
    if created or action == FormSubmissionHistory.Action.SUBMITTED or answers_changed or history_meta.get("location"):
        FormSubmissionHistory.objects.create(
            submission=sub,
            lead=lead,
            custom_form=form,
            submitted_by=effective_actor,
            action=action,
            answers=merged,
            submitted_at=now,
            meta=history_meta,
        )

    if mark_docs_pending:
        raw_schema = (form.schema if form else None) or []
        schema: list[dict] = [f for f in raw_schema if isinstance(f, dict)] if isinstance(raw_schema, list) else []
        has_files = any(f.get("type") == "file" and merged.get(f.get("field_id")) for f in schema)
        doc, _ = LeadDocument.objects.get_or_create(lead=lead)
        if has_files or doc.gst_file or doc.pan_file or doc.cheque_file:
            doc.verification_status = LeadDocument.VerificationStatus.PENDING
            doc.verified_by = None
            doc.save(update_fields=["verification_status", "verified_by"])

    if ensure_verification:
        from .workflow_views import ensure_verification_work_for_submission

        ensure_verification_work_for_submission(lead, sub, actor=effective_actor)

    return sub
