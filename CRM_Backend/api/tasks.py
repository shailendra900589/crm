import io

from celery import shared_task
from django.contrib.auth import get_user_model

User = get_user_model()


@shared_task(bind=True)
def process_bulk_upload_task(self, job_id):
    process_bulk_upload(job_id)


def process_bulk_upload(job_id):
    from openpyxl import load_workbook

    from .models import BulkUploadJob, CustomForm, FormSubmissionHistory, Lead, Merchant
    from .permissions import normalize_mobile
    from .signals import _broadcast

    job = BulkUploadJob.objects.select_related("project", "uploaded_by").get(id=job_id)
    org_id = getattr(job.project, "organization_id", None)
    job.status = BulkUploadJob.Status.PROCESSING
    job.save(update_fields=["status"])
    _broadcast(
        {"type": "dashboard_update", "model": "BulkUploadJob", "id": job.id, "job_id": job.id, "project_id": job.project_id},
        organization_id=org_id,
    )

    errors = []
    success = 0
    custom_form = CustomForm.objects.filter(project=job.project, is_active=True).first()
    schema = custom_form.schema if custom_form else []
    valid_statuses = {c[0] for c in Lead.Status.choices}

    try:
        with job.file.open("rb") as fh:
            wb = load_workbook(fh, read_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))

        if not rows:
            raise ValueError("Empty spreadsheet")

        headers = [str(h).strip().lower() if h else "" for h in rows[0]]
        job.total_rows = max(0, len(rows) - 1)
        job.save(update_fields=["total_rows"])

        for i, row in enumerate(rows[1:], start=2):
            data = dict(zip(headers, row))
            try:
                name = str(data.get("merchant_name") or data.get("name") or "").strip()
                raw_mobile = str(data.get("mobile") or data.get("merchant_mobile") or "").strip()
                mobile = normalize_mobile(raw_mobile) or raw_mobile
                if not name or not mobile:
                    raise ValueError("merchant_name and mobile required")

                raw_status = str(data.get("status") or Lead.Status.INTERESTED).strip()
                lead_status = raw_status if raw_status in valid_statuses else Lead.Status.INTERESTED

                custom_data = {}
                for field in schema:
                    fid = (field.get("field_id") or field.get("label", "")).lower()
                    label = str(field.get("label", "")).lower()
                    val = data.get(fid) or data.get(label)
                    if field.get("required") and (val is None or str(val).strip() == ""):
                        raise ValueError(f"Missing required field: {field.get('label')}")
                    if val is not None and str(val).strip():
                        custom_data[field.get("field_id") or fid] = val

                existing_merchant = Merchant.objects.filter(project=job.project, mobile=mobile).first()
                if existing_merchant and Lead.objects.filter(project=job.project, merchant=existing_merchant).exists():
                    errors.append({"row": i, "error": f"Duplicate skipped — lead already exists for {mobile}"})
                    continue

                merchant, _ = Merchant.objects.get_or_create(
                    project=job.project,
                    mobile=mobile,
                    defaults={
                        "name": name,
                        "email": str(data.get("email") or ""),
                        "brand_name": str(data.get("brand_name") or ""),
                        "city": str(data.get("city") or ""),
                    },
                )
                lead = Lead.objects.create(
                    project=job.project,
                    merchant=merchant,
                    bdm=job.uploaded_by,
                    status=lead_status,
                    notes=str(data.get("notes") or ""),
                    custom_data=custom_data,
                )
                if custom_data:
                    try:
                        from .form_sync import sync_lead_form_data

                        sync_lead_form_data(
                            lead,
                            custom_data,
                            actor=job.uploaded_by,
                            bump_submitted_at=True,
                            action=FormSubmissionHistory.Action.BULK_UPLOAD,
                            meta={"bulk_job_id": job.id},
                        )
                    except Exception:
                        pass

                success += 1
                job.success_rows = success
                if i % 10 == 0:
                    job.save(update_fields=["success_rows"])
                    _broadcast(
                        {
                            "type": "dashboard_update",
                            "model": "BulkUploadJob",
                            "id": job.id,
                            "job_id": job.id,
                            "project_id": job.project_id,
                            "progress": success,
                            "total": job.total_rows,
                        },
                        organization_id=org_id,
                    )
            except Exception as e:
                errors.append({"row": i, "error": str(e)})

        job.status = BulkUploadJob.Status.DONE
        job.success_rows = success
        job.error_log = errors
        job.save()
    except Exception as e:
        job.status = BulkUploadJob.Status.FAILED
        job.error_log = [{"error": str(e)}]
        job.save()

    _broadcast(
        {"type": "dashboard_update", "model": "BulkUploadJob", "id": job.id, "job_id": job.id, "project_id": job.project_id},
        organization_id=org_id,
    )
    return job.id


def generate_bulk_template(project):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    from .models import CustomForm

    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"

    base_headers = ["merchant_name", "mobile", "email", "brand_name", "city", "status", "notes"]
    headers = list(base_headers)
    form = CustomForm.objects.filter(project=project, is_active=True).first()
    if form and form.schema:
        for field in form.schema:
            if field.get("type") == "step_break":
                continue
            headers.append(field.get("field_id") or field.get("label", "field"))
    ws.append(headers)

    example = ["Demo Store", "9999999999", "demo@store.com", "Demo Brand", "Mumbai", "interested", "Sample row"]
    col_offset = len(base_headers)
    if form and form.schema:
        valid_fields = [f for f in form.schema if f.get("type") != "step_break"]
        for idx, field in enumerate(valid_fields):
            if field.get("type") == "dropdown" and field.get("options"):
                example.append(field["options"][0])
                col_letter = get_column_letter(col_offset + idx + 1)
                opts = ",".join(str(o) for o in field["options"])
                dv = DataValidation(type="list", formula1=f'"{opts}"', allow_blank=not field.get("required"))
                dv.add(f"{col_letter}2:{col_letter}500")
                ws.add_data_validation(dv)
            else:
                example.append("")
    ws.append(example)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


from .digest import send_daily_digest


@shared_task(name="api.tasks.send_daily_digest_task")
def send_daily_digest_task(user_id=None, organization_id=None):
    return send_daily_digest(user_id=user_id, organization_id=organization_id)
