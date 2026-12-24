from datetime import date, datetime, time, timedelta
import json
import os
import re
from urllib.parse import unquote, urlsplit

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Count, F, Max, Q
from django.db.models.functions import TruncWeek
from django.http import FileResponse
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    BulkUploadJob,
    CustomForm,
    FormSubmission,
    FormSubmissionHistory,
    Lead,
    LeadDocument,
    LeadVisit,
    Merchant,
    Notification,
    Product,
    Project,
    SalesTarget,
    Team,
    VerificationWork,
)
from .permissions import (
    build_me_payload,
    can_assign_visits,
    can_deactivate_user,
    can_delete_leads,
    can_manage_merchants,
    can_manage_team,
    can_manage_team_members,
    can_manage_user,
    can_reassign_leads,
    can_reassign_to,
    find_duplicate_leads,
    get_descendant_ids,
    is_admin,
    is_company_admin,
    is_manager_or_admin,
    is_superadmin,
    leads_for_user,
    project_ids_for_user,
    aggregate_money_metrics,
    projects_for_user,
    teams_for_user,
    user_can_access_project,
    user_can_access_project_form,
    users_for_user,
    effective_form_schema,
    validate_form_answers,
    validate_single_file_field,
    my_assigned_visits,
    visits_for_user,
)
from .serializers import (
    BulkUploadJobSerializer,
    CustomFormSerializer,
    FormSubmissionHistorySerializer,
    FormSubmissionSerializer,
    LeadCreateSerializer,
    LeadDocumentSerializer,
    LeadSerializer,
    LeadUpdateSerializer,
    LeadVisitSerializer,
    MerchantSerializer,
    NotificationSerializer,
    ProjectSerializer,
    ProductSerializer,
    SalesTargetSerializer,
    TeamSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
    VerificationWorkSerializer,
)
from .tasks import generate_bulk_template, process_bulk_upload

User = get_user_model()


def _parse_int(value, name: str):
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError({name: f"Invalid integer value for '{name}'."})


def _parse_date(value, name: str):
    if value in (None, ""):
        return None
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValidationError({name: f"'{name}' must be in YYYY-MM-DD format."})


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _apply_local_date_range(qs, field: str, d_from: date | None, d_to: date | None):
    """Filter a DateTimeField cleanly against Asia/Kolkata local calendar dates."""
    tz = timezone.get_current_timezone()
    if d_from is not None:
        start = timezone.make_aware(datetime.combine(d_from, time.min), tz)
        qs = qs.filter(**{f"{field}__gte": start})
    if d_to is not None:
        end_excl = timezone.make_aware(datetime.combine(d_to + timedelta(days=1), time.min), tz)
        qs = qs.filter(**{f"{field}__lt": end_excl})
    return qs


def filter_by_project(request, qs, *, field="project_id"):
    """
    Scope queryset to the caller's hierarchy projects, then optional ?project=.
    Non-admins cannot request a project outside their assigned/inherited scope.
    """
    user = request.user
    allowed = project_ids_for_user(user)
    if allowed is not None:
        if not allowed:
            return qs.none()
        qs = qs.filter(**{f"{field}__in": allowed})

    project_id = request.query_params.get("project")
    if project_id:
        pid = _parse_int(project_id, "project")
        if allowed is not None and pid not in allowed:
            return qs.none()
        qs = qs.filter(**{field: pid})
    return qs


_RANGE_PRESETS = {"today", "yesterday", "7d", "week", "30d", "this_month", "month", "last_month"}


def _resolve_date_window(request):
    """Parse explicit date params or named presets into calendar date bounds."""
    today = timezone.localdate()
    date_from = _parse_date(request.query_params.get("from"), "from")
    date_to = _parse_date(request.query_params.get("to"), "to")
    sub_from = _parse_date(request.query_params.get("submitted_from"), "submitted_from")
    sub_to = _parse_date(request.query_params.get("submitted_to"), "submitted_to")
    date_field = (request.query_params.get("date_field") or "created").strip().lower()
    if date_field not in ("created", "submitted", "updated", "follow_up"):
        date_field = "created"
    rng = (request.query_params.get("range") or "").strip().lower()
    if rng in _RANGE_PRESETS and date_from is None and date_to is None:
        if rng == "today":
            date_from = date_to = today
        elif rng == "yesterday":
            date_from = date_to = today - timedelta(days=1)
        elif rng in ("7d", "week"):
            date_from, date_to = today - timedelta(days=6), today
        elif rng == "30d":
            date_from, date_to = today - timedelta(days=29), today
        elif rng in ("this_month", "month"):
            date_from, date_to = today.replace(day=1), today
        elif rng == "last_month":
            first_this = today.replace(day=1)
            date_to = first_this - timedelta(days=1)
            date_from = date_to.replace(day=1)
    return {
        "from": date_from,
        "to": date_to,
        "submitted_from": sub_from,
        "submitted_to": sub_to,
        "date_field": date_field,
        "range": rng if rng in _RANGE_PRESETS else "",
    }


def _resolve_team_scope(user, team_id: int):
    """Return (team, member_ids) if visible to caller, else (None, None)."""
    team = (
        teams_for_user(user)
        .filter(id=team_id)
        .select_related("project")
        .prefetch_related("members")
        .first()
    )
    if not team:
        return None, None
    return team, list(team.members.values_list("id", flat=True))


def _resolve_manager_scope(user, manager_id: int):
    """Return (manager, descendant_and_self_ids) if visible to caller, else (None, set())."""
    from .permissions import get_descendant_ids as _desc

    mgr = User.objects.filter(id=manager_id).first()
    if not mgr:
        return None, set()
    if not is_superadmin(user):
        if not user.organization_id or mgr.organization_id != user.organization_id:
            return None, set()
        if not is_admin(user) and mgr.id != user.id and mgr.id not in _desc(user):
            return None, set()
    ids = _desc(mgr)
    ids.add(mgr.id)
    return mgr, ids


def _resolve_bdm_scope(user, bdm_id: int):
    """Return bdm user if visible to caller, else None."""
    from .permissions import get_descendant_ids as _desc

    bdm = User.objects.filter(id=bdm_id).first()
    if not bdm:
        return None
    if not is_superadmin(user):
        if not user.organization_id or bdm.organization_id != user.organization_id:
            return None
        if not is_admin(user) and bdm.id != user.id and bdm.id not in _desc(user):
            return None
    return bdm


def _build_filter_summary(request, user):
    win = _resolve_date_window(request)
    pid = _parse_int(request.query_params.get("project"), "project")
    product_id = _parse_int(request.query_params.get("product"), "product")
    company_id = _parse_int(request.query_params.get("company"), "company")
    manager_id = _parse_int(request.query_params.get("manager"), "manager")
    team_id = _parse_int(request.query_params.get("team"), "team")
    bdm_id = _parse_int(request.query_params.get("bdm"), "bdm")
    submitted_by_id = _parse_int(request.query_params.get("submitted_by"), "submitted_by")
    status_val = (request.query_params.get("status") or "").strip() or None
    q = (request.query_params.get("q") or "").strip() or None

    project_name = (
        projects_for_user(user).filter(id=pid).values_list("name", flat=True).first() if pid else None
    )
    team_obj, _ = _resolve_team_scope(user, team_id) if team_id else (None, None)
    mgr_obj, _ = _resolve_manager_scope(user, manager_id) if manager_id else (None, set())
    bdm_obj = _resolve_bdm_scope(user, bdm_id) if bdm_id else None
    sub_user = (
        User.objects.filter(id=submitted_by_id).first()
        if submitted_by_id
        else None
    )
    if sub_user and not is_superadmin(user) and sub_user.organization_id != getattr(user, "organization_id", None):
        sub_user = None

    return {
        "project_id": pid,
        "project_name": project_name,
        "product_id": product_id,
        "company_id": company_id,
        "manager_id": manager_id,
        "manager_name": (mgr_obj.get_full_name() or mgr_obj.username) if mgr_obj else None,
        "team_id": team_id,
        "team_name": team_obj.name if team_obj else None,
        "bdm_id": bdm_id,
        "bdm_name": (bdm_obj.get_full_name() or bdm_obj.username) if bdm_obj else None,
        "submitted_by": submitted_by_id,
        "submitted_by_name": (sub_user.get_full_name() or sub_user.username) if sub_user else None,
        "status": status_val,
        "date_field": win["date_field"],
        "range": win["range"] or None,
        "from": win["from"].isoformat() if win["from"] else None,
        "to": win["to"].isoformat() if win["to"] else None,
        "q": q,
    }


def _first_submission_photo_url(sub, request=None):
    answers = getattr(sub, "answers", None) or {}
    if not isinstance(answers, dict):
        return None
    schema = getattr(getattr(sub, "custom_form", None), "schema", None) or []
    schema_types = {f.get("field_id"): f.get("type") for f in schema if isinstance(f, dict) and f.get("field_id")}
    img_exts = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")
    candidates = []
    for fid, val in answers.items():
        if not isinstance(val, str) or not val.strip():
            continue
        raw = val.strip()
        lower = raw.split("?")[0].lower()
        if any(lower.endswith(ext) for ext in img_exts):
            candidates.append(raw)
        elif schema_types.get(fid) == "file" and (raw.startswith("http") or raw.startswith("/media/")):
            if any(ext in lower for ext in img_exts):
                candidates.append(raw)
    if not candidates:
        return None
    url = candidates[0]
    if request and url.startswith("/"):
        return request.build_absolute_uri(url)
    return url


def _build_submission_map_pins(sub_qs, request=None):
    from django.db.models import OuterRef, Subquery, Exists
    from .geo import extract_location_payload, parse_lat_lng

    # Only use GPS explicitly attached to this submission, never merchant addresses.
    historical = FormSubmissionHistory.objects.filter(
        submission_id=OuterRef("pk"), lead_id=OuterRef("lead_id"),
        action=FormSubmissionHistory.Action.SUBMITTED, meta__location__latitude__isnull=False,
    ).order_by("-submitted_at", "-pk")
    rows = (sub_qs.filter(Q(latitude__isnull=False, longitude__isnull=False) | Exists(historical))
            .annotate(saved_location=Subquery(historical.values("meta")[:1]))
            .select_related("lead__merchant", "lead__project", "lead__bdm", "lead__product",
                            "submitted_by", "first_submitted_by", "custom_form")
            .order_by("-submitted_at", "-id").distinct())
    pins = []
    for sub in rows.iterator(chunk_size=500):
        lat, lng, accuracy = parse_lat_lng(sub.latitude, sub.longitude, sub.location_accuracy)
        saved = {}
        if lat is None:
            saved = extract_location_payload(sub.saved_location or {})
            if not saved:
                continue
            lat, lng, accuracy = saved["latitude"], saved["longitude"], saved["accuracy"]
        category = ""
        for field in sub.custom_form.schema or []:
            if isinstance(field, dict) and slugify(field.get("label") or "") in (
                "category", "merchant-category", "business-category", "shop-category", "product-category"
            ):
                value = (sub.answers or {}).get(field.get("field_id"))
                if value:
                    category = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
                    break
        lead = getattr(sub, "lead", None)
        proj = getattr(lead, "project", None) if lead else None
        merch = getattr(lead, "merchant", None) if lead else None
        bdm = getattr(lead, "bdm", None) if lead else None
        submitter = getattr(sub, "submitted_by", None) or getattr(sub, "first_submitted_by", None) or bdm
        pins.append(
            {
                "id": sub.id,
                "lead_id": sub.lead_id,
                "merchant_name": merch.name if merch else f"Lead #{sub.lead_id}",
                "merchant_city": merch.city if merch else "",
                "project_id": lead.project_id if lead else None,
                "project_name": proj.name if proj else "",
                "project_color": (proj.color or "#0284c7") if proj else "#0284c7",
                "status": lead.status if lead else "",
                "status_display": lead.get_status_display() if lead else "",
                "bdm_name": (bdm.get_full_name() or bdm.username) if bdm else "",
                "submitted_by_name": (submitter.get_full_name() or submitter.username) if submitter else "",
                "submitted_at": timezone.localtime(sub.submitted_at).isoformat() if sub.submitted_at else None,
                "latitude": lat, "longitude": lng, "accuracy": accuracy,
                "category": category,
                "product_name": lead.product.name if lead.product_id else "",
                "address": saved.get("address") or sub.location_address or "",
                "city": saved.get("city") or sub.location_city or "",
                "state": saved.get("state") or sub.location_state or "",
                "source": "submission_history" if saved else sub.location_source or "gps",
                "photo_url": _first_submission_photo_url(sub, request=request),
            }
        )
    return pins


def _process_form_file_upload(request, field_def, upload, *, lead=None, project=None):
    """Validate upload, resolve GPS details, and auto-stamp camera images in corner."""
    from .geo import (
        IMAGE_EXTENSIONS,
        extract_location_payload,
        parse_captured_datetime,
        resolve_location_details,
        stamp_gps_overlay_on_image,
    )

    safe_name = os.path.basename(upload.name or "upload.bin")
    capture_mode = (request.data.get("capture_mode") or request.POST.get("capture_mode") or "").strip().lower()
    already_stamped = str(request.data.get("already_stamped") or request.POST.get("already_stamped") or "").strip() in (
        "1",
        "true",
        "yes",
    )
    live_only = bool(field_def.get("live_camera_only"))

    raw_loc_source = {}
    for k in (
        "location",
        "latitude",
        "lat",
        "longitude",
        "lng",
        "lon",
        "location_accuracy",
        "accuracy",
        "location_address",
        "address",
        "location_city",
        "city",
        "location_state",
        "state",
        "location_source",
        "source",
        "captured_at",
    ):
        val = request.data.get(k) if k in request.data else request.POST.get(k)
        if val not in (None, ""):
            raw_loc_source[k] = val
    resolved_loc = resolve_location_details(extract_location_payload(raw_loc_source))

    ext = os.path.splitext(safe_name)[1].lower()
    ctype = (getattr(upload, "content_type", "") or "").lower()
    is_image = ext in IMAGE_EXTENSIONS or ctype.startswith("image/")
    if is_image and not resolved_loc and capture_mode != "gallery":
        from .camera_stamp import camera_stamp_location
        recovered = camera_stamp_location(upload)
        if recovered:
            resolved_loc = resolve_location_details(recovered)
            already_stamped = True
    should_stamp = is_image and not already_stamped and (capture_mode in ("camera", "live_camera") or live_only)

    file_obj = upload
    stamped = False
    if should_stamp:
        actor = request.user
        captured_by = (actor.get_full_name() or "").strip() or actor.username
        merchant_name = lead.merchant.name if lead and getattr(lead, "merchant_id", None) else ""
        project_name = (
            lead.project.name
            if lead and getattr(lead, "project_id", None)
            else (project.name if project else "")
        )
        cap_raw = request.data.get("captured_at") or request.POST.get("captured_at") or resolved_loc.get("captured_at")
        stamped_file, jpeg_name = stamp_gps_overlay_on_image(
            upload,
            lat=resolved_loc.get("latitude"),
            lng=resolved_loc.get("longitude"),
            accuracy=resolved_loc.get("accuracy"),
            address=resolved_loc.get("address") or "",
            captured_by=captured_by,
            merchant_name=merchant_name,
            project_name=project_name,
            captured_at=parse_captured_datetime(cap_raw),
        )
        if stamped_file is not None:
            file_obj = stamped_file
            safe_name = jpeg_name
            stamped = True

    if is_image:
        from .image_uploads import compact_image
        converted = compact_image(file_obj, safe_name)
        if converted:
            file_obj, safe_name = converted, converted.name
    return file_obj, safe_name, resolved_loc, stamped, (capture_mode or ("camera" if live_only else "file"))


def _apply_lead_filters(request, qs, *, enforce_org_admin: bool = False, allow_q: bool = True):
    """Unified filter pipeline for leads, dashboards, reports, and exports."""
    qs = filter_by_project(request, qs)
    if enforce_org_admin and is_company_admin(request.user):
        oid = getattr(request.user, "organization_id", None)
        if not oid:
            return qs.none()
        qs = qs.filter(project__organization_id=oid)

    today = timezone.localdate()
    status_filter = (request.query_params.get("status") or "").strip()
    if status_filter:
        statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
        if len(statuses) == 1:
            qs = qs.filter(status=statuses[0])
        elif statuses:
            qs = qs.filter(status__in=statuses)
    if _truthy(request.query_params.get("overdue")):
        qs = qs.filter(follow_up_date__lt=today).exclude(
            status__in=[Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]
        )
    if _truthy(request.query_params.get("due_today")):
        qs = qs.filter(follow_up_date=today).exclude(
            status__in=[Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]
        )

    product_id = _parse_int(request.query_params.get("product"), "product")
    company_id = _parse_int(request.query_params.get("company"), "company")
    manager_id = _parse_int(request.query_params.get("manager"), "manager")
    team_id = _parse_int(request.query_params.get("team"), "team")
    bdm_id = _parse_int(request.query_params.get("bdm"), "bdm")
    submitted_by_id = _parse_int(request.query_params.get("submitted_by"), "submitted_by")

    if product_id:
        qs = qs.filter(product_id=product_id)
    if company_id:
        qs = qs.filter(merchant_id=company_id)
    if manager_id:
        mgr, ids = _resolve_manager_scope(request.user, manager_id)
        if not mgr:
            return qs.none()
        qs = qs.filter(bdm_id__in=ids)
    if team_id:
        team, member_ids = _resolve_team_scope(request.user, team_id)
        if not team or member_ids is None:
            return qs.none()
        if team.project_id:
            qs = qs.filter(project_id=team.project_id)
        qs = qs.filter(bdm_id__in=member_ids)
    if bdm_id:
        bdm = _resolve_bdm_scope(request.user, bdm_id)
        if not bdm:
            return qs.none()
        qs = qs.filter(bdm_id=bdm.id)

    needs_distinct = False
    if submitted_by_id:
        qs = qs.filter(
            Q(form_submissions__submitted_by_id=submitted_by_id)
            | Q(form_submissions__first_submitted_by_id=submitted_by_id)
        )
        needs_distinct = True

    win = _resolve_date_window(request)
    date_from, date_to = win["from"], win["to"]
    date_field = win["date_field"]
    if date_from or date_to:
        if date_field == "submitted":
            qs = _apply_local_date_range(qs, "form_submissions__submitted_at", date_from, date_to)
            needs_distinct = True
        elif date_field == "updated":
            qs = _apply_local_date_range(qs, "updated_at", date_from, date_to)
        elif date_field == "follow_up":
            if date_from:
                qs = qs.filter(follow_up_date__gte=date_from)
            if date_to:
                qs = qs.filter(follow_up_date__lte=date_to)
        else:
            qs = _apply_local_date_range(qs, "created_at", date_from, date_to)

    if win["submitted_from"] or win["submitted_to"]:
        qs = _apply_local_date_range(
            qs, "form_submissions__submitted_at", win["submitted_from"], win["submitted_to"]
        )
        needs_distinct = True

    if allow_q:
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(merchant__name__icontains=q)
                | Q(merchant__mobile__icontains=q)
                | Q(merchant__city__icontains=q)
                | Q(merchant__brand_name__icontains=q)
                | Q(merchant__email__icontains=q)
                | Q(notes__icontains=q)
                | Q(product__name__icontains=q)
                | Q(project__name__icontains=q)
                | Q(bdm__first_name__icontains=q)
                | Q(bdm__username__icontains=q)
                | Q(form_submissions__submitted_by__first_name__icontains=q)
                | Q(form_submissions__submitted_by__username__icontains=q)
            )
            needs_distinct = True

    return qs.distinct() if needs_distinct else qs


def admin_filter_leads(request, qs):
    """Apply dashboard filters; always start from org-scoped qs (caller should use leads_for_user)."""
    return _apply_lead_filters(request, qs, enforce_org_admin=True, allow_q=True)


def dashboard_filter_leads(request, qs):
    """Apply hierarchy dashboard/report filters uniformly (Project, Team, BDM, Manager, Date, Status)."""
    return _apply_lead_filters(request, qs, enforce_org_admin=False, allow_q=True)

class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(build_me_payload(request.user))

    def patch(self, request):
        """Update own profile (name, email, mobile). Role/projects are admin-only."""
        from .page_access import allowed_pages_for_user
        from .permissions import user_has_crm_pro_mobile_access

        allowed = {"first_name", "last_name", "email", "mobile_number"}
        data = {k: v for k, v in request.data.items() if k in allowed}
        for key, value in data.items():
            setattr(request.user, key, value if value is not None else "")
        if data:
            request.user.save(update_fields=list(data.keys()))
        payload = UserSerializer(request.user).data
        payload["allowed_pages"] = allowed_pages_for_user(request.user)
        mobile_ok = user_has_crm_pro_mobile_access(request.user)
        payload["crm_pro_mobile_access"] = mobile_ok
        payload["crm_pro_mobile_reason"] = None if mobile_ok else (
            "CRM Pro mobile is not enabled for your account or project. Ask your Admin."
        )
        return Response(payload)


class AdminPagePermissionsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied("Only Admin can view page permissions.")
        from .page_access import page_permissions_matrix

        return Response({"pages": page_permissions_matrix()})

    def put(self, request):
        if not is_admin(request.user):
            raise PermissionDenied("Only Admin can update page permissions.")
        from .models import RolePagePermission
        from .page_access import FIELD_PAGE_KEYS, LOCKED_PAGE_KEYS, page_permissions_matrix
        from .audit import log_audit

        items = request.data.get("permissions") or []
        if not isinstance(items, list):
            return Response({"detail": "permissions must be a list."}, status=status.HTTP_400_BAD_REQUEST)

        valid_roles = {User.Role.MANAGER, User.Role.TL, User.Role.BDM, User.Role.OPS}
        updated = 0
        for item in items:
            page_key = (item.get("page_key") or "").strip()
            role = item.get("role")
            enabled = bool(item.get("enabled"))
            if page_key not in FIELD_PAGE_KEYS or role not in valid_roles:
                continue
            if page_key in LOCKED_PAGE_KEYS:
                enabled = True
            RolePagePermission.objects.update_or_create(
                role=role,
                page_key=page_key,
                defaults={"enabled": enabled},
            )
            updated += 1

        log_audit(
            request.user,
            action="permissions.pages_updated",
            entity_type="RolePagePermission",
            entity_id=None,
            message=f"Updated {updated} page permission rows",
            meta={"count": updated},
        )
        return Response({"pages": page_permissions_matrix()})


class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        current = request.data.get("current_password") or ""
        new_password = request.data.get("new_password") or ""
        confirm = request.data.get("confirm_password") or ""

        if not request.user.check_password(current):
            return Response({"detail": "Current password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)
        if len(new_password) < 6:
            return Response({"detail": "New password must be at least 6 characters."}, status=status.HTTP_400_BAD_REQUEST)
        if new_password != confirm:
            return Response({"detail": "New password and confirmation do not match."}, status=status.HTTP_400_BAD_REQUEST)
        if new_password == current:
            return Response({"detail": "New password must be different from current password."}, status=status.HTTP_400_BAD_REQUEST)

        request.user.set_password(new_password)
        request.user.save(update_fields=["password"])
        from .audit import log_audit
        from .models import Notification
        Notification.objects.create(
            user=request.user,
            message="Your password was changed successfully.",
            link="/profile",
        )
        log_audit(
            request.user,
            action="user.password_changed",
            entity_type="User",
            entity_id=request.user.id,
            message=f"Password changed for {request.user.username}",
        )
        return Response({"detail": "Password updated."})


class DeleteAccountRequestView(APIView):
    """Play Store / DPDP: in-app account deletion request for the signed-in user."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        from .audit import log_audit
        from .models import Notification

        user = request.user
        if user.role == User.Role.SUPERADMIN:
            return Response(
                {"detail": "Super Admin accounts cannot be self-deleted. Contact platform support."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if user.role == User.Role.ADMIN:
            return Response(
                {
                    "detail": "Company Admin accounts cannot be self-deactivated. "
                    "Only platform Super Admin can deactivate an Admin."
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        confirm = (request.data.get("confirm") or "").strip().lower()
        if confirm not in ("delete", "yes", "confirm"):
            return Response(
                {"detail": 'Send confirm="delete" to permanently deactivate this account.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.is_active = False
        if hasattr(user, "is_active_user"):
            user.is_active_user = False
            user.save(update_fields=["is_active", "is_active_user"])
        else:
            user.save(update_fields=["is_active"])

        # Notify org admins when possible
        try:
            from .models import User as CrmUser

            admins = CrmUser.objects.filter(
                organization_id=user.organization_id,
                role=CrmUser.Role.ADMIN,
                is_active=True,
            )[:10]
            for admin in admins:
                Notification.objects.create(
                    user=admin,
                    message=f"Account deletion requested / completed for {user.username}.",
                    link="/admin/users",
                )
        except Exception:
            pass

        log_audit(
            user,
            action="user.account_deleted",
            entity_type="User",
            entity_id=user.id,
            message=f"User {user.username} deleted/deactivated their account from mobile app",
        )
        return Response(
            {
                "detail": "Your account has been deactivated. Associated personal access is removed. "
                "Organisation-held CRM records may be retained by your company Admin as described in the Privacy Policy.",
                "deleted": True,
            }
        )


class GlobalSearchView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        q = (request.query_params.get("q") or "").strip()
        if len(q) < 2:
            return Response({"leads": [], "companies": [], "products": [], "projects": []})

        leads_qs = leads_for_user(request.user).select_related("merchant", "project", "product", "bdm").filter(
            Q(merchant__name__icontains=q)
            | Q(merchant__mobile__icontains=q)
            | Q(merchant__city__icontains=q)
            | Q(merchant__brand_name__icontains=q)
            | Q(notes__icontains=q)
        )[:8]

        companies_qs = (
            Merchant.objects.filter(
                Q(name__icontains=q) | Q(mobile__icontains=q) | Q(city__icontains=q) | Q(brand_name__icontains=q)
            )
            .select_related("project")
            .order_by("name")[:6]
        )
        allowed_projects = project_ids_for_user(request.user)
        if allowed_projects is not None:
            companies_qs = companies_qs.filter(project_id__in=allowed_projects) if allowed_projects else companies_qs.none()

        products_qs = Product.objects.filter(Q(name__icontains=q) | Q(description__icontains=q), is_active=True).select_related("project")[:6]
        if allowed_projects is not None:
            products_qs = products_qs.filter(project_id__in=allowed_projects) if allowed_projects else products_qs.none()

        projects_qs = projects_for_user(request.user).filter(
            Q(name__icontains=q) | Q(description__icontains=q), is_active=True
        )[:6]

        return Response({
            "leads": [
                {
                    "id": l.id,
                    "merchant_name": l.merchant.name,
                    "city": l.merchant.city,
                    "project_name": l.project.name,
                    "product_name": l.product.name if l.product_id else None,
                    "status": l.get_status_display(),
                    "bdm_name": l.bdm.get_full_name() or l.bdm.username,
                }
                for l in leads_qs
            ],
            "companies": [
                {
                    "id": m.id,
                    "name": m.name,
                    "city": m.city,
                    "mobile": m.mobile,
                    "project_id": m.project_id,
                    "project_name": m.project.name,
                }
                for m in companies_qs
            ],
            "products": [
                {
                    "id": p.id,
                    "name": p.name,
                    "project_id": p.project_id,
                    "project_name": p.project.name,
                }
                for p in products_qs
            ],
            "projects": [
                {"id": p.id, "name": p.name, "color": p.color, "description": p.description}
                for p in projects_qs
            ],
        })


class ProjectViewSet(viewsets.ModelViewSet):
    queryset = Project.objects.annotate(lead_count=Count("leads")).order_by("name")
    serializer_class = ProjectSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = projects_for_user(self.request.user).annotate(lead_count=Count("leads")).order_by("name")
        if self.action == "list" and not is_admin(self.request.user):
            return qs.filter(is_active=True)
        return qs

    def perform_create(self, serializer):
        if not is_admin(self.request.user):
            raise PermissionDenied("Only Manager can add projects.")
        name = serializer.validated_data["name"]
        slug = slugify(name)
        base, i = slug, 1
        while Project.objects.filter(slug=slug).exists():
            slug = f"{base}-{i}"
            i += 1
        org = getattr(self.request.user, "organization", None)
        serializer.save(slug=slug, created_by=self.request.user, organization=org)

    def perform_update(self, serializer):
        if not is_admin(self.request.user):
            raise PermissionDenied("Only Manager can edit projects.")
        serializer.save()

    def perform_destroy(self, instance):
        if not is_admin(self.request.user):
            raise PermissionDenied("Only Manager can delete projects.")
        instance.delete()

    @action(detail=True, methods=["get", "put"], url_path="custom-form")
    def custom_form(self, request, pk=None):
        project = self.get_object()
        if request.method == "GET":
            form, _ = CustomForm.objects.get_or_create(project=project, defaults={"title": f"{project.name} Form"})
            return Response(CustomFormSerializer(form).data)
        if not is_admin(request.user):
            raise PermissionDenied("Manager only.")
        form, _ = CustomForm.objects.get_or_create(project=project)
        serializer = CustomFormSerializer(form, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(created_by=request.user)
        return Response(serializer.data)

    @action(detail=True, methods=["get"], url_path="bulk-template")
    def bulk_template(self, request, pk=None):
        project = self.get_object()
        buf = generate_bulk_template(project)
        return FileResponse(buf, as_attachment=True, filename=f"{project.slug}_template.xlsx")

    @action(detail=True, methods=["post"], url_path="bulk-upload", parser_classes=[MultiPartParser])
    def bulk_upload(self, request, pk=None):
        project = self.get_object()
        file = request.FILES.get("file")
        if not file:
            return Response({"detail": "file required"}, status=400)
        job = BulkUploadJob.objects.create(project=project, uploaded_by=request.user, file=file)
        try:
            from .tasks import process_bulk_upload_task
            process_bulk_upload_task.delay(job.id)
        except Exception:
            process_bulk_upload(job.id)
        return Response(BulkUploadJobSerializer(job).data, status=201)


class ProductViewSet(viewsets.ModelViewSet):
    queryset = Product.objects.select_related("project").annotate(lead_count=Count("leads")).order_by("name")
    serializer_class = ProductSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = super().get_queryset()
        allowed = project_ids_for_user(self.request.user)
        if allowed is not None:
            qs = qs.filter(project_id__in=allowed) if allowed else qs.none()
        project_id = self.request.query_params.get("project")
        if project_id:
            try:
                pid = int(project_id)
            except (TypeError, ValueError):
                return qs.none()
            if allowed is not None and pid not in allowed:
                return qs.none()
            qs = qs.filter(project_id=pid)
        if self.action == "list" and not is_admin(self.request.user):
            qs = qs.filter(is_active=True)
        return qs

    def perform_create(self, serializer):
        if not is_admin(self.request.user):
            raise PermissionDenied("Only Admin can add products.")
        name = serializer.validated_data["name"]
        project = serializer.validated_data["project"]
        if not user_can_access_project(self.request.user, project.id):
            raise PermissionDenied("Project is outside your organization.")
        slug = slugify(name)
        base, i = slug, 1
        while Product.objects.filter(project=project, slug=slug).exists():
            slug = f"{base}-{i}"
            i += 1
        serializer.save(slug=slug)

    def perform_update(self, serializer):
        if not is_admin(self.request.user):
            raise PermissionDenied("Only Admin can edit products.")
        serializer.save()

    def perform_destroy(self, instance):
        if not is_admin(self.request.user):
            raise PermissionDenied("Only Admin can delete products.")
        instance.delete()


def _verification_summary(user):
    from django.db.models import Count, Q

    from .permissions import verification_works_for_user

    qs = verification_works_for_user(user)
    return qs.aggregate(
        open=Count("id", filter=Q(status__in=["open", "reopened"])),
        assigned=Count("id", filter=Q(status="assigned")),
        in_progress=Count("id", filter=Q(status="in_progress")),
        done=Count("id", filter=Q(status="done")),
        mine=Count("id", filter=Q(assigned_to=user, status__in=["assigned", "in_progress", "reopened"])),
    )


class DashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        leads = dashboard_filter_leads(request, leads_for_user(request.user))
        data = self._stats(leads)
        data.update(self._workdesk(request, filtered_leads=leads))
        data.update(self._filter_meta(request, leads))
        if not data.get("submission_pins") and not _parse_int(request.query_params.get("project"), "project"):
            win = _resolve_date_window(request)
            pin_subs = FormSubmission.objects.filter(lead_id__in=leads.values_list("id", flat=True))
            if win["from"] or win["to"]:
                pin_subs = _apply_local_date_range(pin_subs, "submitted_at", win["from"], win["to"])
            data["submission_pins"] = _build_submission_map_pins(pin_subs, request=request)
        pid = _parse_int(request.query_params.get("project"), "project")
        pids = [pid] if pid else list(
            leads.values_list("project_id", flat=True).distinct()
        )
        try:
            data["money_metrics"] = aggregate_money_metrics(leads, project_ids=pids)
        except Exception:
            data["money_metrics"] = {
                "has_money": False,
                "metrics": [],
                "total_collection": 0,
                "total_pending": 0,
                "total_deal_value": 0,
            }
        return Response(data)

    @staticmethod
    def _stats(leads):
        today = timezone.localdate()
        total = leads.count()
        confirmed = leads.filter(status=Lead.Status.ORDER_CONFIRMED).count()
        due_today = leads.filter(follow_up_date=today).count()
        overdue = leads.filter(follow_up_date__lt=today).exclude(
            status__in=[Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]
        ).count()
        conversion = round((confirmed / total * 100) if total else 0, 1)
        disposition = leads.values("status").annotate(count=Count("id")).order_by("-count")
        leaderboard = (
            leads.values("bdm__username", "bdm__first_name")
            .annotate(confirmed=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)))
            .order_by("-confirmed")[:5]
        )
        return {
            "total_leads": total,
            "orders_confirmed": confirmed,
            "follow_ups_due_today": due_today,
            "overdue_follow_ups": overdue,
            "conversion_rate": conversion,
            "disposition": list(disposition),
            "leaderboard": list(leaderboard),
        }

    @staticmethod
    def _filter_meta(request, leads):
        total_companies = leads.values("merchant_id").distinct().count()
        company_rows = (
            leads.values("merchant_id", "merchant__name", "merchant__city")
            .annotate(
                lead_count=Count("id"),
                confirmed_count=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            .order_by("-lead_count")[:12]
        )
        company_stats = [
            {
                "id": row["merchant_id"],
                "name": row["merchant__name"],
                "city": row["merchant__city"] or "",
                "lead_count": row["lead_count"],
                "confirmed_count": row["confirmed_count"],
                "conversion": round((row["confirmed_count"] / row["lead_count"] * 100) if row["lead_count"] else 0, 1),
            }
            for row in company_rows
        ]
        product_rows = (
            leads.exclude(product_id__isnull=True)
            .values("product_id", "product__name", "product__project_id")
            .annotate(
                lead_count=Count("id"),
                confirmed_count=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            .order_by("-lead_count")
        )
        product_stats = [
            {
                "id": row["product_id"],
                "name": row["product__name"],
                "project_id": row["product__project_id"],
                "lead_count": row["lead_count"],
                "confirmed_count": row["confirmed_count"],
                "conversion": round((row["confirmed_count"] / row["lead_count"] * 100) if row["lead_count"] else 0, 1),
            }
            for row in product_rows
        ]
        return {
            "total_companies": total_companies,
            "total_products": product_rows.count(),
            "company_stats": company_stats,
            "product_stats": product_stats,
            "filter_summary": _build_filter_summary(request, request.user),
        }

    @staticmethod
    def _workdesk(request, filtered_leads=None):
        pid = _parse_int(request.query_params.get("project"), "project")
        if not pid:
            return DashboardView._empty_workdesk()

        user = request.user
        if not user_can_access_project_form(user, pid):
            return DashboardView._empty_workdesk()

        form = CustomForm.objects.filter(project_id=pid, is_active=True).first()
        today = timezone.localdate()
        win = _resolve_date_window(request)
        team_id = _parse_int(request.query_params.get("team"), "team")
        bdm_id = _parse_int(request.query_params.get("bdm"), "bdm")
        manager_id = _parse_int(request.query_params.get("manager"), "manager")
        submitted_by_id = _parse_int(request.query_params.get("submitted_by"), "submitted_by")

        sub_qs = FormSubmission.objects.filter(custom_form__project_id=pid).select_related(
            "lead",
            "lead__bdm",
            "submitted_by",
            "first_submitted_by",
            "last_updated_by",
            "custom_form",
        )
        if user.role == User.Role.BDM:
            sub_qs = sub_qs.filter(Q(submitted_by=user) | Q(lead__bdm=user))
        elif not is_admin(user):
            ids = get_descendant_ids(user)
            ids.add(user.id)
            sub_qs = sub_qs.filter(Q(submitted_by_id__in=ids) | Q(lead__bdm_id__in=ids))
        if filtered_leads is not None and (
            team_id
            or bdm_id
            or manager_id
            or request.query_params.get("status")
            or request.query_params.get("product")
            or request.query_params.get("company")
        ):
            sub_qs = sub_qs.filter(lead_id__in=filtered_leads.values_list("id", flat=True))
        if submitted_by_id:
            sub_qs = sub_qs.filter(
                Q(submitted_by_id=submitted_by_id) | Q(first_submitted_by_id=submitted_by_id)
            )
        if win["from"] or win["to"]:
            sub_qs = _apply_local_date_range(sub_qs, "submitted_at", win["from"], win["to"])

        visits_qs = visits_for_user(user).filter(lead__project_id=pid)
        my_visits_qs = my_assigned_visits(user).filter(lead__project_id=pid)
        if team_id:
            _, member_ids = _resolve_team_scope(user, team_id)
            if member_ids is None:
                visits_qs = visits_qs.none()
                my_visits_qs = my_visits_qs.none()
            else:
                visits_qs = visits_qs.filter(Q(assigned_to_id__in=member_ids) | Q(lead__bdm_id__in=member_ids))
                my_visits_qs = my_visits_qs.filter(Q(assigned_to_id__in=member_ids) | Q(lead__bdm_id__in=member_ids))
        if manager_id:
            _, m_ids = _resolve_manager_scope(user, manager_id)
            if not m_ids:
                visits_qs = visits_qs.none()
                my_visits_qs = my_visits_qs.none()
            else:
                visits_qs = visits_qs.filter(Q(assigned_to_id__in=m_ids) | Q(lead__bdm_id__in=m_ids))
                my_visits_qs = my_visits_qs.filter(Q(assigned_to_id__in=m_ids) | Q(lead__bdm_id__in=m_ids))
        if bdm_id:
            bdm_obj = _resolve_bdm_scope(user, bdm_id)
            if not bdm_obj:
                visits_qs = visits_qs.none()
                my_visits_qs = my_visits_qs.none()
            else:
                visits_qs = visits_qs.filter(Q(assigned_to_id=bdm_obj.id) | Q(lead__bdm_id=bdm_obj.id))
                my_visits_qs = my_visits_qs.filter(Q(assigned_to_id=bdm_obj.id) | Q(lead__bdm_id=bdm_obj.id))

        upcoming = my_visits_qs.filter(
            status=LeadVisit.Status.SCHEDULED, scheduled_date__gte=today
        ).order_by("scheduled_date")[:12]
        next_visit = upcoming.first()

        recent = sub_qs.order_by("-submitted_at")[:8]
        visited_lead_ids = visits_qs.filter(status=LeadVisit.Status.COMPLETED).values_list("lead_id", flat=True)
        revisit_base = filtered_leads if filtered_leads is not None else leads_for_user(user)
        revisit_leads = (
            revisit_base
            .filter(project_id=pid, id__in=visited_lead_ids)
            .select_related("merchant", "bdm")
            .annotate(last_visit=Max("visits__scheduled_date"))
            .order_by("-last_visit")[:20]
        )

        team_activity = []
        if user.role in (User.Role.ADMIN, User.Role.MANAGER, User.Role.TL):
            activity_qs = sub_qs if (win["from"] or win["to"]) else _apply_local_date_range(sub_qs, "submitted_at", today, today)
            team_activity = FormSubmissionSerializer(
                activity_qs.order_by("-submitted_at")[:10],
                many=True,
            ).data

        return {
            "project_form": (
                {
                    **CustomFormSerializer(form).data,
                    "schema": effective_form_schema(form),
                }
                if form
                else None
            ),
            "forms_filled_today": _apply_local_date_range(sub_qs, "submitted_at", today, today).count(),
            "verification_summary": _verification_summary(user),
            "next_visit": LeadVisitSerializer(next_visit).data if next_visit else None,
            "upcoming_visits": LeadVisitSerializer(upcoming, many=True).data,
            "recent_submissions": FormSubmissionSerializer(recent, many=True).data,
            "revisit_leads": [
                {
                    "id": l.id,
                    "merchant_name": l.merchant.name,
                    "merchant_city": l.merchant.city,
                    "bdm_name": l.bdm.get_full_name() or l.bdm.username,
                    "bdm_id": l.bdm_id,
                    "last_visit": str(l.last_visit) if l.last_visit else None,
                    "status": l.status,
                }
                for l in revisit_leads
            ],
            "team_form_activity": team_activity,
            "submission_pins": _build_submission_map_pins(sub_qs, request=request),
        }

    @staticmethod
    def _empty_workdesk():
        return {
            "project_form": None,
            "forms_filled_today": 0,
            "verification_summary": {"open": 0, "assigned": 0, "in_progress": 0, "done": 0, "mine": 0},
            "next_visit": None,
            "upcoming_visits": [],
            "recent_submissions": [],
            "revisit_leads": [],
            "team_form_activity": [],
            "submission_pins": [],
        }


class AdminDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied("Only Admin can access the organization dashboard.")

        # Strict tenant scope: company Admin only sees their organization
        today = timezone.localdate()
        base_leads = leads_for_user(request.user).select_related("project", "bdm", "merchant", "product")
        all_leads = admin_filter_leads(request, base_leads)
        total_leads = all_leads.count()
        confirmed = all_leads.filter(status=Lead.Status.ORDER_CONFIRMED).count()
        due_today = all_leads.filter(follow_up_date=today).count()
        overdue = all_leads.filter(follow_up_date__lt=today).exclude(
            status__in=[Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]
        ).count()
        total_companies = all_leads.values("merchant_id").distinct().count()

        project_filter = request.query_params.get("project")
        projects = projects_for_user(request.user).order_by("name")
        if project_filter:
            pid_val = _parse_int(project_filter, "project")
            if not user_can_access_project(request.user, pid_val):
                projects = projects.none()
            else:
                projects = projects.filter(id=pid_val)

        proj_counts = {
            row["project_id"]: row
            for row in all_leads.values("project_id").annotate(
                lead_count=Count("id"),
                confirmed_count=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
        }
        project_stats = []
        for p in projects:
            counts_row = proj_counts.get(p.id, {})
            lc = counts_row.get("lead_count", 0)
            cc = counts_row.get("confirmed_count", 0)
            project_stats.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "color": p.color,
                    "is_active": p.is_active,
                    "lead_count": lc,
                    "confirmed_count": cc,
                    "conversion": round((cc / lc * 100) if lc else 0, 1),
                }
            )

        company_rows = (
            all_leads.values("merchant_id", "merchant__name", "merchant__city", "project__name")
            .annotate(
                lead_count=Count("id"),
                confirmed_count=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            .order_by("-lead_count")[:20]
        )
        company_stats = [
            {
                "id": row["merchant_id"],
                "name": row["merchant__name"],
                "city": row["merchant__city"] or "",
                "project_name": row["project__name"],
                "lead_count": row["lead_count"],
                "confirmed_count": row["confirmed_count"],
                "conversion": round((row["confirmed_count"] / row["lead_count"] * 100) if row["lead_count"] else 0, 1),
            }
            for row in company_rows
        ]

        org_project_ids = list(projects_for_user(request.user).values_list("id", flat=True))
        products_qs = Product.objects.select_related("project").filter(project_id__in=org_project_ids or [-1])
        if project_filter:
            products_qs = products_qs.filter(project_id=project_filter)
        product_catalog = {p.id: p for p in products_qs}
        product_rows = (
            all_leads.exclude(product_id__isnull=True)
            .values("product_id", "product__name", "product__project_id", "project__name")
            .annotate(
                lead_count=Count("id"),
                confirmed_count=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            .order_by("-lead_count")
        )
        product_stats = [
            {
                "id": row["product_id"],
                "name": row["product__name"],
                "project_id": row["product__project_id"],
                "project_name": row["project__name"],
                "lead_count": row["lead_count"],
                "confirmed_count": row["confirmed_count"],
                "conversion": round((row["confirmed_count"] / row["lead_count"] * 100) if row["lead_count"] else 0, 1),
            }
            for row in product_rows
        ]
        for pid, product in product_catalog.items():
            if not any(p["id"] == pid for p in product_stats):
                product_stats.append({
                    "id": product.id,
                    "name": product.name,
                    "project_id": product.project_id,
                    "project_name": product.project.name,
                    "lead_count": 0,
                    "confirmed_count": 0,
                    "conversion": 0,
                })
        product_stats.sort(key=lambda x: (-x["lead_count"], x["name"]))

        bdm_rows = (
            all_leads.values("bdm_id", "bdm__first_name", "bdm__username", "bdm__role")
            .annotate(
                lead_count=Count("id"),
                confirmed=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            .order_by("-confirmed", "-lead_count", "bdm_id")[:10]
        )
        team_stats = [
            {
                "id": row["bdm_id"],
                "name": row["bdm__first_name"] or row["bdm__username"],
                "role": row["bdm__role"],
                "lead_count": row["lead_count"],
                "confirmed": row["confirmed"],
            }
            for row in bdm_rows
        ]
        if not team_stats and not (
            request.query_params.get("from")
            or request.query_params.get("to")
            or request.query_params.get("range")
            or request.query_params.get("team")
            or request.query_params.get("bdm")
            or request.query_params.get("manager")
            or request.query_params.get("status")
        ):
            team_qs = User.objects.filter(role=User.Role.BDM, is_active_user=True)
            if is_company_admin(request.user) and request.user.organization_id:
                team_qs = team_qs.filter(organization_id=request.user.organization_id)
            elif not is_superadmin(request.user):
                team_qs = team_qs.none()
            team_stats = [
                {
                    "id": u.id,
                    "name": u.get_full_name() or u.username,
                    "role": u.role,
                    "lead_count": 0,
                    "confirmed": 0,
                }
                for u in team_qs.order_by("first_name", "username")[:10]
            ]

        disposition = all_leads.values("status").annotate(count=Count("id")).order_by("-count")

        win = _resolve_date_window(request)
        date_from, date_to = win["from"], win["to"]
        pid = _parse_int(project_filter, "project")
        product_filter_id = _parse_int(request.query_params.get("product"), "product")
        company_filter_id = _parse_int(request.query_params.get("company"), "company")
        manager_filter_id = _parse_int(request.query_params.get("manager"), "manager")
        team_filter_id = _parse_int(request.query_params.get("team"), "team")
        bdm_filter_id = _parse_int(request.query_params.get("bdm"), "bdm")
        submitted_by_id = _parse_int(request.query_params.get("submitted_by"), "submitted_by")

        visits_qs = (
            visits_for_user(request.user)
            .filter(status=LeadVisit.Status.SCHEDULED)
            .select_related("lead", "assigned_to", "lead__merchant", "lead__project")
            .order_by("scheduled_date")
        )
        if date_from or date_to:
            if date_from:
                visits_qs = visits_qs.filter(scheduled_date__gte=date_from)
            if date_to:
                visits_qs = visits_qs.filter(scheduled_date__lte=date_to)
        else:
            visits_qs = visits_qs.filter(scheduled_date__gte=today)

        sub_qs = FormSubmission.objects.select_related(
            "lead",
            "lead__merchant",
            "lead__project",
            "lead__bdm",
            "submitted_by",
            "first_submitted_by",
            "last_updated_by",
            "custom_form",
        ).order_by("-submitted_at")
        if is_company_admin(request.user):
            oid = request.user.organization_id
            if not oid:
                sub_qs = sub_qs.none()
            else:
                sub_qs = sub_qs.filter(lead__project__organization_id=oid)
        elif not is_superadmin(request.user):
            sub_qs = sub_qs.none()

        if pid:
            visits_qs = visits_qs.filter(lead__project_id=pid)
            sub_qs = sub_qs.filter(custom_form__project_id=pid)
        if product_filter_id:
            visits_qs = visits_qs.filter(lead__product_id=product_filter_id)
            sub_qs = sub_qs.filter(lead__product_id=product_filter_id)
        if company_filter_id:
            visits_qs = visits_qs.filter(lead__merchant_id=company_filter_id)
            sub_qs = sub_qs.filter(lead__merchant_id=company_filter_id)
        if manager_filter_id:
            _, m_ids = _resolve_manager_scope(request.user, manager_filter_id)
            visits_qs = (
                visits_qs.filter(Q(assigned_to_id__in=m_ids) | Q(lead__bdm_id__in=m_ids))
                if m_ids
                else visits_qs.none()
            )
        if team_filter_id:
            _, t_ids = _resolve_team_scope(request.user, team_filter_id)
            visits_qs = (
                visits_qs.filter(Q(assigned_to_id__in=t_ids) | Q(lead__bdm_id__in=t_ids))
                if t_ids is not None
                else visits_qs.none()
            )
        if bdm_filter_id:
            bdm_obj = _resolve_bdm_scope(request.user, bdm_filter_id)
            visits_qs = (
                visits_qs.filter(Q(assigned_to_id=bdm_obj.id) | Q(lead__bdm_id=bdm_obj.id))
                if bdm_obj
                else visits_qs.none()
            )
        if (
            manager_filter_id
            or team_filter_id
            or bdm_filter_id
            or request.query_params.get("status")
            or request.query_params.get("q")
        ):
            sub_qs = sub_qs.filter(lead_id__in=all_leads.values_list("id", flat=True))
        if submitted_by_id:
            sub_qs = sub_qs.filter(
                Q(submitted_by_id=submitted_by_id) | Q(first_submitted_by_id=submitted_by_id)
            )
        if date_from or date_to:
            sub_qs = _apply_local_date_range(sub_qs, "submitted_at", date_from, date_to)

        bdm_count_qs = User.objects.filter(role=User.Role.BDM, is_active_user=True)
        tl_count_qs = User.objects.filter(role=User.Role.TL, is_active_user=True)
        if is_company_admin(request.user) and request.user.organization_id:
            bdm_count_qs = bdm_count_qs.filter(organization_id=request.user.organization_id)
            tl_count_qs = tl_count_qs.filter(organization_id=request.user.organization_id)

        payload = {
            "total_projects": projects.count(),
            "active_projects": projects.filter(is_active=True).count(),
            "total_companies": total_companies,
            "total_products": products_qs.filter(is_active=True).count(),
            "total_leads": total_leads,
            "orders_confirmed": confirmed,
            "follow_ups_due_today": due_today,
            "overdue_follow_ups": overdue,
            "conversion_rate": round((confirmed / total_leads * 100) if total_leads else 0, 1),
            "total_bdm": bdm_count_qs.count(),
            "total_tl": tl_count_qs.count(),
            "project_stats": project_stats,
            "company_stats": company_stats,
            "product_stats": product_stats,
            "team_stats": team_stats,
            "disposition": list(disposition),
            "forms_filled_today": _apply_local_date_range(sub_qs, "submitted_at", today, today).count(),
            "visits_scheduled_today": visits_qs.filter(scheduled_date=today).count(),
            "upcoming_team_visits": LeadVisitSerializer(visits_qs[:12], many=True).data,
            "recent_submissions": FormSubmissionSerializer(sub_qs[:8], many=True).data,
            "pending_verifications": [],
            "submission_pins": _build_submission_map_pins(sub_qs, request=request),
            "filter_summary": _build_filter_summary(request, request.user),
        }
        try:
            from .permissions import verification_works_for_user
            from .serializers import VerificationWorkSerializer

            pending_qs = verification_works_for_user(request.user).filter(
                status__in=["open", "reopened", "assigned", "in_progress"]
            )
            if pid:
                pending_qs = pending_qs.filter(lead__project_id=pid)
            if manager_filter_id or team_filter_id or bdm_filter_id or product_filter_id or company_filter_id or date_from or date_to:
                pending_qs = pending_qs.filter(lead_id__in=all_leads.values_list("id", flat=True))
            payload["pending_verifications"] = VerificationWorkSerializer(pending_qs[:12], many=True).data
        except Exception:
            payload["pending_verifications"] = []
        try:
            pids = (
                [pid]
                if pid
                else list(all_leads.values_list("project_id", flat=True).distinct())
            )
            payload["money_metrics"] = aggregate_money_metrics(all_leads, project_ids=pids)
        except Exception:
            payload["money_metrics"] = {
                "has_money": False,
                "metrics": [],
                "total_collection": 0,
                "total_pending": 0,
                "total_deal_value": 0,
            }
        return Response(payload)


class AdminExportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied("Only Admin can export reports.")
        from .exports import export_leads_csv, export_admin_report_pdf, export_admin_report_xlsx

        response = AdminDashboardView().get(request)
        stamp = timezone.localdate().isoformat()
        project = request.query_params.get("project") or "all"
        fmt = (request.query_params.get("format") or request.query_params.get("export_format") or "xlsx").lower()
        leads_qs = admin_filter_leads(
            request,
            leads_for_user(request.user)
            .select_related("project", "bdm", "merchant", "product")
            .prefetch_related(
                "form_submissions",
                "form_submissions__custom_form",
                "form_submissions__submitted_by",
                "form_submissions__first_submitted_by",
                "form_submissions__last_updated_by",
            ),
        )
        leads = list(leads_qs[:5000])
        if fmt == "csv":
            return export_leads_csv(leads, filename=f"crm_{stamp}.csv")
        if fmt == "pdf":
            return export_admin_report_pdf(
                response.data, leads=leads, filename=f"crm_report_{project}_{stamp}.pdf"
            )
        return export_admin_report_xlsx(
            response.data, leads=leads, filename=f"crm_report_{project}_{stamp}.xlsx"
        )


class AdminDigestView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not is_admin(request.user):
            raise PermissionDenied("Only Admin can trigger digests.")
        from .digest import send_daily_digest

        oid = None if is_superadmin(request.user) else getattr(request.user, "organization_id", None)
        username = request.data.get("username")
        user_id = None
        if username:
            target_qs = User.objects.filter(username=username)
            if oid:
                target_qs = target_qs.filter(organization_id=oid)
            target = target_qs.first()
            if not target:
                return Response({"detail": f"User not found: {username}"}, status=status.HTTP_404_NOT_FOUND)
            user_id = target.id

        result = send_daily_digest(user_id=user_id, organization_id=oid)
        return Response(result)


class FollowUpsHubView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        today = timezone.localdate()
        closed = [Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]
        base = (
            leads_for_user(request.user)
            .select_related("merchant", "bdm", "project", "product")
            .exclude(status__in=closed)
            .exclude(follow_up_date__isnull=True)
        )
        # Apply project, team, bdm, manager, product, company, status, q; treat from/to as follow_up_date if no date_field
        base = filter_by_project(request, base)
        team_id = _parse_int(request.query_params.get("team"), "team")
        bdm_id = _parse_int(request.query_params.get("bdm"), "bdm")
        manager_id = _parse_int(request.query_params.get("manager"), "manager")
        product_id = _parse_int(request.query_params.get("product"), "product")
        company_id = _parse_int(request.query_params.get("company"), "company")
        status_f = (request.query_params.get("status") or "").strip()
        q = (request.query_params.get("q") or "").strip()
        win = _resolve_date_window(request)
        if team_id:
            team, m_ids = _resolve_team_scope(request.user, team_id)
            base = base.filter(project_id=team.project_id, bdm_id__in=m_ids) if team and m_ids is not None else base.none()
        if manager_id:
            mgr, m_ids = _resolve_manager_scope(request.user, manager_id)
            base = base.filter(bdm_id__in=m_ids) if mgr else base.none()
        if bdm_id:
            bdm_obj = _resolve_bdm_scope(request.user, bdm_id)
            base = base.filter(bdm_id=bdm_obj.id) if bdm_obj else base.none()
        if product_id:
            base = base.filter(product_id=product_id)
        if company_id:
            base = base.filter(merchant_id=company_id)
        if status_f:
            base = base.filter(status=status_f)
        if win["from"]:
            base = base.filter(follow_up_date__gte=win["from"])
        if win["to"]:
            base = base.filter(follow_up_date__lte=win["to"])
        if q:
            base = base.filter(
                Q(merchant__name__icontains=q)
                | Q(merchant__mobile__icontains=q)
                | Q(merchant__city__icontains=q)
                | Q(bdm__first_name__icontains=q)
                | Q(bdm__username__icontains=q)
                | Q(notes__icontains=q)
            )
        overdue_qs = base.filter(follow_up_date__lt=today).order_by("follow_up_date")
        due_today_qs = base.filter(follow_up_date=today).order_by("merchant__name")
        upcoming_qs = base.filter(
            follow_up_date__gt=today,
            follow_up_date__lte=today + timedelta(days=7),
        ).order_by("follow_up_date")

        return Response({
            "counts": {
                "overdue": overdue_qs.count(),
                "due_today": due_today_qs.count(),
                "upcoming": upcoming_qs.count(),
            },
            "overdue": LeadSerializer(overdue_qs[:100], many=True).data,
            "due_today": LeadSerializer(due_today_qs[:100], many=True).data,
            "upcoming": LeadSerializer(upcoming_qs[:100], many=True).data,
        })


class AlertsHubView(APIView):
    """Actionable ops alerts scoped to the user's leads and team."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        today = timezone.localdate()
        closed = [Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]
        user = request.user
        leads_qs = _apply_lead_filters(request, leads_for_user(user))
        base = (
            leads_qs.select_related("merchant", "bdm", "project", "product")
            .exclude(status__in=closed)
            .exclude(follow_up_date__isnull=True)
        )
        overdue_qs = base.filter(follow_up_date__lt=today).order_by("follow_up_date")
        due_today_qs = base.filter(follow_up_date=today).order_by("merchant__name")

        pending_docs_qs = (
            LeadDocument.objects.filter(
                lead__in=leads_qs,
                verification_status=LeadDocument.VerificationStatus.PENDING,
            )
            .filter(
                Q(gst_file__isnull=False)
                | Q(pan_file__isnull=False)
                | Q(cheque_file__isnull=False)
            )
            .exclude(gst_file="", pan_file="", cheque_file="")
            .select_related("lead", "lead__merchant", "lead__bdm", "lead__project")
            .order_by("-uploaded_at")
        )

        visit_scope = visits_for_user(user)
        project_id = _parse_int(request.query_params.get("project"), "project")
        team_id = _parse_int(request.query_params.get("team"), "team")
        bdm_id = _parse_int(request.query_params.get("bdm"), "bdm")
        manager_id = _parse_int(request.query_params.get("manager"), "manager")
        if project_id:
            visit_scope = visit_scope.filter(lead__project_id=project_id)
        if team_id:
            team, m_ids = _resolve_team_scope(user, team_id)
            visit_scope = visit_scope.filter(Q(assigned_to_id__in=m_ids) | Q(lead__bdm_id__in=m_ids)) if team and m_ids is not None else visit_scope.none()
        if bdm_id:
            bdm_obj = _resolve_bdm_scope(user, bdm_id)
            visit_scope = visit_scope.filter(Q(assigned_to_id=bdm_obj.id) | Q(lead__bdm_id=bdm_obj.id)) if bdm_obj else visit_scope.none()
        if manager_id:
            mgr, m_ids = _resolve_manager_scope(user, manager_id)
            visit_scope = visit_scope.filter(Q(assigned_to_id__in=m_ids) | Q(lead__bdm_id__in=m_ids)) if mgr else visit_scope.none()
        missed_visits_qs = (
            visit_scope.filter(
                Q(status=LeadVisit.Status.MISSED)
                | Q(status=LeadVisit.Status.SCHEDULED, scheduled_date__lt=today),
                scheduled_date__gte=today - timedelta(days=14),
            )
            .select_related("lead", "lead__merchant", "lead__project", "assigned_to")
            .order_by("scheduled_date")
        )

        duplicate_groups = (
            leads_qs.values("merchant_id")
            .annotate(c=Count("id"))
            .filter(c__gt=1)
            .count()
        )

        visible_ids = list(users_for_user(user).values_list("id", flat=True))
        target_qs = monthly_targets(
            SalesTarget.objects.filter(user_id__in=visible_ids, user__is_active_user=True)
            .select_related("user", "project"), today.year, today.month,
        )
        if project_id:
            target_qs = target_qs.filter(Q(project_id=project_id) | Q(project__isnull=True))

        if project_id:
            target_qs = targets_for_project(target_qs).values()
        targets_at_risk = []
        for t in target_qs:
            if not t.target_confirmed:
                continue
            month_leads = Lead.objects.filter(
                bdm=t.user,
                created_at__year=today.year,
                created_at__month=today.month,
            )
            if t.project_id or project_id:
                month_leads = month_leads.filter(project_id=t.project_id or project_id)
            actual_c = month_leads.filter(status=Lead.Status.ORDER_CONFIRMED).count()
            pct = round((actual_c / t.target_confirmed * 100) if t.target_confirmed else 0, 1)
            if today.day >= 10 and pct < 50:
                targets_at_risk.append({
                    "user_id": t.user_id,
                    "user_name": t.user.get_full_name() or t.user.username,
                    "project_name": t.project.name if t.project_id else "All projects",
                    "target_confirmed": t.target_confirmed,
                    "actual_confirmed": actual_c,
                    "confirmed_pct": pct,
                })
        targets_at_risk.sort(key=lambda r: r["confirmed_pct"])

        team_overdue = []
        if user.role != User.Role.BDM:
            team_overdue = [
                {
                    "bdm_id": row["bdm_id"],
                    "name": row["bdm__first_name"] or row["bdm__username"],
                    "username": row["bdm__username"],
                    "overdue": row["overdue"],
                }
                for row in overdue_qs.values("bdm_id", "bdm__first_name", "bdm__username")
                .annotate(overdue=Count("id"))
                .order_by("-overdue")[:15]
            ]

        pending_documents = [
            {
                "id": doc.id,
                "lead_id": doc.lead_id,
                "merchant_name": doc.lead.merchant.name,
                "project_name": doc.lead.project.name,
                "bdm_name": doc.lead.bdm.get_full_name() or doc.lead.bdm.username,
                "uploaded_at": doc.uploaded_at.isoformat(),
            }
            for doc in pending_docs_qs[:50]
        ]

        return Response({
            "counts": {
                "overdue_follow_ups": overdue_qs.count(),
                "due_today": due_today_qs.count(),
                "pending_documents": pending_docs_qs.count(),
                "missed_visits": missed_visits_qs.count(),
                "targets_at_risk": len(targets_at_risk),
                "duplicate_groups": duplicate_groups,
            },
            "team_overdue": team_overdue,
            "overdue_follow_ups": LeadSerializer(overdue_qs[:30], many=True).data,
            "due_today": LeadSerializer(due_today_qs[:30], many=True).data,
            "pending_documents": pending_documents,
            "missed_visits": LeadVisitSerializer(missed_visits_qs[:30], many=True).data,
            "targets_at_risk": targets_at_risk[:20],
        })


def monthly_targets(qs, year, month):
    """Latest explicit goal per user and project as of the requested month.

    No scheduled job or writes on GET. Earlier months and future overrides stay independent.
    """
    from django.db.models import Window
    from django.db.models.functions import RowNumber

    return qs.filter(Q(year__lt=year) | Q(year=year, month__lte=month)).annotate(
        revision=Window(RowNumber(), partition_by=[F("user_id"), F("project_id")],
                        order_by=[F("year").desc(), F("month").desc(), F("pk").desc()])
    ).filter(revision=1)


def targets_for_project(rows):
    """Prefer an explicit project goal over the user-wide fallback, including zero."""
    selected = {}
    for target in rows:
        if target.project_id or target.user_id not in selected:
            selected[target.user_id] = target
    return selected


class PerformanceReportView(APIView):
    """BDM leaderboard, disposition and weekly trend for the visible hierarchy."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        today = timezone.localdate()
        qs = dashboard_filter_leads(request, leads_for_user(request.user))
        win = _resolve_date_window(request)

        total = qs.count()
        confirmed = qs.filter(status=Lead.Status.ORDER_CONFIRMED).count()
        due_today = qs.filter(follow_up_date=today).count()
        overdue = qs.filter(follow_up_date__lt=today).exclude(
            status__in=[Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]
        ).count()
        conversion = round((confirmed / total * 100) if total else 0, 1)
        disposition = list(qs.values("status").annotate(count=Count("id")).order_by("-count"))

        bdm_rows = (
            qs.values("bdm_id", "bdm__first_name", "bdm__username", "bdm__role")
            .annotate(
                lead_count=Count("id"),
                confirmed=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
                follow_ups_today=Count("id", filter=Q(follow_up_date=today)),
                overdue=Count(
                    "id",
                    filter=Q(follow_up_date__lt=today)
                    & ~Q(status__in=[Lead.Status.ORDER_CONFIRMED, Lead.Status.NOT_INTERESTED]),
                ),
            )
            .order_by("-confirmed", "-lead_count", "bdm_id")
        )
        bdm_stats = [
            {
                "id": row["bdm_id"],
                "name": row["bdm__first_name"] or row["bdm__username"],
                "username": row["bdm__username"],
                "role": row["bdm__role"],
                "lead_count": row["lead_count"],
                "confirmed": row["confirmed"],
                "conversion": round((row["confirmed"] / row["lead_count"] * 100) if row["lead_count"] else 0, 1),
                "follow_ups_today": row["follow_ups_today"],
                "overdue": row["overdue"],
            }
            for row in bdm_rows
        ]

        # Attach current-month sales targets (project-scoped when filter set)
        project_id = _parse_int(request.query_params.get("project"), "project")
        target_qs = monthly_targets(SalesTarget.objects.filter(user_id__in=[r["id"] for r in bdm_stats]), today.year, today.month)
        if project_id:
            target_qs = target_qs.filter(Q(project_id=project_id) | Q(project__isnull=True))
        else:
            target_qs = target_qs.filter(project__isnull=True)
        targets_by_user = targets_for_project(target_qs)
        # Monthly progress is independent of the report date window.
        month_qs = leads_for_user(request.user).filter(
            bdm_id__in=[r["id"] for r in bdm_stats],
            created_at__year=today.year,
            created_at__month=today.month,
        )
        if project_id:
            month_qs = month_qs.filter(project_id=project_id)
        month_by_bdm = {
            row["bdm_id"]: row
            for row in month_qs.values("bdm_id").annotate(
                lead_count=Count("id"),
                confirmed=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
        }
        for row in bdm_stats:
            t = targets_by_user.get(row["id"])
            m = month_by_bdm.get(row["id"], {})
            actual_c = m.get("confirmed", 0)
            actual_l = m.get("lead_count", 0)
            if t:
                row["target_confirmed"] = t.target_confirmed
                row["target_leads"] = t.target_leads
                row["actual_confirmed"] = actual_c
                row["actual_leads"] = actual_l
                row["confirmed_pct"] = round(
                    (actual_c / t.target_confirmed * 100) if t.target_confirmed else 0, 1
                )
                row["leads_pct"] = round(
                    (actual_l / t.target_leads * 100) if t.target_leads else 0, 1
                )
            else:
                row["target_confirmed"] = None
                row["target_leads"] = None
                row["actual_confirmed"] = actual_c
                row["actual_leads"] = actual_l
                row["confirmed_pct"] = None
                row["leads_pct"] = None

        trend_qs = qs if (win["from"] or win["to"]) else qs.filter(created_at__date__gte=today - timedelta(weeks=8))
        weekly_trend = [
            {
                "week": row["week"].date().isoformat() if row["week"] else None,
                "leads": row["leads"],
                "confirmed": row["confirmed"],
            }
            for row in trend_qs
            .annotate(week=TruncWeek("created_at"))
            .values("week")
            .annotate(
                leads=Count("id"),
                confirmed=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            .order_by("week")
        ]

        product_rows = (
            qs.exclude(product_id__isnull=True)
            .values("product_id", "product__name")
            .annotate(
                lead_count=Count("id"),
                confirmed_count=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            .order_by("-lead_count")[:10]
        )
        top_products = [
            {
                "id": row["product_id"],
                "name": row["product__name"],
                "lead_count": row["lead_count"],
                "confirmed_count": row["confirmed_count"],
                "conversion": round(
                    (row["confirmed_count"] / row["lead_count"] * 100) if row["lead_count"] else 0, 1
                ),
            }
            for row in product_rows
        ]

        perf_sub_qs = FormSubmission.objects.filter(lead_id__in=qs.values_list("id", flat=True))
        submitted_by_id = _parse_int(request.query_params.get("submitted_by"), "submitted_by")
        if submitted_by_id:
            perf_sub_qs = perf_sub_qs.filter(
                Q(submitted_by_id=submitted_by_id) | Q(first_submitted_by_id=submitted_by_id)
            )
        if win["from"] or win["to"]:
            perf_sub_qs = _apply_local_date_range(perf_sub_qs, "submitted_at", win["from"], win["to"])

        return Response({
            "summary": {
                "total_leads": total,
                "orders_confirmed": confirmed,
                "conversion_rate": conversion,
                "follow_ups_due_today": due_today,
                "overdue_follow_ups": overdue,
            },
            "disposition": disposition,
            "bdm_stats": bdm_stats,
            "weekly_trend": weekly_trend,
            "top_products": top_products,
            "submission_pins": _build_submission_map_pins(perf_sub_qs, request=request),
            "filter_summary": _build_filter_summary(request, request.user),
        })


class SalesTargetViewSet(viewsets.ModelViewSet):
    queryset = SalesTarget.objects.select_related("user", "project", "created_by")
    serializer_class = SalesTargetSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if user.role == User.Role.BDM and not can_manage_team_members(user):
            qs = qs.filter(user=user)
        else:
            visible = users_for_user(user).values_list("id", flat=True)
            qs = qs.filter(user_id__in=visible)
        year = _parse_int(self.request.query_params.get("year"), "year")
        month = _parse_int(self.request.query_params.get("month"), "month")
        project = self.request.query_params.get("project")
        bdm = _parse_int(self.request.query_params.get("user") or self.request.query_params.get("bdm"), "bdm")
        team_id = _parse_int(self.request.query_params.get("team"), "team")
        manager_id = _parse_int(self.request.query_params.get("manager"), "manager")
        q = (self.request.query_params.get("q") or "").strip()
        if self.action == "list" and year and month:
            if not 1 <= month <= 12 or not 1 <= year <= 9999:
                raise ValidationError({"detail": "Invalid target month."})
            qs = monthly_targets(qs, year, month)
        else:
            if year:
                qs = qs.filter(year=year)
            if month:
                qs = qs.filter(month=month)
        if project == "null" or project == "":
            qs = qs.filter(project__isnull=True)
        elif project:
            pid = _parse_int(project, "project")
            qs = qs.filter(Q(project_id=pid) | Q(project__isnull=True))
        if team_id:
            team, member_ids = _resolve_team_scope(user, team_id)
            if not team or member_ids is None:
                return qs.none()
            qs = qs.filter(user_id__in=member_ids)
        if manager_id:
            mgr, m_ids = _resolve_manager_scope(user, manager_id)
            if not mgr:
                return qs.none()
            qs = qs.filter(user_id__in=m_ids)
        if bdm:
            qs = qs.filter(user_id=bdm)
        if q:
            qs = qs.filter(
                Q(user__username__icontains=q)
                | Q(user__first_name__icontains=q)
                | Q(user__last_name__icontains=q)
            )
        return qs.order_by("-year", "-month", "user__first_name")

    def _can_manage(self):
        user = self.request.user
        from .page_access import user_can_access_page
        return can_manage_team_members(user) or (
            user.role in (User.Role.MANAGER, User.Role.TL) and user_can_access_page(user, "targets")
        )

    def _check_target_user(self, target_user):
        actor = self.request.user
        if (target_user.role == User.Role.SUPERADMIN or not target_user.is_active_user
                or target_user.organization_id != actor.organization_id):
            raise PermissionDenied("Cannot set target for this user.")
        if not is_company_admin(actor) and target_user.id not in ({actor.id} | get_descendant_ids(actor)):
            raise PermissionDenied("Cannot set target for this user.")

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        if not self._can_manage():
            raise PermissionDenied("You do not have permission to set targets.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        user = User.objects.select_for_update().get(pk=fields["user"].pk)
        self._check_target_user(user)
        project = fields.get("project")
        if project and (project.organization_id != user.organization_id
                        or not user_can_access_project(request.user, project.pk)):
            raise PermissionDenied("Cannot set targets for this project.")
        # Lock the parent even for org-wide targets (SQL NULL is not unique).
        key = dict(user=user, project=project, year=fields["year"], month=fields["month"])
        target = SalesTarget.objects.filter(**key).order_by("-pk").first()
        created = target is None
        if created:
            target = SalesTarget(**key)
        for field in ("target_confirmed", "target_leads"):
            if field in fields:
                setattr(target, field, fields[field])
        target.created_by = request.user
        target.save()
        return Response(self.get_serializer(target).data, status=201 if created else 200)

    def perform_update(self, serializer):
        if not self._can_manage():
            raise PermissionDenied("You do not have permission to edit targets.")
        instance = serializer.instance
        self._check_target_user(instance.user)
        if instance.project_id and not user_can_access_project(self.request.user, instance.project_id):
            raise PermissionDenied("Cannot update this project target.")
        for field in ("user", "project", "year", "month"):
            if field in serializer.validated_data and serializer.validated_data[field] != getattr(instance, field):
                raise ValidationError({"detail": "Save a separate target for the new month or scope."})
        serializer.save()

    def perform_destroy(self, instance):
        if not self._can_manage():
            raise PermissionDenied("You do not have permission to delete targets.")
        self._check_target_user(instance.user)
        if instance.project_id and not user_can_access_project(self.request.user, instance.project_id):
            raise PermissionDenied("Cannot delete this project target.")
        instance.delete()

    def list(self, request, *args, **kwargs):
        qs = self.get_queryset()
        data = []
        year = _parse_int(request.query_params.get("year"), "year")
        month = _parse_int(request.query_params.get("month"), "month")
        rows = list(qs)
        totals = {}
        if year and month:
            counts = Lead.objects.filter(
                bdm_id__in={t.user_id for t in rows}, created_at__year=year, created_at__month=month,
            ).values("bdm_id", "project_id").annotate(
                leads=Count("id"), confirmed=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)),
            )
            for group in counts:
                for scope in {group["project_id"], None}:
                    pair = totals.setdefault((group["bdm_id"], scope), [0, 0])
                    pair[0] += group["leads"]
                    pair[1] += group["confirmed"]
        for t in rows:
            row = SalesTargetSerializer(t).data
            if year and month:
                actual_l, actual_c = totals.get((t.user_id, t.project_id), (0, 0))
                row.update(year=year, month=month, inherited=(t.year, t.month) != (year, month))
            else:
                month_leads = Lead.objects.filter(bdm=t.user, created_at__year=t.year, created_at__month=t.month)
                if t.project_id:
                    month_leads = month_leads.filter(project_id=t.project_id)
                actual_l = month_leads.count()
                actual_c = month_leads.filter(status=Lead.Status.ORDER_CONFIRMED).count()
            row["actual_leads"] = actual_l
            row["actual_confirmed"] = actual_c
            row["confirmed_pct"] = round(
                (actual_c / t.target_confirmed * 100) if t.target_confirmed else 0, 1
            )
            row["leads_pct"] = round(
                (actual_l / t.target_leads * 100) if t.target_leads else 0, 1
            )
            data.append(row)
        return Response(data)


class MerchantViewSet(viewsets.ModelViewSet):
    queryset = Merchant.objects.all().order_by("-created_at")
    serializer_class = MerchantSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return filter_by_project(self.request, super().get_queryset())

    def perform_create(self, serializer):
        if not can_manage_merchants(self.request.user):
            raise PermissionDenied("Only Admin, Manager, or TL can directly create merchants.")
        project = serializer.validated_data["project"]
        if not user_can_access_project(self.request.user, project.id):
            raise PermissionDenied("You do not have access to this project.")
        serializer.save()

    def perform_update(self, serializer):
        if not can_manage_merchants(self.request.user):
            raise PermissionDenied("Only Admin, Manager, or TL can edit merchants.")
        serializer.save()

    def perform_destroy(self, instance):
        if not can_manage_merchants(self.request.user):
            raise PermissionDenied("Only Admin, Manager, or TL can delete merchants.")
        instance.delete()


class LeadViewSet(viewsets.ModelViewSet):
    queryset = Lead.objects.all()
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        base = leads_for_user(self.request.user).select_related(
            "merchant", "bdm", "project", "product", "project__custom_form"
        ).prefetch_related(
            "project__products", "documents",
            "form_submissions",
            "form_submissions__custom_form",
            "form_submissions__submitted_by",
            "form_submissions__first_submitted_by",
            "form_submissions__last_updated_by",
            "submission_history",
            "submission_history__submitted_by",
        )
        # Detail / form actions must not be blanked by a stale ?project= filter
        detail_actions = {
            "retrieve",
            "update",
            "partial_update",
            "destroy",
            "workspace",
            "form_submission",
            "upload_documents",
            "upload_form_file",
            "verify_documents",
            "download_document",
            "follow_up",
            "log_call",
            "reassign",
            "activity",
        }
        if getattr(self, "action", None) in detail_actions:
            return base.order_by("-updated_at")

        qs = _apply_lead_filters(self.request, base, enforce_org_admin=False, allow_q=True)
        return qs.annotate(last_submission=Max("form_submissions__submitted_at")).order_by(
            F("last_submission").desc(nulls_last=True), "-created_at", "-pk"
        )

    @action(detail=False, methods=["get"])
    def export(self, request):
        from .exports import export_leads_csv, export_leads_pdf, export_leads_xlsx

        qs = list(self.get_queryset()[:5000])
        project = request.query_params.get("project")
        stamp = timezone.localdate().isoformat()
        fmt = (request.query_params.get("format") or request.query_params.get("export_format") or "xlsx").lower()
        summary = _build_filter_summary(request, request.user)
        if fmt == "csv":
            return export_leads_csv(qs, filename=f"crm_{stamp}.csv")
        if fmt == "pdf":
            return export_leads_pdf(
                qs, filename=f"leads_{project or 'all'}_{stamp}.pdf", filter_summary=summary
            )
        return export_leads_xlsx(
            qs, filename=f"leads_{project or 'all'}_{stamp}.xlsx", filter_summary=summary
        )

    @action(detail=False, methods=["get"])
    def pipeline(self, request):
        """Board data: leads grouped by status (capped for UI)."""
        # Stable board column order (matches frontend LEAD_STATUSES)
        status_order = [
            Lead.Status.INTERESTED,
            Lead.Status.FOLLOW_UP,
            Lead.Status.CALLBACK,
            Lead.Status.ORDER_CONFIRMED,
            Lead.Status.NOT_INTERESTED,
        ]
        columns = {key: [] for key in status_order}
        qs = self.get_queryset()[:500]
        for lead in qs:
            columns.setdefault(lead.status, []).append(LeadSerializer(lead).data)
        counts = {k: len(v) for k, v in columns.items()}
        return Response({"columns": columns, "counts": counts, "total": sum(counts.values())})

    @action(detail=False, methods=["get"], url_path="check-duplicate")
    def check_duplicate(self, request):
        mobile = (request.query_params.get("mobile") or "").strip()
        project_id = request.query_params.get("project") or request.query_params.get("project_id")
        exclude = request.query_params.get("exclude_lead")
        if not mobile or not project_id:
            return Response({"detail": "mobile and project are required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            project_id = int(project_id)
            exclude_id = int(exclude) if exclude else None
        except (TypeError, ValueError):
            raise ValidationError({"detail": "Project and excluded lead must be valid IDs."})
        if not user_can_access_project(request.user, project_id):
            raise PermissionDenied("You do not have access to this project.")
        matches = find_duplicate_leads(
            request.user, project_id, mobile, exclude_lead_id=exclude_id,
        )
        return Response({
            "duplicate": len(matches) > 0,
            "count": len(matches),
            "leads": LeadSerializer(matches, many=True).data,
        })

    @action(detail=False, methods=["get"])
    def duplicates(self, request):
        qs = filter_by_project(request, leads_for_user(request.user))
        dup_ids = (
            qs.values("merchant_id")
            .annotate(c=Count("id"))
            .filter(c__gt=1)
            .values_list("merchant_id", flat=True)
        )
        leads = (
            qs.filter(merchant_id__in=dup_ids)
            .select_related("merchant", "bdm", "product", "project")
            .order_by("merchant__name", "-updated_at")
        )
        groups: dict[int, dict] = {}
        for lead in leads:
            g = groups.setdefault(
                lead.merchant_id,
                {
                    "merchant_id": lead.merchant_id,
                    "merchant_name": lead.merchant.name,
                    "mobile": lead.merchant.mobile,
                    "project_id": lead.project_id,
                    "project_name": lead.project.name,
                    "lead_count": 0,
                    "leads": [],
                },
            )
            g["lead_count"] += 1
            g["leads"].append(LeadSerializer(lead).data)
        group_list = sorted(groups.values(), key=lambda g: (-g["lead_count"], g["merchant_name"]))
        return Response({
            "count": len(group_list),
            "duplicate_leads": sum(g["lead_count"] for g in group_list),
            "groups": group_list,
        })


    def get_serializer_class(self):
        if self.action == "create":
            return LeadCreateSerializer
        if self.action in ("update", "partial_update"):
            return LeadUpdateSerializer
        return LeadSerializer

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        return Response(LeadSerializer(instance, context={"request": request, "include_history": True}).data)

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = LeadCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        project = serializer.validated_data["project"]
        Project.objects.select_for_update().get(pk=project.pk)
        if not serializer.validated_data["force"]:
            mobile = serializer.validated_data["merchant_mobile"]
            matches = find_duplicate_leads(request.user, project.id, mobile)
            if matches:
                return Response(
                    {
                        "detail": "A lead with this mobile already exists in this project.",
                        "duplicate": True,
                        "leads": LeadSerializer(matches, many=True, context={"request": request}).data,
                    },
                    status=status.HTTP_409_CONFLICT,
                )
        lead = serializer.save()
        return Response(
            LeadSerializer(lead, context={"request": request, "include_history": True}).data,
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = LeadUpdateSerializer(
            instance, data=request.data, partial=partial, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        lead = serializer.save()
        return Response(LeadSerializer(lead, context={"request": request, "include_history": True}).data)

    def destroy(self, request, *args, **kwargs):
        if not can_delete_leads(request.user):
            raise PermissionDenied("Only Admin or Manager can delete leads.")
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        bdm = serializer.validated_data.get("bdm") or self.request.user
        serializer.save(bdm=bdm)

    @action(detail=True, methods=["patch"])
    def follow_up(self, request, pk=None):
        lead = self.get_object()
        today = timezone.localdate()
        lead.status = Lead.Status.FOLLOW_UP
        if "follow_up_date" in request.data:
            lead.follow_up_date = request.data["follow_up_date"] or None
        if "notes" in request.data and request.data["notes"]:
            note = request.data["notes"]
            lead.notes = f"{lead.notes}\n[{today}] {note}".strip() if lead.notes else f"[{today}] {note}"
        lead.save()
        return Response(LeadSerializer(lead, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="log-call")
    def log_call(self, request, pk=None):
        lead = self.get_object()
        today = timezone.localdate()
        outcome = (request.data.get("outcome") or "").strip()
        note = (request.data.get("notes") or "").strip()
        labels = {
            "answered": "Answered",
            "no_answer": "No answer",
            "busy": "Busy",
            "callback": "Callback requested",
            "interested": "Interested",
            "not_interested": "Not interested",
        }
        if outcome not in labels:
            return Response({"detail": "Invalid outcome."}, status=status.HTTP_400_BAD_REQUEST)

        actor = request.user.get_full_name() or request.user.username
        stamp = f"[{today}] Call ({labels[outcome]})"
        if note:
            stamp = f"{stamp}: {note}"
        lead.notes = f"{lead.notes}\n{stamp}".strip() if lead.notes else stamp

        if outcome == "callback":
            lead.status = Lead.Status.CALLBACK
        elif outcome == "interested":
            lead.status = Lead.Status.INTERESTED
        elif outcome == "not_interested":
            lead.status = Lead.Status.NOT_INTERESTED
        elif outcome in ("no_answer", "busy"):
            lead.status = Lead.Status.FOLLOW_UP

        if request.data.get("follow_up_date"):
            lead.follow_up_date = request.data["follow_up_date"]

        lead.save()

        from .audit import log_audit

        log_audit(
            request.user,
            action="lead.call_logged",
            entity_type="Lead",
            entity_id=lead.id,
            message=f"Call logged for {lead.merchant.name}: {labels[outcome]}",
            meta={"outcome": outcome, "actor": actor},
        )
        return Response(LeadSerializer(lead).data)

    @action(detail=True, methods=["patch"])
    def reassign(self, request, pk=None):
        if not can_reassign_leads(request.user):
            raise PermissionDenied("Only Admin, Manager or TL can reassign leads.")
        lead = self.get_object()
        bdm_id = request.data.get("bdm")
        if not bdm_id:
            return Response({"detail": "bdm is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            new_bdm = User.objects.get(id=bdm_id, is_active_user=True)
        except User.DoesNotExist:
            return Response({"detail": "Target user not found."}, status=status.HTTP_404_NOT_FOUND)
        if not can_reassign_to(request.user, new_bdm):
            raise PermissionDenied("Cannot reassign to this user.")
        if new_bdm.id == lead.bdm_id:
            return Response({"detail": "Lead is already assigned to this user."}, status=status.HTTP_400_BAD_REQUEST)

        old_bdm = lead.bdm
        old_name = old_bdm.get_full_name() or old_bdm.username
        new_name = new_bdm.get_full_name() or new_bdm.username
        note = (request.data.get("notes") or "").strip()
        lead.bdm = new_bdm
        stamp = f"[{timezone.localdate()}] Reassigned from {old_name} to {new_name}"
        if note:
            stamp = f"{stamp}: {note}"
        lead.notes = f"{lead.notes}\n{stamp}".strip() if lead.notes else stamp
        lead.save(update_fields=["bdm", "notes", "updated_at"])

        from .audit import log_audit
        from .models import Notification

        log_audit(
            request.user,
            action="lead.reassigned",
            entity_type="Lead",
            entity_id=lead.id,
            message=f"Lead {lead.merchant.name} reassigned {old_name} → {new_name}",
            meta={"from_bdm": old_bdm.id, "to_bdm": new_bdm.id},
        )
        Notification.objects.create(
            user=new_bdm,
            message=f"Lead assigned to you: {lead.merchant.name}",
            link=f"/leads?lead={lead.id}",
        )
        if old_bdm.id != request.user.id:
            Notification.objects.create(
                user=old_bdm,
                message=f"Lead reassigned away: {lead.merchant.name} → {new_name}",
                link=f"/leads?lead={lead.id}",
            )
        return Response(LeadSerializer(lead).data)

    @action(detail=True, methods=["post"])
    def merge(self, request, pk=None):
        if not can_reassign_leads(request.user):
            raise PermissionDenied("Only Admin, Manager or TL can merge leads.")
        primary = self.get_object()
        source_ids = request.data.get("source_ids") or []
        if not source_ids:
            return Response({"detail": "source_ids is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(source_ids, list):
            return Response({"detail": "source_ids must be a list."}, status=status.HTTP_400_BAD_REQUEST)

        sources = list(
            leads_for_user(request.user)
            .filter(id__in=source_ids)
            .exclude(id=primary.id)
            .select_related("merchant", "bdm", "product")
        )
        if len(sources) != len(set(source_ids)):
            raise PermissionDenied("Cannot merge one or more leads.")

        merged_ids = []
        with transaction.atomic():
            for src in sources:
                if src.merchant_id != primary.merchant_id or src.project_id != primary.project_id:
                    return Response(
                        {"detail": "All leads must belong to the same merchant and project."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                merged_ids.append(src.id)
                if src.notes:
                    bdm_label = src.bdm.get_full_name() or src.bdm.username
                    stamp = f"[{timezone.localdate()}] Merged from lead #{src.id} ({bdm_label})"
                    block = f"{stamp}\n{src.notes}"
                    primary.notes = f"{primary.notes}\n{block}".strip() if primary.notes else block
                merged_custom = dict(primary.custom_data or {})
                for key, val in (src.custom_data or {}).items():
                    if key not in merged_custom or merged_custom[key] in (None, "", []):
                        merged_custom[key] = val
                primary.custom_data = merged_custom
                if not primary.product_id and src.product_id:
                    primary.product = src.product
                if not primary.follow_up_date and src.follow_up_date:
                    primary.follow_up_date = src.follow_up_date
                elif src.follow_up_date and primary.follow_up_date and src.follow_up_date < primary.follow_up_date:
                    primary.follow_up_date = src.follow_up_date

                FormSubmission.objects.filter(lead=src).update(lead=primary)
                LeadVisit.objects.filter(lead=src).update(lead=primary)

                src_doc = LeadDocument.objects.filter(lead=src).first()
                if src_doc:
                    pri_doc, _ = LeadDocument.objects.get_or_create(lead=primary)
                    doc_changed = False
                    for field in ("gst_file", "pan_file", "cheque_file"):
                        if not getattr(pri_doc, field) and getattr(src_doc, field):
                            setattr(pri_doc, field, getattr(src_doc, field))
                            doc_changed = True
                    if doc_changed:
                        pri_doc.save()

                src.delete()

            primary.save()

        from .audit import log_audit

        log_audit(
            request.user,
            action="lead.merged",
            entity_type="Lead",
            entity_id=primary.id,
            message=f"Merged {len(merged_ids)} duplicate lead(s) into #{primary.id} ({primary.merchant.name})",
            meta={"primary_id": primary.id, "merged_ids": merged_ids},
        )
        return Response(LeadSerializer(primary).data)

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser, FormParser])
    def upload_documents(self, request, pk=None):
        lead = self.get_object()
        doc, _ = LeadDocument.objects.get_or_create(lead=lead)
        changed = False
        for field in ("gst_file", "pan_file", "cheque_file"):
            if field in request.FILES:
                setattr(doc, field, request.FILES[field])
                changed = True
        if changed:
            doc.verification_status = LeadDocument.VerificationStatus.PENDING
            doc.verified_by = None
        doc.save()
        if changed:
            from .form_sync import sync_lead_form_data

            # Sync FormSubmission + preserve original submitter on document upload
            sync_lead_form_data(
                lead,
                lead.custom_data or {},
                actor=request.user,
                bump_submitted_at=False,
                preserve_submitter=True,
                action=FormSubmissionHistory.Action.DOCUMENT_UPLOAD,
            )
        return Response(LeadDocumentSerializer(doc, context={"request": request}).data)

    @action(detail=True, methods=["get"], url_path="download-document")
    def download_document(self, request, pk=None):
        field = request.query_params.get("field")
        if field not in ("gst_file", "pan_file", "cheque_file"):
            return Response({"detail": "Invalid field."}, status=status.HTTP_400_BAD_REQUEST)
        lead = self.get_object()
        doc = LeadDocument.objects.filter(lead=lead).first()
        if not doc:
            return Response({"detail": "No documents."}, status=status.HTTP_404_NOT_FOUND)
        f = getattr(doc, field)
        if not f:
            return Response({"detail": "File not uploaded."}, status=status.HTTP_404_NOT_FOUND)
        filename = os.path.basename(f.name)
        return FileResponse(f.open("rb"), as_attachment=True, filename=filename)

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser, FormParser], url_path="upload-form-file")
    def upload_form_file(self, request, pk=None):
        lead = self.get_object()
        field_id = (request.data.get("field_id") or request.POST.get("field_id") or "").strip()
        upload = request.FILES.get("file")
        if not field_id or not upload:
            return Response({"detail": "field_id and file are required."}, status=status.HTTP_400_BAD_REQUEST)

        # Prefer the project's form (OneToOne); fall back to active filter
        form = getattr(lead.project, "custom_form", None)
        if form is None:
            form = CustomForm.objects.filter(project=lead.project, is_active=True).first()
        if not form:
            return Response(
                {"detail": "No custom form for this project. Ask admin to publish the form."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not form.is_active:
            return Response({"detail": "Form is inactive. Ask admin to publish it."}, status=status.HTTP_400_BAD_REQUEST)

        schema = effective_form_schema(form)
        field_def = next((f for f in schema if f.get("field_id") == field_id), None)
        if not field_def:
            # Also search full schema (in case collection fields are toggled off but ID sent)
            field_def = next((f for f in (form.schema or []) if f.get("field_id") == field_id), None)
        if not field_def:
            return Response(
                {"detail": f"Unknown form field '{field_id}'. Re-save the form in Form Builder, then try again."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if field_def.get("type") != "file":
            return Response(
                {"detail": f"Field '{field_def.get('label') or field_id}' is not a file upload field."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        max_mb = float(field_def.get("max_file_mb") or 10)
        if upload.size > max_mb * 1024 * 1024:
            return Response({"detail": f"File must be under {max_mb}MB."}, status=status.HTTP_400_BAD_REQUEST)

        ext_errors = validate_single_file_field(field_def, upload.name)
        if ext_errors:
            return Response({"detail": ext_errors}, status=status.HTTP_400_BAD_REQUEST)

        file_obj, safe_name, resolved_loc, stamped, cap_mode = _process_form_file_upload(
            request, field_def, upload, lead=lead
        )
        path = default_storage.save(
            f"form_uploads/{lead.project_id}/{lead.id}/{field_id}/{safe_name}",
            file_obj,
        )
        url = default_storage.url(path)
        if not url.startswith("http"):
            url = request.build_absolute_uri(url)

        result = Response({
            "url": url,
            "name": safe_name,
            "path": path,
            "field_id": field_id,
            "stamped": stamped,
            "capture_mode": cap_mode,
            "location": resolved_loc or None,
        })

        # A lead ID may exist before the first Submit. Saving Lead, LeadDocument
        # or FormSubmission here would publish dashboard updates mid-draft.
        if not FormSubmission.objects.filter(lead=lead, custom_form=form).exists():
            FormSubmissionHistory.objects.create(
                lead=lead, custom_form=form, submitted_by=request.user,
                action=FormSubmissionHistory.Action.FILE_UPLOAD,
                answers={field_id: url}, meta=dict(result.data),
            )
            return result

        # Persist immediately so Docs tab / dashboards see the file without losing original submitter
        from .form_sync import sync_lead_form_data

        sync_lead_form_data(
            lead,
            {field_id: url},
            form=form,
            actor=request.user,
            bump_submitted_at=False,
            preserve_submitter=True,
            action=FormSubmissionHistory.Action.FILE_UPLOAD,
            meta={
                "field_id": field_id,
                "capture_mode": cap_mode,
                "stamped": stamped,
                **({"location": resolved_loc} if resolved_loc else {}),
            },
            # Publish inferred GPS only after the user submits the selected photo.
            location=None if resolved_loc.get("source") == "photo_stamp_ocr" else resolved_loc or None,
        )

        self._save_uploaded_document(lead, field_def, field_id, path, safe_name)
        return result

    @staticmethod
    def _save_uploaded_document(lead, field_def, field_id, path, safe_name):
        # Mark documents pack as pending verification for Manager/TL/Admin
        doc, _ = LeadDocument.objects.get_or_create(lead=lead)
        label_l = (field_def.get("label") or "").lower()
        fid_l = field_id.lower()
        hay = f"{label_l} {fid_l}"
        mapped = False
        try:
            from django.core.files.base import ContentFile

            with default_storage.open(path, "rb") as fh:
                content = ContentFile(fh.read(), name=safe_name)
            if "gst" in hay:
                doc.gst_file.save(safe_name, content, save=False)
                mapped = True
            elif "pan" in hay:
                doc.pan_file.save(safe_name, content, save=False)
                mapped = True
            elif any(x in hay for x in ("cheque", "check", "cancel")):
                doc.cheque_file.save(safe_name, content, save=False)
                mapped = True
        except Exception:
            mapped = False

        doc.verification_status = LeadDocument.VerificationStatus.PENDING
        doc.verified_by = None
        doc.save()

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser], url_path="upload-temp-file")
    def upload_temp_file(self, request):
        """Upload a form file cleanly BEFORE creating the lead (avoids orphan leads on step-by-step wizard)."""
        project_id = _parse_int(request.data.get("project") or request.POST.get("project"), "project")
        field_id = (request.data.get("field_id") or request.POST.get("field_id") or "").strip()
        upload = request.FILES.get("file")
        if not project_id or not field_id or not upload:
            return Response(
                {"detail": "project, field_id and file are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not user_can_access_project_form(request.user, project_id):
            raise PermissionDenied("You do not have access to this project.")
        form = CustomForm.objects.filter(project_id=project_id, is_active=True).first()
        if not form:
            return Response({"detail": "No active custom form for this project."}, status=status.HTTP_404_NOT_FOUND)
        schema = effective_form_schema(form)
        field_def = next((f for f in schema if f.get("field_id") == field_id), None)
        if not field_def:
            field_def = next((f for f in (form.schema or []) if f.get("field_id") == field_id), None)
        if not field_def or field_def.get("type") != "file":
            return Response({"detail": f"Invalid file field '{field_id}'."}, status=status.HTTP_400_BAD_REQUEST)
        max_mb = float(field_def.get("max_file_mb") or 10)
        if upload.size > max_mb * 1024 * 1024:
            return Response({"detail": f"File must be under {max_mb}MB."}, status=status.HTTP_400_BAD_REQUEST)
        ext_errors = validate_single_file_field(field_def, upload.name)
        if ext_errors:
            return Response({"detail": ext_errors}, status=status.HTTP_400_BAD_REQUEST)
        file_obj, safe_name, resolved_loc, stamped, cap_mode = _process_form_file_upload(
            request, field_def, upload, project=form.project
        )
        path = default_storage.save(
            f"form_uploads/pending/{project_id}/{request.user.id}/{field_id}/{safe_name}",
            file_obj,
        )
        url = default_storage.url(path)
        if not url.startswith("http"):
            url = request.build_absolute_uri(url)
        return Response({
            "url": url,
            "name": safe_name,
            "path": path,
            "field_id": field_id,
            "stamped": stamped,
            "capture_mode": cap_mode,
            "location": resolved_loc or None,
        })

    @action(detail=True, methods=["patch"])
    def verify_documents(self, request, pk=None):
        lead = self.get_object()
        if request.user.role not in (User.Role.ADMIN, User.Role.TL, User.Role.MANAGER):
            return Response({"detail": "Only TL/Manager/Admin can verify."}, status=status.HTTP_403_FORBIDDEN)
        doc, _ = LeadDocument.objects.get_or_create(lead=lead)
        new_status = request.data.get("verification_status", doc.verification_status)
        if new_status not in (
            LeadDocument.VerificationStatus.PENDING,
            LeadDocument.VerificationStatus.APPROVED,
            LeadDocument.VerificationStatus.REJECTED,
        ):
            return Response({"detail": "Invalid verification status."}, status=status.HTTP_400_BAD_REQUEST)
        doc.verification_status = new_status
        doc.verified_by = request.user
        doc.save()

        # Notify BDM on approve/reject
        if lead.bdm_id and lead.bdm_id != request.user.id:
            label = "approved" if new_status == LeadDocument.VerificationStatus.APPROVED else "rejected"
            if new_status in (LeadDocument.VerificationStatus.APPROVED, LeadDocument.VerificationStatus.REJECTED):
                Notification.objects.create(
                    user=lead.bdm,
                    message=f"Documents {label} for {lead.merchant.name}",
                    link=f"/leads?lead={lead.id}",
                )
        return Response(LeadDocumentSerializer(doc, context={"request": request}).data)

    def _build_activity_events(self, lead):
        events = []

        events.append({
            "id": f"lead-{lead.id}",
            "type": "lead_created",
            "title": "Lead created",
            "detail": f"{lead.merchant.name} · {lead.get_status_display()}",
            "actor": lead.bdm.get_full_name() or lead.bdm.username,
            "at": timezone.localtime(lead.created_at).isoformat(),
        })

        for visit in LeadVisit.objects.filter(lead=lead).select_related("assigned_to", "assigned_by").order_by("-created_at"):
            events.append({
                "id": f"visit-{visit.id}",
                "type": "visit",
                "title": f"Visit {visit.get_status_display().lower()}",
                "detail": f"{visit.get_visit_type_display()} · {visit.scheduled_date}"
                + (f" · {visit.remarks}" if visit.remarks else ""),
                "actor": visit.assigned_to.get_full_name() or visit.assigned_to.username,
                "at": timezone.localtime(visit.completed_at or visit.created_at).isoformat(),
                "meta": {"status": visit.status, "scheduled_date": str(visit.scheduled_date)},
            })

        hist_qs = list(
            FormSubmissionHistory.objects.filter(lead=lead, submission__isnull=False)
            .select_related("submitted_by", "custom_form")
            .order_by("-submitted_at", "-id")[:30]
        )
        if hist_qs:
            for h in hist_qs:
                actor_name = (
                    (h.submitted_by.get_full_name() or h.submitted_by.username)
                    if h.submitted_by_id
                    else "System"
                )
                ans_count = sum(1 for v in (h.answers or {}).values() if v not in (None, "", [], {}))
                events.append({
                    "id": f"form-hist-{h.id}",
                    "type": "form",
                    "title": f"Form {h.get_action_display().lower()}",
                    "detail": f"{h.custom_form.title if h.custom_form_id else 'Custom form'} · {ans_count} field(s)",
                    "actor": actor_name,
                    "at": timezone.localtime(h.submitted_at).isoformat(),
                    "meta": {"action": h.action},
                })
        else:
            for sub in FormSubmission.objects.filter(lead=lead).select_related("submitted_by", "custom_form").order_by("-submitted_at"):
                events.append({
                    "id": f"form-{sub.id}",
                    "type": "form",
                    "title": "Form submitted",
                    "detail": sub.custom_form.title if sub.custom_form_id else "Custom form",
                    "actor": sub.submitted_by.get_full_name() or sub.submitted_by.username,
                    "at": timezone.localtime(sub.submitted_at).isoformat(),
                })

        for doc in LeadDocument.objects.filter(lead=lead).select_related("verified_by").order_by("-uploaded_at"):
            files = [label for label, field in (("GST", doc.gst_file), ("PAN", doc.pan_file), ("Cheque", doc.cheque_file)) if field]
            events.append({
                "id": f"doc-{doc.id}",
                "type": "document",
                "title": f"Documents {doc.get_verification_status_display().lower()}",
                "detail": (", ".join(files) if files else "No files") + (
                    f" · verified by {doc.verified_by.get_full_name() or doc.verified_by.username}"
                    if doc.verified_by_id else ""
                ),
                "actor": (
                    (doc.verified_by.get_full_name() or doc.verified_by.username)
                    if doc.verified_by_id else "Team"
                ),
                "at": timezone.localtime(doc.uploaded_at).isoformat(),
                "meta": {"verification_status": doc.verification_status},
            })

        import re
        tz = timezone.get_current_timezone()
        note_pat = re.compile(r"^\[(\d{4}-\d{2}-\d{2})\]\s*(.*)$")
        call_pat = re.compile(r"^\[(\d{4}-\d{2}-\d{2})\]\s*Call \(([^)]+)\)(?::\s*(.*))?$")
        if lead.notes:
            for line in lead.notes.splitlines():
                line = line.strip()
                if not line:
                    continue
                call_m = call_pat.match(line)
                if call_m:
                    d_iso = timezone.make_aware(datetime.strptime(f"{call_m.group(1)} 12:00:00", "%Y-%m-%d %H:%M:%S"), tz).isoformat()
                    events.append({
                        "id": f"call-{call_m.group(1)}-{abs(hash(line)) % 10_000}",
                        "type": "call",
                        "title": f"Call · {call_m.group(2)}",
                        "detail": call_m.group(3) or "Phone contact logged",
                        "actor": lead.bdm.get_full_name() or lead.bdm.username,
                        "at": d_iso,
                        "meta": {"outcome": call_m.group(2)},
                    })
                    continue
                m = note_pat.match(line)
                if m and line.startswith(f"[{m.group(1)}] Call"):
                    continue
                if m:
                    d_iso = timezone.make_aware(datetime.strptime(f"{m.group(1)} 12:00:00", "%Y-%m-%d %H:%M:%S"), tz).isoformat()
                    events.append({
                        "id": f"note-{m.group(1)}-{abs(hash(line)) % 10_000}",
                        "type": "note",
                        "title": "Follow-up note",
                        "detail": m.group(2),
                        "actor": lead.bdm.get_full_name() or lead.bdm.username,
                        "at": d_iso,
                    })
                else:
                    events.append({
                        "id": f"note-raw-{abs(hash(line)) % 10_000}",
                        "type": "note",
                        "title": "Note",
                        "detail": line,
                        "actor": lead.bdm.get_full_name() or lead.bdm.username,
                        "at": timezone.localtime(lead.updated_at).isoformat(),
                    })

        events.sort(key=lambda e: e["at"], reverse=True)
        return events

    @action(detail=True, methods=["get"])
    def activity(self, request, pk=None):
        lead = self.get_object()
        return Response({"lead_id": lead.id, "events": self._build_activity_events(lead)})

    @action(detail=True, methods=["get"])
    def workspace(self, request, pk=None):
        """
        Single-window Lead payload for Mobile & Web: returns lead, custom form schema,
        latest FormSubmission, FormSubmissionHistory, activity timeline, products, and VerificationWork in 1 API call.
        """
        lead = self.get_object()
        form = getattr(lead.project, "custom_form", None)
        if form is None:
            form = CustomForm.objects.filter(project=lead.project, is_active=True).first()
        sub = (
            FormSubmission.objects.filter(lead=lead)
            .select_related("submitted_by", "first_submitted_by", "last_updated_by", "custom_form")
            .order_by("-submitted_at", "-id")
            .first()
        )
        history = list(
            FormSubmissionHistory.objects.filter(lead=lead, submission__isnull=False)
            .select_related("submitted_by", "custom_form")
            .order_by("-submitted_at", "-id")[:30]
        )
        products = list(Product.objects.filter(project=lead.project, is_active=True).order_by("name"))
        vw = (
            VerificationWork.objects.filter(lead=lead)
            .select_related(
                "lead",
                "lead__merchant",
                "lead__project",
                "lead__bdm",
                "form_submission",
                "form_submission__submitted_by",
                "form_submission__first_submitted_by",
                "form_submission__last_updated_by",
                "document",
                "assigned_to",
                "assigned_by",
            )
            .order_by("-updated_at", "-id")
            .first()
        )
        return Response({
            "lead": LeadSerializer(lead, context={"request": request, "include_history": True}).data,
            "custom_form": (
                {**CustomFormSerializer(form).data, "schema": effective_form_schema(form)}
                if form and form.is_active
                else None
            ),
            "form_submission": FormSubmissionSerializer(sub).data if sub else None,
            "submission_history": FormSubmissionHistorySerializer(history, many=True).data,
            "activity": self._build_activity_events(lead),
            "products": ProductSerializer(products, many=True).data,
            "verification_work": VerificationWorkSerializer(vw).data if vw else None,
        })

    @action(
        detail=False, methods=["post"], url_path="submit-onboarding",
        parser_classes=[JSONParser, MultiPartParser],
    )
    def submit_onboarding(self, request):
        """Create and submit a new lead from its published Form Builder schema."""
        try:
            project_id = int(str(request.data.get("project", "")))
        except (TypeError, ValueError):
            raise ValidationError({"detail": "Select a valid project."})
        if not user_can_access_project(request.user, project_id):
            raise PermissionDenied("You do not have access to this project.")

        answers = request.data.get("answers")
        if isinstance(answers, str):
            try:
                answers = json.loads(answers)
            except ValueError:
                raise ValidationError({"detail": "Invalid form answers."})
        if not isinstance(answers, dict):
            raise ValidationError({"detail": "Form answers must be an object."})
        answers = dict(answers)

        saved_files = []
        try:
            with transaction.atomic():
                # Serialize onboarding for this project, including concurrent retries.
                project = Project.objects.select_for_update().filter(pk=project_id).first()
                if project is None:
                    raise ValidationError({"detail": "Select a valid project."})
                form = CustomForm.objects.filter(project=project, is_active=True).first()
                if not form:
                    raise ValidationError({"detail": "No active form for this project."})
                schema = effective_form_schema(form)
                fields = {field.get("field_id"): field for field in schema}

                def answer(*aliases):
                    for alias in aliases:
                        for field_id, field in fields.items():
                            label = re.sub(r"[^a-z0-9]+", " ", str(field.get("label", "")).lower()).strip()
                            value = answers.get(field_id)
                            if label == alias and isinstance(value, (str, int)) and not isinstance(value, bool):
                                if str(value).strip():
                                    return str(value).strip()
                    return ""

                from .utils import normalize_mobile

                mobile = normalize_mobile(answer(
                    "merchant mobile number", "merchant mobile", "merchant phone number",
                    "merchant phone", "mobile number", "mobile", "phone number", "phone",
                    "merchant contact number", "merchant contact no", "contact number", "contact mobile number",
                ))
                name = answer("merchant name", "owner name", "merchant store name", "store name", "shop name", "business name")
                if not name or len(mobile) != 10:
                    raise ValidationError({"detail": "Enter a merchant name and valid mobile number in the published form. Ask your admin to check the field labels if they are missing."})

                # Check all leads in the authorized project without exposing other users' leads.
                numbers = Lead.objects.filter(project=project).values_list("merchant__mobile", flat=True).distinct()
                if any(normalize_mobile(number) == mobile for number in numbers.iterator()):
                    return Response(
                        {"detail": "Duplicate lead: this mobile number already exists in this project.", "duplicate": True},
                        status=status.HTTP_409_CONFLICT,
                    )

                for field_id, field in fields.items():
                    if field.get("type") != "file":
                        continue
                    staged = answers.pop(field_id, None)
                    if not staged or field_id in request.FILES:
                        continue
                    prefix = f"form_uploads/pending/{project_id}/{request.user.id}/{field_id}/"
                    invalid = ValidationError({"detail": f"Upload {field.get('label') or field_id} again."})
                    if not isinstance(staged, str):
                        raise invalid
                    try:
                        path = unquote(urlsplit(staged).path)
                    except ValueError:
                        raise invalid
                    filename = path.removeprefix(unquote(urlsplit(default_storage.url(prefix)).path))
                    if not filename or filename in (".", "..") or any(c in filename for c in ("/", "\\", "\x00")):
                        raise invalid
                    key = prefix + filename
                    if validate_single_file_field(field, filename) or not default_storage.exists(key):
                        raise invalid
                    answers[field_id] = request.build_absolute_uri(default_storage.url(key))

                for field_id, upload in request.FILES.items():
                    field = fields.get(field_id)
                    errors = validate_single_file_field(field, upload.name)
                    if errors:
                        raise ValidationError({"detail": errors})
                    max_mb = float(field.get("max_file_mb") or 10)
                    if upload.size > max_mb * 1024 * 1024:
                        raise ValidationError({"detail": f"{field.get('label') or field_id}: file must be under {max_mb:g} MB."})
                    answers[field_id] = upload.name
                errors = validate_form_answers(schema, answers)
                if errors:
                    raise ValidationError({"detail": errors})

                from .form_sync import form_product

                choice = form_product(answers, schema)
                product = None
                if choice:
                    products = Product.objects.filter(project=project, is_active=True)
                    matches = products.filter(pk=int(choice)) if choice.isdecimal() and len(choice) < 19 else products.filter(name__iexact=choice)
                    ids = list(matches.values_list("pk", flat=True)[:2])
                    if len(ids) == 1:
                        product = ids[0]
                serializer = LeadCreateSerializer(
                    data={
                        "project": project_id,
                        "product": product,
                        "merchant_name": name,
                        "merchant_mobile": mobile,
                        "city": answer("merchant city", "city", "district name", "district"),
                        "notes": request.data.get("remarks") or "",
                    },
                    context={"request": request},
                )
                serializer.is_valid(raise_exception=True)
                lead = serializer.save()

                photo_location = None
                for field_id, upload in request.FILES.items():
                    processed, filename, file_location, *_ = _process_form_file_upload(
                        request, fields[field_id], upload, project=project
                    )
                    photo_location = photo_location or file_location
                    path = default_storage.save(
                        f"form_uploads/{project_id}/{lead.id}/{slugify(field_id) or 'file'}/{filename}",
                        processed,
                    )
                    saved_files.append(path)
                    answers[field_id] = request.build_absolute_uri(default_storage.url(path))

                response = self._save_form_submission(request, lead, form, answers, visit_id=None, photo_location=photo_location)
                if response.status_code >= 400:
                    raise ValidationError(response.data)
                response.data["lead_id"] = lead.id
                response.status_code = status.HTTP_201_CREATED
                return response
        except Exception:
            for path in saved_files:
                default_storage.delete(path)
            raise

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def form_submission(self, request, pk=None):
        lead = self.get_object()
        form = getattr(lead.project, "custom_form", None)
        if form is None:
            form = CustomForm.objects.filter(project=lead.project, is_active=True).first()
        if not form or not form.is_active:
            return Response(
                {"detail": "No active custom form for this project. Ask admin to publish the form."},
                status=status.HTTP_404_NOT_FOUND,
            )
        answers = request.data.get("answers", {})
        if not isinstance(answers, dict):
            raise ValidationError({"detail": "Form answers must be an object."})
        errors = validate_form_answers(effective_form_schema(form), answers)
        if errors:
            return Response({"detail": errors}, status=status.HTTP_400_BAD_REQUEST)
        return self._save_form_submission(request, lead, form, dict(answers), visit_id=request.data.get("visit_id"))

    def _save_form_submission(self, request, lead, form, answers, *, visit_id, photo_location=None):
        # Drop collection answers if collection is disabled
        if not form.enable_collection:
            for f in form.schema or []:
                if f.get("metric_role") == "collection" and f.get("field_id"):
                    answers.pop(f["field_id"], None)

        from .form_sync import sync_lead_form_data
        from .geo import extract_location_payload, resolve_location_details

        loc = resolve_location_details(extract_location_payload(request.data)) or photo_location or {}
        # Only bind the current user's selected uploads. Ignore discarded retakes.
        uploads = FormSubmissionHistory.objects.filter(
            lead=lead, custom_form=form, submitted_by=request.user,
            action=FormSubmissionHistory.Action.FILE_UPLOAD,
        ).order_by("-submitted_at", "-id")
        file_fields = {f["field_id"]: f for f in form.schema or [] if f.get("type") == "file" and f.get("field_id")}
        selected = []
        pending_keys = {
            (key, url) for key in file_fields
            for url in (answers[key] if isinstance(answers.get(key), list) else [answers.get(key)])
            if isinstance(url, str) and url
        }
        for event in uploads.iterator() if pending_keys else ():
            meta = event.meta or {}
            key = meta.get("field_id")
            url = event.answers.get(key)
            if not isinstance(url, str) or (key, url) not in pending_keys:
                continue
            if not loc and meta.get("location"):
                loc = dict(meta["location"])
                loc["source"] = loc.get("source") or "photo_gps"
            if event.submission_id is None and meta.get("path"):
                selected.append(event)
            pending_keys.remove((key, url))
            if not pending_keys:
                break

        if loc.get("city") and lead.merchant_id and not (lead.merchant.city or "").strip():
            lead.merchant.city = str(loc["city"])[:100]
            lead.merchant.save(update_fields=["city"])

        sub = sync_lead_form_data(
            lead,
            answers,
            actor=request.user,
            form=form,
            bump_submitted_at=True,
            preserve_submitter=False,
            action=FormSubmissionHistory.Action.SUBMITTED,
            meta={"source": "form_submission"},
            location=loc or None,
        )
        if not sub:
            return Response({"detail": "Could not save form submission."}, status=status.HTTP_400_BAD_REQUEST)

        for event in selected:
            meta = event.meta
            key = meta["field_id"]
            field = file_fields[key]
            self._save_uploaded_document(lead, field, key, meta["path"], meta["name"])
            event.submission = sub
            event.save(update_fields=["submission"])

        from .workflow_views import ensure_verification_work_for_submission

        work = ensure_verification_work_for_submission(lead, sub, actor=request.user)
        # Notify BDM's reporting chain + THIS organization's Admins only (strict tenant isolation)
        org_id = getattr(lead.project, "organization_id", None) or getattr(request.user, "organization_id", None)
        notify_ids = set()
        if org_id:
            notify_ids.update(
                User.objects.filter(
                    role=User.Role.ADMIN,
                    organization_id=org_id,
                    is_active_user=True,
                ).values_list("id", flat=True)[:20]
            )
        parent = getattr(lead.bdm, "reports_to", None)
        hops = 0
        while parent is not None and hops < 5:
            notify_ids.add(parent.id)
            parent = getattr(parent, "reports_to", None)
            hops += 1
        for uid in notify_ids:
            if uid == request.user.id:
                continue
            Notification.objects.create(
                user_id=uid,
                message=f"Form ready for verification: {lead.merchant.name} — assign office Ops",
                link=f"/verification?work={work.id}",
            )

        visit = None
        if visit_id:
            visit = LeadVisit.objects.filter(id=visit_id, lead=lead).first()
        if not visit:
            visit = (
                LeadVisit.objects.filter(
                    lead=lead, assigned_to=request.user, status=LeadVisit.Status.SCHEDULED
                )
                .order_by("scheduled_date")
                .first()
            )
        if visit:
            visit.status = LeadVisit.Status.COMPLETED
            visit.completed_at = timezone.now()
            visit.form_submission = sub
            if request.data.get("remarks"):
                visit.remarks = request.data["remarks"]
            visit.save()

        lead.refresh_from_db()
        payload = FormSubmissionSerializer(sub).data
        payload["verification_work_id"] = work.id
        payload["verification_status"] = work.status
        payload["lead"] = LeadSerializer(lead, context={"request": request, "include_history": True}).data
        return Response(payload)


class VisitViewSet(viewsets.ModelViewSet):
    queryset = LeadVisit.objects.select_related("lead", "assigned_to", "assigned_by", "lead__merchant")
    serializer_class = LeadVisitSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        user = self.request.user
        qs = visits_for_user(user)
        project_id = _parse_int(self.request.query_params.get("project"), "project")
        if project_id:
            qs = qs.filter(lead__project_id=project_id)
        status_filter = (self.request.query_params.get("status") or "").strip()
        if status_filter:
            qs = qs.filter(status=status_filter)
        if _truthy(self.request.query_params.get("upcoming")):
            qs = qs.filter(status=LeadVisit.Status.SCHEDULED, scheduled_date__gte=timezone.localdate())
        if _truthy(self.request.query_params.get("today")):
            qs = qs.filter(scheduled_date=timezone.localdate())
        team_id = _parse_int(self.request.query_params.get("team"), "team")
        if team_id:
            team, m_ids = _resolve_team_scope(user, team_id)
            if not team or m_ids is None:
                return qs.none()
            qs = qs.filter(lead__project_id=team.project_id).filter(
                Q(assigned_to_id__in=m_ids) | Q(lead__bdm_id__in=m_ids)
            )
        manager_id = _parse_int(self.request.query_params.get("manager"), "manager")
        if manager_id:
            mgr, m_ids = _resolve_manager_scope(user, manager_id)
            if not mgr:
                return qs.none()
            qs = qs.filter(Q(assigned_to_id__in=m_ids) | Q(lead__bdm_id__in=m_ids))
        bdm_id = _parse_int(self.request.query_params.get("bdm"), "bdm")
        if bdm_id:
            bdm_obj = _resolve_bdm_scope(user, bdm_id)
            if not bdm_obj:
                return qs.none()
            qs = qs.filter(Q(assigned_to_id=bdm_obj.id) | Q(lead__bdm_id=bdm_obj.id))
        win = _resolve_date_window(self.request)
        if win["from"]:
            qs = qs.filter(scheduled_date__gte=win["from"])
        if win["to"]:
            qs = qs.filter(scheduled_date__lte=win["to"])
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(lead__merchant__name__icontains=q)
                | Q(lead__merchant__mobile__icontains=q)
                | Q(lead__merchant__city__icontains=q)
                | Q(remarks__icontains=q)
                | Q(assigned_to__first_name__icontains=q)
                | Q(assigned_to__username__icontains=q)
            )
        return qs.order_by("scheduled_date")

    def perform_create(self, serializer):
        if not can_assign_visits(self.request.user):
            raise PermissionDenied("Only Admin/Manager/TL can assign visits.")
        lead = serializer.validated_data["lead"]
        if lead.id not in leads_for_user(self.request.user).values_list("id", flat=True) and not is_admin(self.request.user):
            raise PermissionDenied("Cannot assign visit for this lead.")
        assigned_to = serializer.validated_data.get("assigned_to") or lead.bdm
        serializer.save(assigned_by=self.request.user, assigned_to=assigned_to)

    @action(detail=True, methods=["patch"])
    def complete(self, request, pk=None):
        visit = self.get_object()
        visit.status = LeadVisit.Status.COMPLETED
        visit.completed_at = timezone.now()
        if "remarks" in request.data:
            visit.remarks = request.data["remarks"]
        visit.save()
        return Response(LeadVisitSerializer(visit).data)


class TeamViewSet(viewsets.ModelViewSet):
    queryset = Team.objects.select_related("project", "manager").prefetch_related("members")
    serializer_class = TeamSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = teams_for_user(self.request.user).select_related("project", "manager").prefetch_related("members")
        qs = filter_by_project(self.request, qs)
        manager_id = _parse_int(self.request.query_params.get("manager"), "manager")
        if manager_id:
            mgr, _ = _resolve_manager_scope(self.request.user, manager_id)
            if not mgr:
                return qs.none()
            qs = qs.filter(manager_id=mgr.id)
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(project__name__icontains=q))
        return qs

    def perform_update(self, serializer):
        if not can_manage_team(self.request.user):
            raise PermissionDenied("Only Admin, Manager or TL can update teams.")
        user = self.request.user
        if not is_admin(user):
            instance = self.get_object()
            if instance.manager_id != user.id:
                raise PermissionDenied("You can only edit teams you manage.")
            if "manager" in serializer.validated_data:
                serializer.validated_data.pop("manager")
        team = serializer.save()
        if "members" in serializer.validated_data:
            team.members.set(serializer.validated_data["members"])

    def perform_create(self, serializer):
        if not can_manage_team(self.request.user):
            raise PermissionDenied("Only Admin, Manager or TL can create teams.")
        project = serializer.validated_data.get("project")
        if project and not user_can_access_project(self.request.user, project.id):
            raise PermissionDenied("Project is outside your organization.")
        manager = self.request.user
        if is_admin(self.request.user) and serializer.validated_data.get("manager"):
            manager = serializer.validated_data["manager"]
            if is_company_admin(self.request.user) and self.request.user.organization_id:
                if manager.organization_id != self.request.user.organization_id:
                    raise PermissionDenied("Manager is outside your organization.")
        members = serializer.validated_data.pop("members", [])
        if is_company_admin(self.request.user) and self.request.user.organization_id:
            members = [m for m in members if m.organization_id == self.request.user.organization_id]
        team = serializer.save(manager=manager)
        if members:
            team.members.set(members)

    def perform_destroy(self, instance):
        if not can_manage_team(self.request.user):
            raise PermissionDenied("Only Admin, Manager or TL can delete teams.")
        if not is_admin(self.request.user) and instance.manager_id != self.request.user.id:
            raise PermissionDenied("You can only delete your own teams.")
        instance.delete()

    @action(detail=True, methods=["get"])
    def reporting(self, request, pk=None):
        team = self.get_object()
        if not user_can_access_project(request.user, team.project_id):
            raise PermissionDenied("Team project is outside your organization.")
        member_ids = list(team.members.values_list("id", flat=True))
        leads = leads_for_user(request.user).filter(project=team.project, bdm_id__in=member_ids)
        win = _resolve_date_window(request)
        if win["from"] or win["to"]:
            df = "form_submissions__submitted_at" if win["date_field"] == "submitted" else "created_at"
            leads = _apply_local_date_range(leads, df, win["from"], win["to"]).distinct()
        bdm_id = _parse_int(request.query_params.get("bdm"), "bdm")
        if bdm_id:
            leads = leads.filter(bdm_id=bdm_id)
        status_f = (request.query_params.get("status") or "").strip()
        if status_f:
            leads = leads.filter(status=status_f)
        total = leads.count()
        confirmed = leads.filter(status=Lead.Status.ORDER_CONFIRMED).count()
        leaderboard = (
            leads.values("bdm__first_name", "bdm__username")
            .annotate(total=Count("id"), confirmed=Count("id", filter=Q(status=Lead.Status.ORDER_CONFIRMED)))
            .order_by("-confirmed")
        )
        return Response({
            "team": TeamSerializer(team).data,
            "total_leads": total,
            "confirmed": confirmed,
            "conversion": round((confirmed / total * 100) if total else 0, 1),
            "leaderboard": list(leaderboard),
        })


class AdminManagersView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not is_company_admin(request.user):
            raise PermissionDenied("Only company Admin can list managers.")
        managers = User.objects.filter(role=User.Role.MANAGER).exclude(role=User.Role.SUPERADMIN)
        if request.user.organization_id:
            managers = managers.filter(organization_id=request.user.organization_id)
        managers = managers.annotate(
            lead_count=Count("leads"),
            confirmed=Count("leads", filter=Q(leads__status=Lead.Status.ORDER_CONFIRMED)),
        )
        data = []
        today = timezone.localdate()
        for m in managers:
            team_leads = _apply_lead_filters(request, leads_for_user(m), enforce_org_admin=False, allow_q=False)
            data.append({
                "id": m.id,
                "name": m.get_full_name() or m.username,
                "role": m.role,
                "lead_count": team_leads.count(),
                "confirmed": team_leads.filter(status=Lead.Status.ORDER_CONFIRMED).count(),
                "follow_ups_today": team_leads.filter(follow_up_date=today).count(),
            })
        return Response(data)


class ManagerDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role not in (User.Role.ADMIN, User.Role.MANAGER, User.Role.TL):
            raise PermissionDenied("Manager/TL only.")
        leads = dashboard_filter_leads(request, leads_for_user(request.user))
        return Response(
            DashboardView._stats(leads)
            | DashboardView._workdesk(request, filtered_leads=leads)
            | DashboardView._filter_meta(request, leads)
        )


class ManagerDrilldownView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, manager_id):
        if not is_admin(request.user):
            raise PermissionDenied("Admin only.")
        try:
            manager = User.objects.get(id=manager_id)
        except User.DoesNotExist:
            raise PermissionDenied("Manager not found.")
        if is_company_admin(request.user):
            if not request.user.organization_id or manager.organization_id != request.user.organization_id:
                raise PermissionDenied("Manager is outside your organization.")
        leads = filter_by_project(request, leads_for_user(manager))
        return Response({
            "manager": UserSerializer(manager).data,
            "stats": DashboardView._stats(leads),
        })


class BulkJobView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        job = BulkUploadJob.objects.select_related("project").filter(id=job_id).first()
        if not job:
            return Response({"detail": "Bulk upload job not found."}, status=status.HTTP_404_NOT_FOUND)
        if not is_superadmin(request.user):
            if is_company_admin(request.user):
                if getattr(job.project, "organization_id", None) != request.user.organization_id:
                    raise PermissionDenied("Not your organization's upload job.")
            elif job.uploaded_by_id != request.user.id:
                raise PermissionDenied("Not your upload job.")
        return Response(BulkUploadJobSerializer(job).data)


class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.filter(is_active_user=True).prefetch_related("assigned_projects")
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        actor = self.request.user
        # Super Admin is platform-only — never appear in Users lists
        if is_superadmin(actor):
            return User.objects.none()

        if is_company_admin(actor):
            if self.action in ("retrieve", "update", "partial_update", "destroy", "archive") or self.request.query_params.get("all") == "1":
                qs = User.objects.all().prefetch_related("assigned_projects")
            else:
                qs = User.objects.filter(is_active_user=True).prefetch_related("assigned_projects")
            qs = qs.exclude(role=User.Role.SUPERADMIN)
            if actor.organization_id:
                qs = qs.filter(organization_id=actor.organization_id)
        else:
            qs = users_for_user(actor).prefetch_related("assigned_projects")

        if self.action != "retrieve":
            qs = qs.filter(directory_removed_at__isnull=True)
        if self.action in ("archive", "update", "partial_update", "destroy"):
            qs = User.objects.filter(pk__in=qs.values("pk"), directory_removed_at__isnull=True).select_for_update()

        role = self.request.query_params.get("role")
        if role and role != User.Role.SUPERADMIN:
            qs = qs.filter(role=role)
        team_id = _parse_int(self.request.query_params.get("team"), "team")
        if team_id:
            team, member_ids = _resolve_team_scope(actor, team_id)
            if not team or member_ids is None:
                return qs.none()
            qs = qs.filter(id__in=member_ids)
        manager_id = _parse_int(self.request.query_params.get("manager"), "manager")
        if manager_id:
            mgr, m_ids = _resolve_manager_scope(actor, manager_id)
            if not mgr:
                return qs.none()
            qs = qs.filter(id__in=m_ids)
        project_id = _parse_int(self.request.query_params.get("project"), "project")
        if project_id:
            if not user_can_access_project(actor, project_id):
                return qs.none()
            qs = qs.filter(pk__in=User.objects.filter(
                Q(assigned_projects__id=project_id)
                | Q(reports_to__assigned_projects__id=project_id)
            ).values("pk"))
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(username__icontains=q)
                | Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(email__icontains=q)
                | Q(mobile_number__icontains=q)
            )
        return qs.order_by("role", "username")

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        if self.action in ("update", "partial_update"):
            return UserUpdateSerializer
        return UserSerializer

    def perform_create(self, serializer):
        actor = self.request.user
        user = serializer.save()
        from .audit import log_audit
        log_audit(
            actor,
            action="user.created",
            entity_type="User",
            entity_id=user.id,
            message=f"{actor.username} created user {user.username} ({user.role})",
            meta={"role": user.role, "reports_to": user.reports_to_id},
        )

    def create(self, request, *args, **kwargs):
        if not can_manage_team_members(request.user):
            raise PermissionDenied("You do not have permission to add team members.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(UserSerializer(serializer.instance).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def archive(self, request, pk=None):
        from .audit import log_audit
        target = self.get_object()
        if (not is_company_admin(request.user) or not can_deactivate_user(request.user, target)
                or target.organization_id != request.user.organization_id):
            raise PermissionDenied("Only a company admin can remove a deactivated account.")
        if target.is_active_user:
            raise ValidationError({"detail": "Deactivate the user first."})
        # Keep the identity and every FK, including submitter and reporting hierarchy.
        target.directory_removed_at = timezone.now()
        target.is_active = False
        target.save(update_fields=["directory_removed_at", "is_active"])
        log_audit(request.user, action="user.archived", entity_type="User", entity_id=target.pk,
                  message=f"Removed from user directory: {target.username}")
        return Response(status=status.HTTP_204_NO_CONTENT)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        if instance.role == User.Role.SUPERADMIN or not can_manage_user(request.user, instance):
            raise PermissionDenied("Cannot edit this user.")
        # Admin accounts: only Super Admin may deactivate or demote
        if instance.role == User.Role.ADMIN and not is_superadmin(request.user):
            if "is_active_user" in request.data:
                incoming_active = request.data.get("is_active_user")
                falsy = incoming_active is False or (
                    isinstance(incoming_active, str)
                    and incoming_active.strip().lower() in ("false", "0", "no")
                )
                if falsy:
                    raise PermissionDenied(
                        "Only Super Admin can deactivate a company Admin account."
                    )
            incoming_role = request.data.get("role", None)
            if incoming_role is not None and incoming_role != User.Role.ADMIN:
                raise PermissionDenied("Only Super Admin can change or demote an Admin role.")
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        from .audit import log_audit
        log_audit(
            request.user,
            action="user.updated",
            entity_type="User",
            entity_id=instance.id,
            message=f"User updated: {instance.username}",
            meta={"role": instance.role, "is_active_user": instance.is_active_user},
        )
        return Response(UserSerializer(instance).data)

    def perform_update(self, serializer):
        instance = serializer.instance
        if not can_manage_user(self.request.user, instance):
            raise PermissionDenied("You can only edit members of your own team.")
        if instance and instance.role == User.Role.ADMIN and not is_superadmin(self.request.user):
            # Force-keep Admin active + Admin role even if client tampers
            serializer.validated_data.pop("is_active_user", None)
            if serializer.validated_data.get("role") and serializer.validated_data["role"] != User.Role.ADMIN:
                raise PermissionDenied("Only Super Admin can change or demote an Admin role.")
            serializer.validated_data["role"] = User.Role.ADMIN
        serializer.save()

    def perform_destroy(self, instance):
        if not can_deactivate_user(self.request.user, instance):
            if instance.role == User.Role.ADMIN:
                raise PermissionDenied("Only Super Admin can deactivate a company Admin account.")
            raise PermissionDenied("Cannot deactivate this user.")
        instance.is_active_user = False
        instance.is_active = False
        instance.save(update_fields=["is_active_user", "is_active"])
        from .audit import log_audit
        log_audit(
            self.request.user,
            action="user.deactivated",
            entity_type="User",
            entity_id=instance.id,
            message=f"User deactivated: {instance.username}",
        )

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)


class AuditLogListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied("Only Admin can view audit logs.")
        from .models import AuditLog
        from .serializers import AuditLogSerializer

        qs = AuditLog.objects.select_related("actor").all()
        if is_company_admin(request.user):
            oid = request.user.organization_id
            if not oid:
                qs = qs.none()
            else:
                # Only logs by actors in this organization (platform SuperAdmin logs hidden)
                qs = qs.filter(actor__organization_id=oid)
        action = request.query_params.get("action")
        entity_type = request.query_params.get("entity_type")
        actor = _parse_int(request.query_params.get("actor"), "actor")
        q = (request.query_params.get("q") or "").strip()
        date_from = _parse_date(request.query_params.get("from"), "from")
        date_to = _parse_date(request.query_params.get("to"), "to")
        if action:
            qs = qs.filter(action__icontains=action)
        if entity_type:
            qs = qs.filter(entity_type=entity_type)
        if actor:
            qs = qs.filter(actor_id=actor)
        if q:
            qs = qs.filter(Q(message__icontains=q) | Q(action__icontains=q) | Q(actor__username__icontains=q))
        qs = _apply_local_date_range(qs, "created_at", date_from, date_to)
        qs = qs[:200]
        return Response(AuditLogSerializer(qs, many=True).data)


class FormSubmissionsRecentView(APIView):
    """Admin/Manager/TL: latest BDM form fills with answers (for dashboard / verify)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not is_manager_or_admin(request.user) and request.user.role != User.Role.OPS:
            raise PermissionDenied("Not allowed.")
        from .permissions import verification_works_for_user

        qs = FormSubmission.objects.select_related(
            "lead", "lead__merchant", "lead__project", "lead__bdm", "submitted_by", "custom_form"
        ).order_by("-submitted_at")

        if is_company_admin(request.user) and request.user.organization_id:
            oid = request.user.organization_id
            qs = qs.filter(lead__project__organization_id=oid)
        elif is_company_admin(request.user):
            qs = qs.none()
        elif is_superadmin(request.user):
            pass
        elif request.user.role in (User.Role.MANAGER, User.Role.TL):
            ids = get_descendant_ids(request.user)
            ids.add(request.user.id)
            qs = qs.filter(Q(submitted_by_id__in=ids) | Q(lead__bdm_id__in=ids))
            if request.user.organization_id:
                qs = qs.filter(lead__project__organization_id=request.user.organization_id)
        elif request.user.role == User.Role.OPS:
            lead_ids = verification_works_for_user(request.user).values_list("lead_id", flat=True)
            qs = qs.filter(lead_id__in=lead_ids)
        else:
            qs = qs.none()

        project = _parse_int(request.query_params.get("project"), "project")
        if project:
            qs = qs.filter(custom_form__project_id=project)
        team_id = _parse_int(request.query_params.get("team"), "team")
        if team_id:
            team, m_ids = _resolve_team_scope(request.user, team_id)
            if not team or m_ids is None:
                qs = qs.none()
            else:
                qs = qs.filter(custom_form__project_id=team.project_id).filter(
                    Q(submitted_by_id__in=m_ids) | Q(lead__bdm_id__in=m_ids)
                )
        manager_id = _parse_int(request.query_params.get("manager"), "manager")
        if manager_id:
            mgr, m_ids = _resolve_manager_scope(request.user, manager_id)
            qs = qs.filter(Q(submitted_by_id__in=m_ids) | Q(lead__bdm_id__in=m_ids)) if mgr else qs.none()
        bdm_id = _parse_int(request.query_params.get("bdm"), "bdm")
        if bdm_id:
            bdm_obj = _resolve_bdm_scope(request.user, bdm_id)
            qs = qs.filter(lead__bdm_id=bdm_obj.id) if bdm_obj else qs.none()
        submitted_by_id = _parse_int(request.query_params.get("submitted_by"), "submitted_by")
        if submitted_by_id:
            qs = qs.filter(
                Q(submitted_by_id=submitted_by_id) | Q(first_submitted_by_id=submitted_by_id)
            )
        win = _resolve_date_window(request)
        if win["from"] or win["to"]:
            qs = _apply_local_date_range(qs, "submitted_at", win["from"], win["to"])
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(lead__merchant__name__icontains=q)
                | Q(lead__merchant__mobile__icontains=q)
                | Q(submitted_by__first_name__icontains=q)
                | Q(submitted_by__username__icontains=q)
                | Q(lead__bdm__first_name__icontains=q)
            )

        limit_raw = _parse_int(request.query_params.get("limit"), "limit")
        limit = min(max(limit_raw or 30, 1), 100)
        rows = FormSubmissionSerializer(qs[:limit], many=True).data
        # Attach open verification work id when present
        from .models import VerificationWork

        lead_ids = [r["lead"] for r in rows]
        works = {
            w.lead_id: w.id
            for w in VerificationWork.objects.filter(
                lead_id__in=lead_ids, status__in=["open", "reopened", "assigned", "in_progress"]
            )
        }
        for r in rows:
            r["verification_work_id"] = works.get(r["lead"])
        return Response({"count": len(rows), "results": rows})


class HealthView(APIView):
    """Liveness/readiness for Docker and load balancers (no auth)."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        from django.db import connection

        checks = {"database": "ok", "redis": "skipped"}
        try:
            connection.ensure_connection()
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception as exc:
            checks["database"] = str(exc)

        redis_url = os.getenv("REDIS_URL")
        if redis_url:
            try:
                import redis

                redis.from_url(redis_url).ping()
                checks["redis"] = "ok"
            except Exception as exc:
                checks["redis"] = str(exc)

        healthy = checks["database"] == "ok" and checks["redis"] in ("ok", "skipped")
        return Response(
            {
                "status": "ok" if healthy else "degraded",
                "checks": checks,
                "database": "postgresql" if os.getenv("USE_POSTGRES") == "1" else "sqlite",
            },
            status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        )


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Notification.objects.all()
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user).order_by("-created_at")

    @action(detail=True, methods=["patch"])
    def read(self, request, pk=None):
        note = self.get_object()
        note.is_read = True
        note.save(update_fields=["is_read"])
        return Response(NotificationSerializer(note).data)

    @action(detail=False, methods=["post"])
    def read_all(self, request):
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return Response({"detail": "ok"})


class MobileWorkspaceView(APIView):
    """
    Clean single-window Mobile API: returns user profile, active projects,
    KPI dashboard, active custom form schema, products, filter options (teams/BDMs),
    and filtered top leads in 1 HTTP request.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        projects = list(projects_for_user(user).filter(is_active=True).order_by("name"))
        req_pid = _parse_int(request.query_params.get("project"), "project")
        active_project = None
        if req_pid:
            active_project = next((p for p in projects if p.id == req_pid), None)
        if active_project is None and projects:
            active_project = projects[0]

        leads_qs = leads_for_user(user).select_related(
            "merchant", "bdm", "project", "product"
        ).prefetch_related(
            "documents",
            "form_submissions",
            "form_submissions__submitted_by",
            "form_submissions__first_submitted_by",
            "form_submissions__last_updated_by",
        )
        if active_project:
            leads_qs = leads_qs.filter(project_id=active_project.id)
        leads_qs = _apply_lead_filters(request, leads_qs, enforce_org_admin=False, allow_q=True)

        dash_stats = DashboardView._stats(leads_qs)
        dash_stats["filter_summary"] = _build_filter_summary(request, user)
        form = None
        products = []
        if active_project:
            form = CustomForm.objects.filter(project=active_project, is_active=True).first()
            products = list(Product.objects.filter(project=active_project, is_active=True).order_by("name"))
            if form:
                dash_stats["project_form"] = {
                    **CustomFormSerializer(form).data,
                    "schema": effective_form_schema(form),
                }

        teams_payload = []
        bdms_payload = []
        if user.role in (User.Role.ADMIN, User.Role.SUPERADMIN, User.Role.MANAGER, User.Role.TL):
            t_qs = teams_for_user(user).select_related("project").prefetch_related("members")
            if active_project:
                t_qs = t_qs.filter(project_id=active_project.id)
            teams_payload = [
                {
                    "id": t.id,
                    "name": t.name,
                    "project": t.project_id,
                    "members": list(t.members.values_list("id", flat=True)),
                }
                for t in t_qs.order_by("name")
            ]
            u_qs = users_for_user(user).filter(is_active_user=True).exclude(role=User.Role.SUPERADMIN)
            bdms_payload = [
                {
                    "id": u.id,
                    "name": u.get_full_name() or u.username,
                    "username": u.username,
                    "role": u.role,
                }
                for u in u_qs.order_by("first_name", "username")
            ]

        unread_count = Notification.objects.filter(user=user, is_read=False).count()
        return Response({
            "user": build_me_payload(user),
            "projects": ProjectSerializer(projects, many=True).data,
            "active_project_id": active_project.id if active_project else None,
            "dashboard": dash_stats,
            "custom_form": (
                {**CustomFormSerializer(form).data, "schema": effective_form_schema(form)}
                if form
                else None
            ),
            "products": ProductSerializer(products, many=True).data,
            "teams": teams_payload,
            "bdms": bdms_payload,
            "leads": LeadSerializer(leads_qs.order_by("-updated_at")[:30], many=True, context={"request": request}).data,
            "unread_notifications": unread_count,
            "server_time": timezone.localtime(timezone.now()).isoformat(),
        })
