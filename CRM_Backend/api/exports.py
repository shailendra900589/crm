import csv
import io
import os

from django.http import FileResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .form_sync import lead_product_name, resolved_answers

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_excel_cell(value):
    """Prevent spreadsheet formula injection and normalize cell values cleanly."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    s = str(value)
    if s.startswith(_FORMULA_PREFIXES):
        return "'" + s
    return s


def _fmt_dt(dt):
    """Format an aware datetime in configured local timezone (IST)."""
    if not dt:
        return ""
    try:
        return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return dt.strftime("%Y-%m-%d %H:%M")


def _user_label(user):
    if not user:
        return ""
    return (user.get_full_name() or "").strip() or user.username


def _latest_submission(lead):
    """Read latest FormSubmission using prefetched relation first (avoids N+1 queries)."""
    try:
        cache = getattr(lead, "_prefetched_objects_cache", None)
        if cache and "form_submissions" in cache:
            subs = list(cache["form_submissions"])
            if not subs:
                return None
            return max(subs, key=lambda s: (s.submitted_at.timestamp() if s.submitted_at else 0, s.id))
        return lead.form_submissions.select_related(
            "submitted_by", "first_submitted_by", "last_updated_by"
        ).order_by("-submitted_at", "-id").first()
    except Exception:
        return None


def _style_header(ws, cols):
    fill = PatternFill("solid", fgColor="1E3A8A")
    font = Font(color="FFFFFF", bold=True)
    for i, title in enumerate(cols, 1):
        cell = ws.cell(1, i, _safe_excel_cell(title))
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "A2"


def _autosize(ws):
    for col in ws.columns:
        width = max(len(str(c.value or "")) for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 12), 42)


def _answer_display(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    if isinstance(value, dict):
        return value.get("url") or value.get("name") or str(value)
    return str(value)


def _form_columns_for_leads(leads):
    """Ordered unique form field columns from project forms + answers."""
    from .models import CustomForm, FormSubmissionHistory
    from django.db.models import OuterRef, Subquery
    from django.db.models import prefetch_related_objects

    prefetch_related_objects(leads, "form_submissions__custom_form", "project__products", "project__custom_form")
    submissions = {lead.pk: _latest_submission(lead) for lead in leads}
    sparse = [sub.pk for sub in submissions.values() if sub and not any(
        field.get("type") not in ("file", "step_break") and (sub.answers or {}).get(field.get("field_id")) not in (None, "", [], {})
        for field in sub.custom_form.schema or [] if isinstance(field, dict)
    )]
    if sparse:
        latest = FormSubmissionHistory.objects.filter(submission_id=OuterRef("submission_id")).exclude(
            action__in=["file_upload", "document_upload"]
        ).order_by("-submitted_at", "-id")
        snapshots = dict(FormSubmissionHistory.objects.filter(
            submission_id__in=sparse, pk=Subquery(latest.values("pk")[:1])
        ).values_list("submission_id", "answers"))
        for sub in submissions.values():
            if sub:
                sub._saved_snapshot = snapshots.get(sub.pk)

    project_ids = {
        pid for pid in (getattr(l, "project_id", None) for l in leads) if isinstance(pid, int)
    }
    forms = {
        f.project_id: f
        for f in CustomForm.objects.filter(project_id__in=project_ids or [-1]).only("project_id", "schema", "title")
    }

    columns = []  # list of (field_id, label)
    seen = set()
    for pid in sorted(project_ids):
        form = forms.get(pid)
        if not form:
            continue
        for field in form.schema or []:
            if not isinstance(field, dict) or field.get("type") == "step_break":
                continue
            fid = field.get("field_id")
            if not fid or fid in seen:
                continue
            seen.add(fid)
            columns.append((fid, field.get("label") or fid))

    # Include any answer keys not in schema (legacy fills)
    for lead in leads:
        data = resolved_answers(lead, submissions[lead.pk], forms.get(lead.project_id))
        if not isinstance(data, dict):
            continue
        for fid in data.keys():
            if fid in seen:
                continue
            seen.add(fid)
            columns.append((fid, fid))
    return columns


def _filter_label_pairs(summary):
    if not isinstance(summary, dict):
        return []
    pairs = []
    if summary.get("project_name"):
        pairs.append(("Project", summary["project_name"]))
    if summary.get("team_name"):
        pairs.append(("Team", summary["team_name"]))
    if summary.get("bdm_name"):
        pairs.append(("BDM", summary["bdm_name"]))
    if summary.get("manager_name"):
        pairs.append(("Manager", summary["manager_name"]))
    if summary.get("status"):
        pairs.append(("Status", summary["status"]))
    if summary.get("submitted_by_name"):
        pairs.append(("Submitted By", summary["submitted_by_name"]))
    if summary.get("from") or summary.get("to") or summary.get("range"):
        df = summary.get("date_field") or "created"
        rng = summary.get("range")
        if summary.get("from") or summary.get("to"):
            pairs.append((f"Date ({df})", f"{summary.get('from') or '...'} to {summary.get('to') or '...'}"))
        elif rng:
            pairs.append((f"Date ({df})", str(rng)))
    if summary.get("q"):
        pairs.append(("Search", summary["q"]))
    return pairs


def _submission_coords_text(sub):
    if not sub or sub.latitude is None or sub.longitude is None:
        return ""
    return f"{float(sub.latitude):.6f}, {float(sub.longitude):.6f}"


def _submission_place_text(sub):
    if not sub:
        return ""
    if getattr(sub, "location_address", ""):
        return sub.location_address
    parts = [p for p in [getattr(sub, "location_city", ""), getattr(sub, "location_state", "")] if p]
    return ", ".join(parts)


def _lead_rows(leads, form_cols, submissions_cache):
    headers = [
        "ID",
        "Project",
        "Product",
        "Merchant",
        "Mobile",
        "Email",
        "Brand",
        "City",
        "BDM",
        "Submitted By",
        "Submitted At (IST)",
        "First Submitted By",
        "First Submitted At (IST)",
        "Submission GPS",
        "Submission Location",
        "Status",
        "Follow-up Date",
        "Notes",
        "Created At (IST)",
        "Updated At (IST)",
    ] + [label for _, label in form_cols]
    yield [_safe_excel_cell(value) for value in headers]
    for lead in leads:
        sub = _latest_submission(lead)
        submissions_cache[lead.id] = sub
        first_by = (
            _user_label(getattr(sub, "first_submitted_by", None) or getattr(sub, "submitted_by", None))
            if sub
            else ""
        )
        first_at = _fmt_dt(getattr(sub, "first_submitted_at", None) or getattr(sub, "submitted_at", None)) if sub else ""
        data = resolved_answers(lead, sub) if sub else lead.custom_data or {}
        yield [
            lead.id,
            _safe_excel_cell(lead.project.name if lead.project_id else ""),
            _safe_excel_cell(lead_product_name(lead, sub) or ""),
            _safe_excel_cell(lead.merchant.name),
            _safe_excel_cell(lead.merchant.mobile),
            _safe_excel_cell(lead.merchant.email or ""),
            _safe_excel_cell(lead.merchant.brand_name or ""),
            _safe_excel_cell(lead.merchant.city or ""),
            _safe_excel_cell(_user_label(lead.bdm)),
            _safe_excel_cell(_user_label(sub.submitted_by) if sub else ""),
            _fmt_dt(sub.submitted_at) if sub else "",
            _safe_excel_cell(first_by),
            first_at,
            _safe_excel_cell(_submission_coords_text(sub)),
            _safe_excel_cell(_submission_place_text(sub)),
            _safe_excel_cell(lead.get_status_display()),
            str(lead.follow_up_date) if lead.follow_up_date else "",
            _safe_excel_cell(lead.notes or ""),
            _fmt_dt(lead.created_at),
            _fmt_dt(lead.updated_at),
            *[_safe_excel_cell(_answer_display(data.get(fid))) for fid, _ in form_cols],
        ]


def export_leads_csv(leads, filename):
    output = io.StringIO(newline="")
    csv.writer(output).writerows(_lead_rows(leads, _form_columns_for_leads(leads), {}))
    return FileResponse(io.BytesIO(output.getvalue().encode("utf-8-sig")), as_attachment=True,
                        filename=filename, content_type="text/csv; charset=utf-8")


def export_leads_xlsx(leads, filename="leads_export.xlsx", filter_summary=None):
    wb = Workbook()
    ws = wb.active or wb.create_sheet("Leads")
    ws.title = "Leads"
    form_cols = _form_columns_for_leads(leads)
    submissions_cache = {}
    rows = _lead_rows(leads, form_cols, submissions_cache)
    _style_header(ws, next(rows))
    for values in rows:
        ws.append(values)

    _autosize(ws)

    # Dedicated sheet mirroring form field order with exact submitter & IST timestamp
    ws2 = wb.create_sheet("Form Answers")
    form_headers = [
        "Lead ID",
        "Project",
        "Merchant",
        "Mobile",
        "BDM",
        "Submitted By",
        "Submitted At (IST)",
        "First Submitted By",
        "First Submitted At (IST)",
        "Last Updated By",
        "Submission GPS",
        "Submission Location",
        "Status",
    ] + [label for _, label in form_cols]
    _style_header(ws2, form_headers)
    r = 2
    for lead in leads:
        sub = submissions_cache.get(lead.id)
        answers = resolved_answers(lead, sub)
        if not answers and sub is None:
            continue
        submitter_name = _user_label(getattr(sub, "submitted_by", None)) if sub else _user_label(lead.bdm)
        first_by_name = (
            _user_label(getattr(sub, "first_submitted_by", None) or getattr(sub, "submitted_by", None))
            if sub
            else _user_label(lead.bdm)
        )
        last_by_name = (
            _user_label(getattr(sub, "last_updated_by", None) or getattr(sub, "submitted_by", None))
            if sub
            else submitter_name
        )
        ws2.cell(r, 1, lead.id)
        ws2.cell(r, 2, _safe_excel_cell(lead.project.name if lead.project_id else ""))
        ws2.cell(r, 3, _safe_excel_cell(lead.merchant.name))
        ws2.cell(r, 4, _safe_excel_cell(lead.merchant.mobile))
        ws2.cell(r, 5, _safe_excel_cell(_user_label(lead.bdm)))
        ws2.cell(r, 6, _safe_excel_cell(submitter_name))
        ws2.cell(r, 7, _fmt_dt(sub.submitted_at) if sub and sub.submitted_at else _fmt_dt(lead.updated_at))
        ws2.cell(r, 8, _safe_excel_cell(first_by_name))
        ws2.cell(
            r,
            9,
            _fmt_dt(sub.first_submitted_at or sub.submitted_at) if sub else _fmt_dt(lead.updated_at),
        )
        ws2.cell(r, 10, _safe_excel_cell(last_by_name))
        ws2.cell(r, 11, _safe_excel_cell(_submission_coords_text(sub)))
        ws2.cell(r, 12, _safe_excel_cell(_submission_place_text(sub)))
        ws2.cell(r, 13, _safe_excel_cell(lead.get_status_display()))
        for i, (fid, _) in enumerate(form_cols):
            ws2.cell(r, 14 + i, _safe_excel_cell(_answer_display((answers or {}).get(fid))))
        r += 1
    _autosize(ws2)

    # Append Submission History sheet if any FormSubmissionHistory exists
    lead_ids = [lead.id for lead in leads if lead.id]
    if lead_ids:
        from .models import FormSubmissionHistory

        history_rows = list(
            FormSubmissionHistory.objects.filter(lead_id__in=lead_ids, submission__isnull=False)
            .select_related("lead", "lead__merchant", "lead__project", "custom_form", "submitted_by")
            .order_by("-submitted_at", "-id")[:2000]
        )
        if history_rows:
            ws3 = wb.create_sheet("Submission History")
            _style_header(
                ws3,
                ["Lead ID", "Project", "Merchant", "Form", "Action", "By", "Submitted At (IST)", "Fields Filled"],
            )
            for idx, h in enumerate(history_rows, 2):
                ans_count = sum(1 for v in (h.answers or {}).values() if v not in (None, "", [], {}))
                ws3.cell(idx, 1, h.lead_id)
                ws3.cell(idx, 2, _safe_excel_cell(h.lead.project.name if h.lead.project_id else ""))
                ws3.cell(idx, 3, _safe_excel_cell(h.lead.merchant.name))
                ws3.cell(idx, 4, _safe_excel_cell(h.custom_form.title if h.custom_form_id else ""))
                ws3.cell(idx, 5, _safe_excel_cell(h.get_action_display()))
                ws3.cell(idx, 6, _safe_excel_cell(_user_label(h.submitted_by)))
                ws3.cell(idx, 7, _fmt_dt(h.submitted_at))
                ws3.cell(idx, 8, ans_count)
            _autosize(ws3)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return FileResponse(
        buf,
        as_attachment=True,
        filename=filename,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def export_admin_report_xlsx(payload, filename=None, leads=None):
    wb = Workbook()
    leads = leads or []

    # Summary
    ws = wb.active or wb.create_sheet("Summary")
    ws.title = "Summary"
    _style_header(ws, ["Metric", "Value"])
    money = payload.get("money_metrics") or {}
    summary = payload.get("filter_summary") or {}
    summary_rows = [(f"Filter: {k}", v) for k, v in _filter_label_pairs(summary)]
    summary_rows.extend(
        [
            ("Total Projects", payload.get("total_projects", 0)),
            ("Active Projects", payload.get("active_projects", 0)),
            ("Companies", payload.get("total_companies", 0)),
            ("Products", payload.get("total_products", 0)),
            ("Total Leads", payload.get("total_leads", 0)),
            ("Orders Confirmed", payload.get("orders_confirmed", 0)),
            ("Conversion Rate %", payload.get("conversion_rate", 0)),
            ("Follow-ups Today", payload.get("follow_ups_due_today", 0)),
            ("Overdue Follow-ups", payload.get("overdue_follow_ups", 0)),
            ("Forms Filled Today", payload.get("forms_filled_today", 0)),
            ("Visits Today", payload.get("visits_scheduled_today", 0)),
            ("Amount Collected", money.get("total_collection", 0)),
            ("Collection Pending", money.get("total_pending", 0)),
        ]
    )
    for i, (k, v) in enumerate(summary_rows, 2):
        ws.cell(i, 1, _safe_excel_cell(k))
        ws.cell(i, 2, _safe_excel_cell(v))
    _autosize(ws)

    # Projects
    ws = wb.create_sheet("Projects")
    _style_header(ws, ["Project", "Leads", "Confirmed", "Conversion %", "Status"])
    for i, p in enumerate(payload.get("project_stats") or [], 2):
        ws.cell(i, 1, _safe_excel_cell(p.get("name")))
        ws.cell(i, 2, p.get("lead_count", 0))
        ws.cell(i, 3, p.get("confirmed_count", 0))
        ws.cell(i, 4, p.get("conversion", 0))
        ws.cell(i, 5, "Active" if p.get("is_active") else "Inactive")
    _autosize(ws)

    # Companies
    ws = wb.create_sheet("Companies")
    _style_header(ws, ["Company", "City", "Project", "Leads", "Confirmed", "Conversion %"])
    for i, c in enumerate(payload.get("company_stats") or [], 2):
        ws.cell(i, 1, _safe_excel_cell(c.get("name")))
        ws.cell(i, 2, _safe_excel_cell(c.get("city") or ""))
        ws.cell(i, 3, _safe_excel_cell(c.get("project_name") or ""))
        ws.cell(i, 4, c.get("lead_count", 0))
        ws.cell(i, 5, c.get("confirmed_count", 0))
        ws.cell(i, 6, c.get("conversion", 0))
    _autosize(ws)

    # Products
    ws = wb.create_sheet("Products")
    _style_header(ws, ["Product", "Project", "Leads", "Confirmed", "Conversion %"])
    for i, p in enumerate(payload.get("product_stats") or [], 2):
        ws.cell(i, 1, _safe_excel_cell(p.get("name")))
        ws.cell(i, 2, _safe_excel_cell(p.get("project_name") or ""))
        ws.cell(i, 3, p.get("lead_count", 0))
        ws.cell(i, 4, p.get("confirmed_count", 0))
        ws.cell(i, 5, p.get("conversion", 0))
    _autosize(ws)

    # Disposition
    ws = wb.create_sheet("Disposition")
    _style_header(ws, ["Status", "Count"])
    for i, d in enumerate(payload.get("disposition") or [], 2):
        ws.cell(i, 1, _safe_excel_cell(d.get("status")))
        ws.cell(i, 2, d.get("count", 0))
    _autosize(ws)

    # Form answers — exact submitter + BDM + IST submitted timestamps
    if leads:
        form_cols = _form_columns_for_leads(leads)
        ws = wb.create_sheet("Form Submissions")
        headers = [
            "Lead ID",
            "Project",
            "Merchant",
            "Mobile",
            "City",
            "BDM",
            "Submitted By",
            "Submitted At (IST)",
            "First Submitted By",
            "First Submitted At (IST)",
            "Submission GPS",
            "Submission Location",
            "Product",
            "Status",
        ] + [label for _, label in form_cols]
        _style_header(ws, headers)
        r = 2
        for lead in leads:
            sub = _latest_submission(lead)
            answers = resolved_answers(lead, sub)
            if not answers and sub is None:
                continue
            submitter_name = _user_label(getattr(sub, "submitted_by", None)) if sub else _user_label(lead.bdm)
            first_by_name = (
                _user_label(getattr(sub, "first_submitted_by", None) or getattr(sub, "submitted_by", None))
                if sub
                else _user_label(lead.bdm)
            )
            ws.cell(r, 1, lead.id)
            ws.cell(r, 2, _safe_excel_cell(lead.project.name if lead.project_id else ""))
            ws.cell(r, 3, _safe_excel_cell(lead.merchant.name))
            ws.cell(r, 4, _safe_excel_cell(lead.merchant.mobile))
            ws.cell(r, 5, _safe_excel_cell(lead.merchant.city or ""))
            ws.cell(r, 6, _safe_excel_cell(_user_label(lead.bdm)))
            ws.cell(r, 7, _safe_excel_cell(submitter_name))
            ws.cell(r, 8, _fmt_dt(sub.submitted_at) if sub and sub.submitted_at else _fmt_dt(lead.updated_at))
            ws.cell(r, 9, _safe_excel_cell(first_by_name))
            ws.cell(
                r,
                10,
                _fmt_dt(sub.first_submitted_at or sub.submitted_at) if sub else _fmt_dt(lead.updated_at),
            )
            ws.cell(r, 11, _safe_excel_cell(_submission_coords_text(sub)))
            ws.cell(r, 12, _safe_excel_cell(_submission_place_text(sub)))
            ws.cell(r, 13, _safe_excel_cell(lead_product_name(lead, sub) or ""))
            ws.cell(r, 14, _safe_excel_cell(lead.get_status_display()))
            for i, (fid, _) in enumerate(form_cols):
                ws.cell(r, 15 + i, _safe_excel_cell(_answer_display((answers or {}).get(fid))))
            r += 1
        _autosize(ws)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    today_str = timezone.localdate().isoformat()
    name = filename or f"crm_report_{today_str}.xlsx"
    return FileResponse(
        buf,
        as_attachment=True,
        filename=name,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def _find_unicode_font():
    candidates = [
        r"C:\Windows\Fonts\Nirmala.ttc",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _attach_pdf_fonts(pdf):
    """Register Unicode TTF font when available; gracefully fall back to Helvetica."""
    font_path = _find_unicode_font()
    if font_path:
        try:
            pdf.add_font("UniFont", "", font_path)
            pdf.add_font("UniFont", "B", font_path)
            pdf.add_font("UniFont", "I", font_path)
            return "UniFont", True
        except Exception:
            pass
    return "Helvetica", False


def _pdf_safe(val, unicode_enabled: bool, max_len: int | None = None) -> str:
    s = "" if val is None else str(val)
    s = s.replace("\r", " ").replace("\n", " ").strip()
    if max_len is not None and len(s) > max_len:
        s = s[: max(0, max_len - 1)] + "…"
    if unicode_enabled:
        return s
    s = s.replace("₹", "Rs.").replace("·", "-").replace("—", "-").replace("–", "-")
    return s.encode("latin-1", "replace").decode("latin-1")


def export_admin_report_pdf(payload, filename=None, leads=None):
    from fpdf import FPDF

    today_str = timezone.localdate().isoformat()

    class ReportPDF(FPDF):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.font_family_name, self.has_unicode = _attach_pdf_fonts(self)

        def _font(self, style="", size=9):
            self.set_font(self.font_family_name, style, size)

        def _t(self, val, max_len=None):
            return _pdf_safe(val, self.has_unicode, max_len=max_len)

        def header(self):
            self._font("B", 11)
            self.set_text_color(30, 64, 175)
            self.cell(0, 8, "Sales CRM - Performance Report", align="C", new_x="LMARGIN", new_y="NEXT")
            self._font("", 8)
            self.set_text_color(120, 120, 120)
            self.cell(0, 5, f"Generated {today_str} (IST)", align="C", new_x="LMARGIN", new_y="NEXT")
            self.ln(3)

        def footer(self):
            self.set_y(-12)
            self._font("I", 8)
            self.set_text_color(150, 150, 150)
            self.cell(0, 8, f"Page {self.page_no()}", align="C")

        def section(self, title):
            self.ln(4)
            self._font("B", 12)
            self.set_text_color(15, 23, 42)
            self.cell(0, 8, self._t(title), new_x="LMARGIN", new_y="NEXT")
            self.set_draw_color(226, 232, 240)
            self.line(10, self.get_y(), 200, self.get_y())
            self.ln(3)

        def kv(self, label, value):
            self._font("", 9)
            self.set_text_color(71, 85, 105)
            self.cell(70, 6, self._t(label))
            self.set_text_color(15, 23, 42)
            self._font("B", 9)
            self.cell(0, 6, self._t(value), new_x="LMARGIN", new_y="NEXT")

        def table(self, headers, rows, widths):
            self._font("B", 8)
            self.set_fill_color(30, 58, 138)
            self.set_text_color(255, 255, 255)
            for h, w in zip(headers, widths):
                self.cell(w, 7, self._t(h, 24), border=0, fill=True)
            self.ln()
            self._font("", 8)
            self.set_text_color(30, 41, 59)
            fill = False
            for row in rows:
                if self.get_y() > 270:
                    self.add_page()
                    self._font("B", 8)
                    self.set_fill_color(30, 58, 138)
                    self.set_text_color(255, 255, 255)
                    for h, w in zip(headers, widths):
                        self.cell(w, 7, self._t(h, 24), border=0, fill=True)
                    self.ln()
                    self._font("", 8)
                    self.set_text_color(30, 41, 59)
                self.set_fill_color(248, 250, 252)
                for val, w in zip(row, widths):
                    self.cell(w, 6, self._t(val, 40), border=0, fill=fill)
                self.ln()
                fill = not fill

    pdf = ReportPDF()
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    summary = payload.get("filter_summary") or {}
    filter_pairs = _filter_label_pairs(summary)
    if filter_pairs:
        pdf.section("Active Filters")
        for fk, fv in filter_pairs:
            pdf.kv(fk, fv)

    pdf.section("KPI Summary")
    money = payload.get("money_metrics") or {}
    for label, key in [
        ("Total Projects", "total_projects"),
        ("Companies", "total_companies"),
        ("Products", "total_products"),
        ("Total Leads", "total_leads"),
        ("Orders Confirmed", "orders_confirmed"),
        ("Conversion Rate %", "conversion_rate"),
        ("Follow-ups Today", "follow_ups_due_today"),
        ("Overdue Follow-ups", "overdue_follow_ups"),
        ("Forms Filled Today", "forms_filled_today"),
        ("Visits Today", "visits_scheduled_today"),
    ]:
        pdf.kv(label, payload.get(key, 0))
    pdf.kv("Amount Collected", money.get("total_collection", 0))
    pdf.kv("Collection Pending", money.get("total_pending", 0))

    projects = payload.get("project_stats") or []
    if projects:
        pdf.section("Projects")
        pdf.table(
            ["Project", "Leads", "Confirmed", "Conv %", "Status"],
            [
                [
                    p.get("name", ""),
                    p.get("lead_count", 0),
                    p.get("confirmed_count", 0),
                    p.get("conversion", 0),
                    "Active" if p.get("is_active") else "Inactive",
                ]
                for p in projects[:60]
            ],
            [55, 30, 35, 30, 30],
        )

    companies = payload.get("company_stats") or []
    if companies:
        pdf.section("Companies")
        pdf.table(
            ["Company", "City", "Leads", "Confirmed", "Conv %"],
            [
                [
                    c.get("name", ""),
                    c.get("city") or "-",
                    c.get("lead_count", 0),
                    c.get("confirmed_count", 0),
                    c.get("conversion", 0),
                ]
                for c in companies[:60]
            ],
            [55, 35, 30, 35, 25],
        )

    products = payload.get("product_stats") or []
    if products:
        pdf.section("Products")
        pdf.table(
            ["Product", "Project", "Leads", "Confirmed", "Conv %"],
            [
                [
                    p.get("name", ""),
                    p.get("project_name") or "-",
                    p.get("lead_count", 0),
                    p.get("confirmed_count", 0),
                    p.get("conversion", 0),
                ]
                for p in products[:60]
            ],
            [50, 45, 30, 35, 20],
        )

    disposition = payload.get("disposition") or []
    if disposition:
        pdf.section("Lead Disposition")
        pdf.table(
            ["Status", "Count"],
            [[d.get("status", ""), d.get("count", 0)] for d in disposition],
            [100, 40],
        )

    if leads:
        filled = [l for l in leads if (isinstance(l.custom_data, dict) and l.custom_data) or _latest_submission(l)][:100]
        if filled:
            form_cols = _form_columns_for_leads(filled)[:3]
            pdf.add_page()
            pdf.section("Form Submissions")
            headers = ["Merchant", "Submitted By", "Submitted At"] + [lab for _, lab in form_cols]
            widths = [40, 32, 32] + [28] * len(form_cols)
            rows = []
            for lead in filled:
                sub = _latest_submission(lead)
                answers = resolved_answers(lead, sub)
                sub_by = _user_label(sub.submitted_by) if sub else _user_label(lead.bdm)
                sub_at = _fmt_dt(sub.submitted_at) if sub else _fmt_dt(lead.updated_at)
                rows.append(
                    [lead.merchant.name, sub_by, sub_at]
                    + [_answer_display(answers.get(fid))[:28] for fid, _ in form_cols]
                )
            pdf.table(headers, rows, widths)

    out = pdf.output()
    buf = io.BytesIO(out if isinstance(out, (bytes, bytearray)) else out.encode("latin-1", "replace"))
    buf.seek(0)
    name = filename or f"crm_report_{today_str}.pdf"
    return FileResponse(buf, as_attachment=True, filename=name, content_type="application/pdf")


def export_leads_pdf(leads, filename="leads_export.pdf", filter_summary=None):
    from fpdf import FPDF

    rows = list(leads)[:1000]
    form_cols = _form_columns_for_leads(rows)[:4]
    today_str = timezone.localdate().isoformat()
    pdf = FPDF(orientation="L", format="A4")
    font_name, has_unicode = _attach_pdf_fonts(pdf)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    pdf.set_font(font_name, "B", 14)
    pdf.set_text_color(30, 64, 175)
    pdf.cell(0, 8, "Leads Export", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(font_name, "", 8)
    pdf.set_text_color(120, 120, 120)
    filter_pairs = _filter_label_pairs(filter_summary)
    filter_line = f" | Filters: {', '.join(f'{k}: {v}' for k, v in filter_pairs)}" if filter_pairs else ""
    pdf.cell(
        0,
        5,
        _pdf_safe(f"Generated {today_str} (IST) - {len(rows)} records{filter_line}", has_unicode),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)

    headers = ["ID", "Project", "Merchant", "Mobile", "BDM", "Submitted By", "Submitted At", "Status"] + [
        lab for _, lab in form_cols
    ]
    base_w = [12, 24, 34, 24, 24, 26, 28, 24]
    rem = max(40, 275 - sum(base_w))
    form_w = [max(20, min(32, rem // max(len(form_cols), 1)))] * len(form_cols)
    widths = base_w + form_w

    def draw_header():
        pdf.set_font(font_name, "B", 7)
        pdf.set_fill_color(30, 58, 138)
        pdf.set_text_color(255, 255, 255)
        for h, w in zip(headers, widths):
            pdf.cell(w, 6, _pdf_safe(h, has_unicode, 18), fill=True)
        pdf.ln()
        pdf.set_font(font_name, "", 7)
        pdf.set_text_color(30, 41, 59)

    draw_header()
    fill = False
    for lead in rows:
        if pdf.get_y() > 190:
            pdf.add_page()
            draw_header()
        pdf.set_fill_color(248, 250, 252)
        sub = _latest_submission(lead)
        data = resolved_answers(lead, sub)
        row = [
            lead.id,
            lead.project.name if lead.project_id else "",
            lead.merchant.name,
            lead.merchant.mobile,
            _user_label(lead.bdm),
            _user_label(sub.submitted_by) if sub else "",
            _fmt_dt(sub.submitted_at) if sub else "",
            lead.get_status_display(),
        ] + [_answer_display((data or {}).get(fid)) for fid, _ in form_cols]
        for val, w in zip(row, widths):
            pdf.cell(w, 5.5, _pdf_safe(val, has_unicode, 24), fill=fill)
        pdf.ln()
        fill = not fill

    out = pdf.output()
    buf = io.BytesIO(out if isinstance(out, (bytes, bytearray)) else out.encode("latin-1", "replace"))
    buf.seek(0)
    return FileResponse(buf, as_attachment=True, filename=filename, content_type="application/pdf")
