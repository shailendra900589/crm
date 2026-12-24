from urllib.parse import unquote, urlsplit

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db.models import Exists, OuterRef

from api.camera_stamp import camera_stamp_location
from api.geo import resolve_location_details
from api.models import FormSubmission, FormSubmissionHistory


def selected_paths(sub):
    # Only read storage objects under the same project, lead and field.
    for field in sub.custom_form.schema or []:
        key = field.get("field_id")
        if field.get("type") != "file" or not key:
            continue
        prefix = f"form_uploads/{sub.lead.project_id}/{sub.lead_id}/{key}/"
        value = (sub.answers or {}).get(key)
        for url in value if isinstance(value, list) else [value]:
            if not isinstance(url, str):
                continue
            path = unquote(urlsplit(url).path)
            if "/" + prefix not in "/" + path:
                continue
            filename = path.split("/")[-1]
            if path.endswith(prefix + filename) and filename.lower().endswith((".jpg", ".jpeg", ".webp")) and "\\" not in filename:
                yield prefix + filename


class Command(BaseCommand):
    help = "Check missing submission GPS against saved Trackbook photos. Dry run unless --apply."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--project", type=int)

    def handle(self, *args, **options):
        history = FormSubmissionHistory.objects.filter(
            submission_id=OuterRef("pk"), action=FormSubmissionHistory.Action.SUBMITTED,
            meta__location__latitude__isnull=False,
        )
        rows = FormSubmission.objects.filter(
            ~Exists(history), latitude=None, longitude=None, custom_form__isnull=False, lead__isnull=False,
        ).select_related("lead", "custom_form")
        if options["project"]:
            rows = rows.filter(lead__project_id=options["project"])
        checked = found = updated = missing = 0
        for sub in rows.iterator(chunk_size=100):
            checked += 1
            for path in selected_paths(sub):
                try:
                    with default_storage.open(path, "rb") as photo:
                        loc = camera_stamp_location(photo)
                except OSError:
                    missing += 1
                    continue
                if not loc:
                    continue
                found += 1
                if options["apply"]:
                    loc = resolve_location_details(loc)
                    updated += rows.filter(pk=sub.pk, answers=sub.answers).update(
                        latitude=loc["latitude"], longitude=loc["longitude"], location_source=loc["source"],
                        location_city=loc.get("city", "")[:120], location_state=loc.get("state", "")[:120],
                        location_address=loc.get("address", "")[:300],
                    )
                break
        self.stdout.write(f"Checked {checked}, readable stamps {found}, updated {updated}, inaccessible files {missing}")
