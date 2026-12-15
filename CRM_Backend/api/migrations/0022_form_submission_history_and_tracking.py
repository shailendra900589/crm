from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


def backfill_submission_tracking(apps, schema_editor):
    FormSubmission = apps.get_model("api", "FormSubmission")
    FormSubmissionHistory = apps.get_model("api", "FormSubmissionHistory")
    for sub in FormSubmission.objects.all().iterator():
        changed = []
        if not sub.first_submitted_by_id and sub.submitted_by_id:
            sub.first_submitted_by_id = sub.submitted_by_id
            changed.append("first_submitted_by")
        if not sub.first_submitted_at and sub.submitted_at:
            sub.first_submitted_at = sub.submitted_at
            changed.append("first_submitted_at")
        if not sub.last_updated_by_id and sub.submitted_by_id:
            sub.last_updated_by_id = sub.submitted_by_id
            changed.append("last_updated_by")
        if changed:
            sub.save(update_fields=changed)
        if not FormSubmissionHistory.objects.filter(submission_id=sub.id).exists():
            FormSubmissionHistory.objects.create(
                submission_id=sub.id,
                lead_id=sub.lead_id,
                custom_form_id=sub.custom_form_id,
                submitted_by_id=sub.submitted_by_id,
                action="submitted",
                answers=sub.answers or {},
                submitted_at=sub.submitted_at or django.utils.timezone.now(),
                meta={"backfilled": True},
            )


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0021_project_fresh_direct_enabled"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="formsubmission",
            name="first_submitted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="formsubmission",
            name="first_submitted_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="first_form_submissions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="formsubmission",
            name="last_updated_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="updated_form_submissions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name="FormSubmissionHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "action",
                    models.CharField(
                        choices=[
                            ("submitted", "Submitted"),
                            ("updated", "Updated"),
                            ("verification_edit", "Verification edit"),
                            ("file_upload", "File upload"),
                            ("document_upload", "Document upload"),
                            ("bulk_upload", "Bulk upload"),
                        ],
                        db_index=True,
                        default="submitted",
                        max_length=32,
                    ),
                ),
                ("answers", models.JSONField(default=dict)),
                ("meta", models.JSONField(blank=True, default=dict)),
                ("submitted_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                (
                    "custom_form",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="submission_history",
                        to="api.customform",
                    ),
                ),
                (
                    "lead",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="submission_history",
                        to="api.lead",
                    ),
                ),
                (
                    "submission",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="history",
                        to="api.formsubmission",
                    ),
                ),
                (
                    "submitted_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="form_submission_events",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-submitted_at", "-id"],
            },
        ),
        migrations.RunPython(backfill_submission_tracking, migrations.RunPython.noop),
    ]
