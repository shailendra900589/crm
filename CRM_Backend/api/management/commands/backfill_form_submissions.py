from django.core.management.base import BaseCommand

from api.form_sync import project_form_for_lead, sync_lead_form_data
from api.models import FormSubmission, Lead
from api.workflow_views import ensure_verification_work_for_submission


class Command(BaseCommand):
    help = "Backfill missing FormSubmission + verification from Lead.custom_data without altering existing submissions."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=2000)

    def handle(self, *args, **options):
        limit = options["limit"]
        qs = Lead.objects.exclude(custom_data={}).exclude(custom_data__isnull=True).select_related(
            "project", "project__custom_form", "bdm"
        )[:limit]
        n = 0
        for lead in qs:
            data = lead.custom_data or {}
            if not data:
                continue
            try:
                form = project_form_for_lead(lead)
                if not form:
                    continue
                existing = FormSubmission.objects.filter(lead=lead, custom_form=form).first()
                if existing:
                    ensure_verification_work_for_submission(lead, existing, actor=existing.submitted_by or lead.bdm)
                    continue
                sync_lead_form_data(
                    lead,
                    data,
                    actor=lead.bdm,
                    bump_submitted_at=False,
                    mark_docs_pending=False,
                    preserve_submitter=True,
                )
                n += 1
            except Exception as exc:
                self.stderr.write(f"Lead {lead.id}: {exc}")
        self.stdout.write(self.style.SUCCESS(f"Synced {n} legacy leads -> FormSubmission + verification"))
