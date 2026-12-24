from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from tempfile import TemporaryDirectory
import json
from rest_framework.test import APIClient

from api.models import CustomForm, FormSubmission, Lead, Merchant, Organization, Project

User = get_user_model()


class RoleCascadeTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="admin", password="password123", role=User.Role.ADMIN)
        self.manager = User.objects.create_user(
            username="manager", password="password123", role=User.Role.MANAGER, reports_to=self.admin
        )
        self.bdm1 = User.objects.create_user(
            username="bdm1", password="password123", role=User.Role.BDM, reports_to=self.manager
        )
        self.bdm2 = User.objects.create_user(
            username="bdm2", password="password123", role=User.Role.BDM, reports_to=self.manager
        )
        self.project = Project.objects.create(name="Test", slug="test", created_by=self.admin)
        self.manager.assigned_projects.add(self.project)
        self.bdm1.assigned_projects.add(self.project)
        self.bdm2.assigned_projects.add(self.project)
        self.client = APIClient()

    def _login(self, username):
        res = self.client.post("/api/auth/login/", {"username": username, "password": "password123"}, format="json")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_bdm_cannot_see_other_bdm_leads(self):
        Lead.objects.create(
            project=self.project,
            merchant_id=self._merchant("A", "111"),
            bdm=self.bdm1,
        )
        Lead.objects.create(
            project=self.project,
            merchant_id=self._merchant("B", "222"),
            bdm=self.bdm2,
        )
        self._login("bdm1")
        res = self.client.get(f"/api/leads/?project={self.project.id}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["count"], 1)

    def test_bdm_inherits_manager_project_only(self):
        other = Project.objects.create(name="Other", slug="other", created_by=self.admin)
        # Manager only has self.project — bdm1 has no direct assignment
        self.bdm1.assigned_projects.clear()
        Lead.objects.create(project=self.project, merchant_id=self._merchant("A", "111"), bdm=self.bdm1)
        Lead.objects.create(project=other, merchant_id=self._merchant("B", "222"), bdm=self.bdm1)

        self._login("bdm1")
        projects = self.client.get("/api/projects/")
        self.assertEqual(projects.status_code, 200)
        ids = {p["id"] for p in projects.data}
        self.assertIn(self.project.id, ids)
        self.assertNotIn(other.id, ids)

        leads = self.client.get("/api/leads/")
        self.assertEqual(leads.status_code, 200)
        self.assertEqual(leads.data["count"], 1)

    def test_admin_can_access_admin_dashboard(self):
        self._login("admin")
        res = self.client.get("/api/admin/dashboard/")
        self.assertEqual(res.status_code, 200)

    def test_manager_blocked_from_admin_dashboard(self):
        self._login("manager")
        res = self.client.get("/api/admin/dashboard/")
        self.assertEqual(res.status_code, 403)

    def test_admin_can_create_user(self):
        self._login("admin")
        res = self.client.post(
            "/api/users/",
            {
                "username": "newmgr",
                "password": "password123",
                "role": User.Role.MANAGER,
                "reports_to": self.admin.id,
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201)

    def _merchant(self, name, mobile):
        from api.models import Merchant
        return Merchant.objects.create(project=self.project, name=name, mobile=mobile).id


class TeamMemberManagementTests(TestCase):
    """A field role granted "Manage team members" can run its own team, and nothing more."""

    def setUp(self):
        from api.models import Organization
        from api.org_roles import ensure_org_roles

        self.org = Organization.objects.create(
            name="Acme",
            slug="acme",
            email="ops@acme.test",
            status=Organization.Status.ACTIVE,
            docs_verification_status=Organization.DocsVerificationStatus.VERIFIED,
        )
        ensure_org_roles(self.org)
        mk = lambda name, role, boss=None: User.objects.create_user(  # noqa: E731
            username=name, password="password123", role=role, organization=self.org, reports_to=boss
        )
        self.admin = mk("admin", User.Role.ADMIN)
        self.manager = mk("manager", User.Role.MANAGER, self.admin)
        self.tl = mk("tl", User.Role.TL, self.manager)
        self.my_bdm = mk("my_bdm", User.Role.BDM, self.tl)
        self.other_tl = mk("other_tl", User.Role.TL, self.manager)
        self.other_bdm = mk("other_bdm", User.Role.BDM, self.other_tl)
        self.project = Project.objects.create(name="P", slug="p", organization=self.org, created_by=self.admin)
        self.tl.assigned_projects.add(self.project)
        self.client = APIClient()

    def _grant_team_manage(self, base_role):
        from api.models import OrganizationRolePagePermission

        OrganizationRolePagePermission.objects.filter(
            role__organization=self.org, role__is_system=True, role__base_role=base_role, page_key="team-manage"
        ).update(enabled=True)

    def _as(self, user):
        self.client.force_authenticate(user=user)

    def _create_member(self, **extra):
        payload = {"username": "newbie", "password": "password123", "role": User.Role.BDM}
        payload.update(extra)
        return self.client.post("/api/users/", payload, format="json")

    def test_permission_is_off_by_default(self):
        from api.page_access import allowed_pages_for_user

        self.assertNotIn("team-manage", allowed_pages_for_user(self.tl))
        self.assertNotIn("team-manage", allowed_pages_for_user(self.manager))
        self._as(self.tl)
        self.assertEqual(self._create_member().status_code, 403)

    def test_granted_tl_adds_member_into_own_team(self):
        from api.page_access import allowed_pages_for_user

        self._grant_team_manage(User.Role.TL)
        self.assertIn("team-manage", allowed_pages_for_user(self.tl))
        self._as(self.tl)
        res = self._create_member(assigned_projects=[self.project.id])
        self.assertEqual(res.status_code, 201, res.data)
        created = User.objects.get(username="newbie")
        self.assertEqual(created.reports_to_id, self.tl.id)
        self.assertEqual(created.organization_id, self.org.id)
        self.assertEqual(created.role, User.Role.BDM)
        self.assertEqual(list(created.assigned_projects.values_list("id", flat=True)), [self.project.id])

    def test_granted_tl_cannot_create_higher_roles_or_outside_team(self):
        self._grant_team_manage(User.Role.TL)
        self._as(self.tl)
        self.assertEqual(self._create_member(role=User.Role.MANAGER).status_code, 400)
        self.assertEqual(self._create_member(role=User.Role.ADMIN).status_code, 400)
        self.assertEqual(self._create_member(reports_to=self.other_tl.id).status_code, 400)
        self.assertEqual(self._create_member(reports_to=self.my_bdm.id).status_code, 201)

    def test_granted_tl_edits_and_deactivates_only_own_members(self):
        self._grant_team_manage(User.Role.TL)
        self._as(self.tl)
        ok = self.client.patch(f"/api/users/{self.my_bdm.id}/", {"first_name": "Mine"}, format="json")
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertIn(
            self.client.patch(f"/api/users/{self.other_bdm.id}/", {"first_name": "X"}, format="json").status_code,
            (403, 404),
        )
        self.assertIn(self.client.patch(f"/api/users/{self.tl.id}/", {"first_name": "Me"}, format="json").status_code, (403,))
        self.assertEqual(
            self.client.patch(f"/api/users/{self.my_bdm.id}/", {"role": User.Role.MANAGER}, format="json").status_code,
            400,
        )
        self.assertEqual(self.client.delete(f"/api/users/{self.my_bdm.id}/").status_code, 204)
        self.my_bdm.refresh_from_db()
        self.assertFalse(self.my_bdm.is_active_user)
        self.assertIn(self.client.delete(f"/api/users/{self.other_bdm.id}/").status_code, (403, 404))

    def test_monthly_target_carry_forward_and_scope(self):
        from api.models import SalesTarget
        self._as(self.admin)
        url = "/api/sales-targets/"
        base = {"user": self.my_bdm.pk, "target_leads": 50, "target_confirmed": 12}
        def save(year, month, **values):
            result = self.client.post(url, {**base, "year": year, "month": month, **values}, format="json")
            self.assertIn(result.status_code, [200, 201], result.data)
        def read(year, month):
            result = self.client.get(url, {"year": year, "month": month, "user": self.my_bdm.pk})
            self.assertEqual(result.status_code, 200)
            return {row["project"]: row for row in result.data}
        save(2026, 12)
        save(2027, 4, target_confirmed=40)
        self.assertEqual(read(2026, 11), {})
        jan = read(2027, 1)[None]
        self.assertTrue(jan["inherited"])
        self.assertEqual((jan["year"], jan["month"], jan["target_confirmed"], jan["actual_leads"]), (2027, 1, 12, 0))
        save(2027, 2, target_confirmed=22)
        save(2027, 2, target_confirmed=23)
        save(2027, 2, project=self.project.pk, target_confirmed=7)
        self.assertEqual(SalesTarget.objects.count(), 4)
        self.assertEqual(read(2027, 1)[None]["target_confirmed"], 12)
        self.assertEqual(read(2027, 3)[None]["target_confirmed"], 23)
        self.assertEqual(read(2027, 3)[self.project.pk]["target_confirmed"], 7)
        self.assertEqual(read(2027, 5)[None]["target_confirmed"], 40)
        self._as(self.my_bdm)
        self.assertEqual(self.client.post(url, {**base, "year": 2027, "month": 3}, format="json").status_code, 403)

    def test_granted_tl_sets_targets_only_for_own_team(self):
        self._grant_team_manage(User.Role.TL)
        self._as(self.tl)
        base = {"year": 2026, "month": 10, "target_confirmed": 5, "target_leads": 20}
        ok = self.client.post("/api/sales-targets/", {**base, "user": self.my_bdm.id}, format="json")
        self.assertEqual(ok.status_code, 201, ok.data)
        denied = self.client.post("/api/sales-targets/", {**base, "user": self.other_bdm.id}, format="json")
        self.assertEqual(denied.status_code, 403)

    def test_granted_custom_bdm_role_can_run_a_team(self):
        from api.models import OrganizationRole
        from api.org_roles import set_role_pages

        lead_role = OrganizationRole.objects.create(
            organization=self.org, name="Field Captain", slug="captain", base_role=User.Role.BDM
        )
        set_role_pages(lead_role, [{"page_key": "dashboard", "enabled": True}, {"page_key": "team-manage", "enabled": True}])
        captain = User.objects.create_user(
            username="captain", password="password123", role=User.Role.BDM,
            organization=self.org, reports_to=self.tl, organization_role=lead_role,
        )
        self._as(captain)
        res = self._create_member(username="cadet")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(User.objects.get(username="cadet").reports_to_id, captain.id)
        self.assertEqual(self._create_member(username="cadet2", role=User.Role.TL).status_code, 400)

    def test_team_manager_role_picker_is_scoped(self):
        self._as(self.tl)
        self.assertEqual(self.client.get("/api/admin/roles/").status_code, 403)
        self._grant_team_manage(User.Role.TL)
        res = self.client.get("/api/admin/roles/")
        self.assertEqual(res.status_code, 200)
        bases = {r["base_role"] for r in res.data["results"]}
        self.assertTrue(bases)
        self.assertTrue(bases <= {User.Role.BDM, User.Role.OPS})

    def test_admin_cannot_create_reporting_cycle(self):
        self._as(self.admin)
        res = self.client.patch(f"/api/users/{self.manager.id}/", {"reports_to": self.my_bdm.id}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_admin_still_manages_everyone(self):
        self._as(self.admin)
        self.assertEqual(self._create_member(role=User.Role.MANAGER).status_code, 201)
        res = self.client.patch(f"/api/users/{self.other_bdm.id}/", {"first_name": "Edited"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)


class DeepAuditRegressionTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from api.models import CustomForm, Organization

        self.org_a = Organization.objects.create(
            name="Org Alpha",
            slug="org-alpha",
            email="a@example.com",
            status="active",
            docs_verification_status="verified",
            trial_ends_at=timezone.now() + timedelta(days=15),
        )
        self.org_b = Organization.objects.create(
            name="Org Beta",
            slug="org-beta",
            email="b@example.com",
            status="active",
            docs_verification_status="verified",
            trial_ends_at=timezone.now() + timedelta(days=15),
        )
        self.admin_a = User.objects.create_user(
            username="adm_a", password="p", role=User.Role.ADMIN, organization=self.org_a, first_name="Admin", last_name="A"
        )
        self.mgr_a = User.objects.create_user(
            username="mgr_a", password="p", role=User.Role.MANAGER, organization=self.org_a, reports_to=self.admin_a, first_name="Manager", last_name="A"
        )
        self.bdm_a = User.objects.create_user(
            username="bdm_a", password="p", role=User.Role.BDM, organization=self.org_a, reports_to=self.mgr_a, first_name="BDM", last_name="A"
        )
        self.ops_a = User.objects.create_user(
            username="ops_a", password="p", role=User.Role.OPS, organization=self.org_a, reports_to=self.admin_a, first_name="Ops", last_name="A"
        )
        self.admin_b = User.objects.create_user(
            username="adm_b", password="p", role=User.Role.ADMIN, organization=self.org_b, first_name="Admin", last_name="B"
        )
        self.proj_a = Project.objects.create(
            name="Alpha Proj", slug="alpha-proj", organization=self.org_a, fresh_direct_enabled=True
        )
        for u in (self.mgr_a, self.bdm_a, self.ops_a):
            u.assigned_projects.add(self.proj_a)
        self.form_a = CustomForm.objects.create(
            project=self.proj_a,
            title="Onboarding Form",
            is_active=True,
            schema=[
                {"field_id": "shop_name", "label": "Shop Name", "type": "text", "required": True},
                {"field_id": "notes_u", "label": "Notes", "type": "text", "required": False},
                {"field_id": "photo", "label": "Shop Photo", "type": "file", "required": False},
            ],
        )
        self.client = APIClient()

    def test_map_history_category_and_more_than_250(self):
        from api.views import _build_submission_map_pins
        from api.models import FormSubmissionHistory
        self.form_a.schema.append({"field_id":"cat", "type":"text", "label":"Shop Category"})
        self.form_a.save()
        merchant = Merchant.objects.create(project=self.proj_a, name="Test", mobile="9876543210")
        leads = Lead.objects.bulk_create([Lead(project=self.proj_a, merchant=merchant, bdm=self.bdm_a) for _ in range(253)])
        def item(lead, **kw):
            return FormSubmission(custom_form=self.form_a, lead=lead, submitted_by=self.bdm_a,
                                  answers={"cat":"Retail"}, **kw)
        FormSubmission.objects.bulk_create([item(lead, latitude=26.84, longitude=80.94) for lead in leads[:251]])
        old = item(leads[-2])
        old.save()
        FormSubmissionHistory.objects.create(submission=old, lead=old.lead, custom_form=self.form_a,
            action="submitted", meta={"location":{"latitude":28.6, "longitude":77.2, "state":"Delhi"}})
        item(leads[-1]).save()
        pins = _build_submission_map_pins(FormSubmission.objects.filter(lead__project=self.proj_a))
        self.assertEqual(len(pins), 252)
        self.assertEqual(pins[0]["state"], "Delhi")
        self.assertEqual(pins[0]["category"], "Retail")
        self.assertEqual(pins[0]["project_id"], self.proj_a.pk)

    def test_lead_product_from_form_and_submission_order(self):
        from api.models import Product
        product = Product.objects.create(project=self.proj_a, name="Starter", slug="starter")
        self.form_a.schema.append({"field_id":"phone", "label":"Mobile", "type":"phone"})
        self.form_a.schema.append({"field_id":"field_42", "label":"Product", "type":"text"})
        self.form_a.save()
        self.client.force_authenticate(self.bdm_a)
        for i, choice in enumerate(("Starter", "Custom Plan", "")):
            r = self.client.post("/api/leads/submit-onboarding/", {
                "project": self.proj_a.pk,
                "answers": {"shop_name":"Demo", "field_42":choice, "phone": str(9856543200+i)}
            }, format="json")
            self.assertEqual(r.status_code, 201, r.data)
        first = Lead.objects.order_by("pk").first()
        self.assertEqual(first.product_id, product.pk)
        first.save()
        self.client.force_authenticate(self.admin_a)
        data = self.client.get("/api/leads/").data
        rows = data["results"] if isinstance(data, dict) else data
        self.assertEqual([row["product_name"] for row in rows], [None, "Custom Plan", "Starter"])
        self.assertEqual(rows[-1]["id"], first.pk)

    def test_old_verification_photo_uses_scoped_storage(self):
        import io
        from PIL import Image
        from django.core.files.storage import default_storage
        from django.core.files.base import ContentFile
        from api.models import VerificationWork

        self.client.force_authenticate(self.bdm_a)
        result = self.client.post("/api/leads/", {
            "project": self.proj_a.pk, "merchant_name": "Demo", "merchant_mobile": "9876543210",
            "answers": {"shop_name": "Store"},
        }, format="json")
        lead_id = result.data["id"]
        work = VerificationWork.objects.get(lead_id=lead_id)
        url = f"/api/verification-works/{work.pk}/photo/?field=photo"
        image = io.BytesIO()
        Image.new("RGB", (80, 50), "green").save(image, "JPEG")
        self.client.force_authenticate(self.admin_a)
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            for prefix in (f"{self.proj_a.pk}/{lead_id}", f"pending/{self.proj_a.pk}/{self.bdm_a.pk}"):
                key = default_storage.save(f"form_uploads/{prefix}/photo/old shop.jpg", ContentFile(image.getvalue()))
                old = "http://old.invalid/media/" + key.replace(" ", "%20") + "?signature=expired"
                FormSubmission.objects.filter(lead_id=lead_id).update(answers={"photo": old})
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "image/jpeg")
                self.assertEqual(b"".join(response.streaming_content), image.getvalue())
            self.client.force_authenticate(self.admin_b)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.client.force_authenticate(self.admin_a)
            for path in (f"{self.proj_a.pk}/99999", "pending/99999/1", f"{prefix}/%2e%2e"):
                other = f"/media/form_uploads/{path}/photo/old%20shop.jpg"
                FormSubmission.objects.filter(lead_id=lead_id).update(answers={"photo": other})
                self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.get(url + "_missing").status_code, 404)

    def test_queue_page_and_bulk(self):
        from api.models import VerificationWork
        self.client.force_authenticate(self.bdm_a)
        for i in range(16):
            r = self.client.post("/api/leads/", {"project": self.proj_a.pk, "merchant_name": "Test",
                "merchant_mobile": str(9876543200+i), "answers": {"shop_name": "Example"}}, format="json")
            self.assertEqual(r.status_code, 201, r.data)
        self.client.force_authenticate(self.admin_a)
        url = "/api/verification-works/"
        first = self.client.get(url+"?page_size=15").data
        self.assertEqual(len(first["results"]), 15)
        self.assertEqual(len(self.client.get(url+"?page_size=15&page=2").data["results"]), 1)
        all_rows = self.client.get(url+"?page_size=10000").data["results"]
        self.assertEqual(len(all_rows), 16)
        ids = [row["id"] for row in all_rows]
        self.assertEqual(ids, sorted(ids, reverse=True))
        def decide(action, keys):
            return self.client.post(url+"bulk-decision/", {"ids":keys, "decision":action}, format="json")
        self.assertEqual(decide("done", ids+[999999]).status_code, 403)
        self.assertEqual(decide("done", ids).status_code, 200)
        from api.workflow_views import backfill_verification_works
        self.assertEqual(backfill_verification_works(organization_id=self.org_a.pk), 0)
        self.assertEqual(decide("rejected", ids).status_code, 409)
        self.assertEqual(decide("reopened", ids).status_code, 200)
        self.assertEqual(decide("rejected", ids[:2]).status_code, 200)
        self.assertEqual(VerificationWork.objects.filter(status="rejected").count(), 2)
        work = VerificationWork.objects.first()
        VerificationWork.objects.bulk_create([
            VerificationWork(lead=work.lead, organization=self.org_a) for _ in range(9984)
        ], batch_size=500)
        for size in (500, 5000, 10000):
            data = self.client.get(url+f"?page_size={size}").data
            self.assertEqual(data["count"], 10000)
            self.assertEqual(len(data["results"]), size)
            self.assertNotIn("answers", data["results"][0])

    def test_ownly_partial_photo_snapshot_dashboard_and_downloads(self):
        import csv
        import io
        from openpyxl import load_workbook

        self.form_a.schema += [
            {"field_id": "n1", "type": "text", "label": "Merchant Name"},
            {"field_id": "p1", "type": "phone", "label": "Merchant Contact Number"},
            {"field_id": "reviews", "type": "number", "label": "Shop Reviews 50+"},
        ]
        self.form_a.save()
        self.client.force_authenticate(self.bdm_a)
        answers = {"shop_name": "Ownly Store", "n1": "Demo Merchant", "p1": "9876543210", "reviews": 0}
        created = self.client.post("/api/leads/submit-onboarding/", {
            "project": self.proj_a.pk, "answers": answers,
        }, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        pk = created.data["lead_id"]
        photo = {"photo": "/media/shop.jpg"}
        FormSubmission.objects.filter(lead_id=pk).update(answers=photo)
        self.client.force_authenticate(self.admin_a)
        def verify():
            result = self.client.get(f"/api/verification-works/?lead={pk}")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data[0]["answers"], {**answers, **photo})
        verify()
        Lead.objects.filter(pk=pk).update(custom_data=photo)
        verify()
        recent = self.client.get(f"/api/form-submissions/recent/?project={self.proj_a.pk}")
        self.assertEqual(recent.data["results"][0]["answers"], {**answers, **photo})
        for route, sheets in [("leads", ["Leads", "Form Answers"]), ("admin", ["Form Submissions"])]:
            for fmt in ("csv", "xlsx"):
                response = self.client.get(f"/api/{route}/export/?format={fmt}&project={self.proj_a.pk}")
                self.assertEqual(response.status_code, 200)
                raw = b"".join(response.streaming_content)
                if fmt == "csv":
                    tables = [list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))]
                else:
                    book = load_workbook(io.BytesIO(raw))
                    tables = [list(book[name].values) for name in sheets]
                for table in tables:
                    row = dict(zip(table[0], table[1]))
                    self.assertEqual(row["Merchant Contact Number"], "9876543210")
                    self.assertEqual(row["Shop Name"], "Ownly Store")
                    self.assertEqual(str(row["Shop Reviews 50+"]), "0")
                    self.assertEqual(row["Shop Photo"], photo["photo"])
        sub = FormSubmission.objects.get(lead_id=pk)
        self.assertEqual(sub.answers, photo)
        sub.history.all().delete()
        profile = self.client.get(f"/api/verification-works/?lead={pk}").data[0]
        self.assertCountEqual(profile["merchant_profile_fields"], ["n1", "p1"])
        self.assertEqual(profile["answers"]["p1"], "9876543210")
        self.assertNotIn("reviews", profile["answers"])
        Lead.objects.filter(pk=pk).update(custom_data={"merchant_contact_number": "9876543211", "Shop Name": "Old Shop"})
        legacy = self.client.get(f"/api/verification-works/?lead={pk}").data[0]
        self.assertEqual(legacy["answers"]["p1"], "9876543211")
        self.assertEqual(legacy["answers"]["shop_name"], "Old Shop")

    def test_atomic_lead_with_answers_and_history_preservation(self):
        from api.models import FormSubmission, FormSubmissionHistory, Notification, VerificationWork

        # Login returns unified user object cleanly in 1 request
        r_login = self.client.post("/api/auth/login/", {"username": "bdm_a", "password": "p"}, format="json")
        self.assertEqual(r_login.status_code, 200)
        self.assertIn("user", r_login.data)
        self.assertEqual(r_login.data["user"]["username"], "bdm_a")

        # 1. Atomic lead creation + form submission + temp upload
        self.client.force_authenticate(self.bdm_a)
        from django.core.files.uploadedfile import SimpleUploadedFile

        tmp_file = SimpleUploadedFile("shop.jpg", b"\xff\xd8\xff\xe0test", content_type="image/jpeg")
        r_tmp = self.client.post(
            "/api/leads/upload-temp-file/",
            {"project": self.proj_a.id, "field_id": "photo", "file": tmp_file},
            format="multipart",
        )
        self.assertEqual(r_tmp.status_code, 200, r_tmp.data)
        self.assertEqual(Lead.objects.count(), 0)  # No orphan lead created!

        r_create = self.client.post(
            "/api/leads/",
            {
                "project": self.proj_a.id,
                "merchant_name": "=1+1 Shop",
                "merchant_mobile": "9876543210",
                "city": "Lucknow",
                "status": "interested",
                "fresh_direct": True,
                "answers": {"shop_name": "Alpha Store ₹500 रमेश", "photo": r_tmp.data["url"]},
            },
            format="json",
        )
        self.assertEqual(r_create.status_code, 201, r_create.data)
        lead_id = r_create.data["id"]
        self.assertEqual(r_create.data["submitted_by_name"], "BDM A")
        self.assertIsNotNone(r_create.data["submitted_at"])
        self.assertEqual(r_create.data["first_submitted_by_name"], "BDM A")
        self.assertEqual(r_create.data["submission_count"], 1)

        # Ensure Org B admin got ZERO notifications (tenant isolation)
        self.assertEqual(Notification.objects.filter(user=self.admin_b).count(), 0)

        # 2. Ops verification edit preserves original BDM submitter & date while recording history
        sub = FormSubmission.objects.get(lead_id=lead_id)
        orig_dt = sub.submitted_at
        vw = VerificationWork.objects.get(lead_id=lead_id)
        self.client.force_authenticate(self.admin_a)
        self.client.post(
            f"/api/verification-works/{vw.id}/assign/",
            {"assigned_to": self.ops_a.id, "allow_edit": True},
            format="json",
        )
        self.client.force_authenticate(self.ops_a)
        r_ops_save = self.client.post(
            f"/api/verification-works/{vw.id}/save-answers/",
            {"answers": {"shop_name": "Alpha Store Verified"}},
            format="json",
        )
        self.assertEqual(r_ops_save.status_code, 200, r_ops_save.data)
        sub.refresh_from_db()
        self.assertEqual(sub.submitted_by_id, self.bdm_a.id)
        self.assertEqual(sub.first_submitted_by_id, self.bdm_a.id)
        self.assertEqual(sub.submitted_at, orig_dt)
        self.assertEqual(sub.last_updated_by_id, self.ops_a.id)
        self.assertEqual(FormSubmissionHistory.objects.filter(lead_id=lead_id).count(), 2)

        # 3. Manager PATCH /api/leads/<id>/ captures actor=mgr_a instead of None
        self.client.force_authenticate(self.mgr_a)
        r_patch = self.client.patch(
            f"/api/leads/{lead_id}/",
            {"custom_data": {"shop_name": "Alpha Store Final"}, "follow_up_date": None},
            format="json",
        )
        self.assertEqual(r_patch.status_code, 200, r_patch.data)
        sub.refresh_from_db()
        self.assertEqual(sub.submitted_by_id, self.bdm_a.id)
        self.assertEqual(sub.last_updated_by_id, self.mgr_a.id)
        self.assertEqual(FormSubmissionHistory.objects.filter(lead_id=lead_id).count(), 3)

        # 4. Single-window workspace & mobile bootstrap APIs return 200 cleanly
        self.client.force_authenticate(self.bdm_a)
        r_ws = self.client.get(f"/api/leads/{lead_id}/workspace/")
        self.assertEqual(r_ws.status_code, 200)
        self.assertEqual(len(r_ws.data["submission_history"]), 3)
        self.assertIsNotNone(r_ws.data["verification_work"]["submitted_at"])

        r_boot = self.client.get(f"/api/mobile/bootstrap/?project={self.proj_a.id}")
        self.assertEqual(r_boot.status_code, 200)
        self.assertEqual(r_boot.data["active_project_id"], self.proj_a.id)
        self.assertEqual(len(r_boot.data["leads"]), 1)

    def test_exports_work_with_format_param_ist_unicode_filters_and_formula_guard(self):
        import io
        import openpyxl
        from django.utils import timezone

        self.client.force_authenticate(self.bdm_a)
        self.client.post(
            "/api/leads/",
            {
                "project": self.proj_a.id,
                "merchant_name": "=1+1 HijackTest",
                "merchant_mobile": "9111122222",
                "fresh_direct": True,
                "answers": {"shop_name": "रमेश Store ₹500"},
            },
            format="json",
        )
        self.client.force_authenticate(self.admin_a)

        # XLSX export with ?format=xlsx must return 200 (not 404!)
        r_xlsx = self.client.get("/api/leads/export/?format=xlsx")
        self.assertEqual(r_xlsx.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(b"".join(r_xlsx.streaming_content)))
        self.assertIn("Leads", wb.sheetnames)
        self.assertIn("Form Answers", wb.sheetnames)
        ws_leads = wb["Leads"]
        headers = [c.value for c in ws_leads[1]]
        self.assertIn("Submitted By", headers)
        self.assertIn("Submitted At (IST)", headers)
        self.assertEqual(ws_leads.cell(2, 4).value, "'=1+1 HijackTest")

        # Export date filter respected cleanly
        r_empty = self.client.get("/api/leads/export/?format=xlsx&from=2099-01-01&to=2099-01-02")
        self.assertEqual(r_empty.status_code, 200)
        wb_e = openpyxl.load_workbook(io.BytesIO(b"".join(r_empty.streaming_content)))
        self.assertEqual(wb_e["Leads"].max_row, 1)

        # PDF exports with ?format=pdf & Unicode Hindi/Rupee must NOT crash
        r_pdf = self.client.get("/api/leads/export/?format=pdf")
        self.assertEqual(r_pdf.status_code, 200)
        self.assertGreater(len(b"".join(r_pdf.streaming_content)), 500)

        r_adm_xlsx = self.client.get("/api/admin/export/?format=xlsx")
        self.assertEqual(r_adm_xlsx.status_code, 200)
        r_adm_pdf = self.client.get("/api/admin/export/?format=pdf")
        self.assertEqual(r_adm_pdf.status_code, 200)

    def test_security_permissions_validation_and_suspended_login(self):
        import asyncio
        from channels.routing import URLRouter
        from channels.testing import WebsocketCommunicator
        from api.routing import websocket_urlpatterns

        # Duplicate force="false" does NOT bypass 409, and force=True does NOT hijack merchant.name
        self.client.force_authenticate(self.bdm_a)
        r1 = self.client.post(
            "/api/leads/",
            {"project": self.proj_a.id, "merchant_name": "Original Store", "merchant_mobile": "9222233333", "fresh_direct": True},
            format="json",
        )
        self.assertEqual(r1.status_code, 201)
        lead_id = r1.data["id"]
        r_dup_str = self.client.post(
            "/api/leads/",
            {"project": self.proj_a.id, "merchant_name": "Hijack Attempt", "merchant_mobile": "9222233333", "force": "false", "fresh_direct": True},
            format="json",
        )
        self.assertEqual(r_dup_str.status_code, 409)
        r_dup_force = self.client.post(
            "/api/leads/",
            {"project": self.proj_a.id, "merchant_name": "Hijack Attempt", "merchant_mobile": "9222233333", "force": True, "fresh_direct": True},
            format="json",
        )
        self.assertEqual(r_dup_force.status_code, 201)
        self.assertEqual(Lead.objects.get(id=lead_id).merchant.name, "Original Store")

        # BDM/Ops cannot DELETE leads or directly create Merchants
        self.assertEqual(self.client.delete(f"/api/leads/{lead_id}/").status_code, 403)
        self.assertEqual(
            self.client.post("/api/merchants/", {"project": self.proj_a.id, "name": "Rogue", "mobile": "9333344444"}, format="json").status_code,
            403,
        )

        # Invalid query params return 400 (never 500)
        self.client.force_authenticate(self.admin_a)
        self.assertEqual(self.client.get("/api/admin/dashboard/?from=not-a-date").status_code, 400)
        self.assertEqual(self.client.get("/api/dashboard/?project=abc").status_code, 400)
        self.assertEqual(self.client.get("/api/form-submissions/recent/?limit=abc").status_code, 400)

        # HRMS sync endpoint properly lives on OrganizationViewSet (400 missing hrms_token, not 404)
        r_sync = self.client.post(f"/api/organizations/{self.org_a.id}/sync-hrms-employees/", {}, format="json")
        self.assertEqual(r_sync.status_code, 400)

        # Suspended org blocks BDM and Admin login
        self.org_a.status = "suspended"
        self.org_a.save()
        anon = APIClient()
        self.assertEqual(anon.post("/api/auth/login/", {"username": "bdm_a", "password": "p"}, format="json").status_code, 401)
        self.assertEqual(anon.post("/api/auth/login/", {"username": "adm_a", "password": "p"}, format="json").status_code, 401)

        # Unauthenticated WebSocket rejected
        async def check_ws():
            comm = WebsocketCommunicator(URLRouter(websocket_urlpatterns), "/ws/dashboard/admin/")
            connected, _ = await comm.connect()
            await comm.disconnect()
            return connected

        self.assertFalse(asyncio.run(check_ws()))

    def test_unified_filters_across_dashboard_reports_exports_visits_verification_and_mobile(self):
        from datetime import timedelta
        from django.core.management import call_command
        from django.utils import timezone
        from api.models import LeadVisit, Merchant, SalesTarget, Team

        bdm2 = User.objects.create_user(
            username="bdm_a2", password="p", role=User.Role.BDM, organization=self.org_a, reports_to=self.mgr_a, first_name="BDM", last_name="Two"
        )
        bdm2.assigned_projects.add(self.proj_a)
        team1 = Team.objects.create(name="Alpha Squad", project=self.proj_a, manager=self.mgr_a)
        team1.members.add(self.bdm_a)

        today = timezone.localdate()
        m1 = Merchant.objects.create(project=self.proj_a, name="TeamOne Shop", mobile="9444400001", city="Delhi")
        m2 = Merchant.objects.create(project=self.proj_a, name="TeamTwo Shop", mobile="9444400002", city="Mumbai")

        self.client.force_authenticate(self.bdm_a)
        r1 = self.client.post(
            "/api/leads/",
            {
                "project": self.proj_a.id,
                "merchant_name": "TeamOne Shop",
                "merchant_mobile": "9444400001",
                "city": "Delhi",
                "status": "order_confirmed",
                "follow_up_date": str(today),
                "fresh_direct": True,
                "answers": {"shop_name": "TeamOne Answers"},
            },
            format="json",
        )
        self.assertEqual(r1.status_code, 201, r1.data)
        l1_id = r1.data["id"]

        self.client.force_authenticate(bdm2)
        r2 = self.client.post(
            "/api/leads/",
            {
                "project": self.proj_a.id,
                "merchant_name": "TeamTwo Shop",
                "merchant_mobile": "9444400002",
                "city": "Mumbai",
                "status": "interested",
                "follow_up_date": str(today + timedelta(days=3)),
                "fresh_direct": True,
                "answers": {"shop_name": "TeamTwo Answers"},
            },
            format="json",
        )
        self.assertEqual(r2.status_code, 201, r2.data)
        l2_id = r2.data["id"]

        LeadVisit.objects.create(lead_id=l1_id, assigned_to=self.bdm_a, scheduled_date=today, status="scheduled")
        LeadVisit.objects.create(lead_id=l2_id, assigned_to=bdm2, scheduled_date=today + timedelta(days=2), status="completed")
        SalesTarget.objects.create(user=self.bdm_a, project=self.proj_a, year=today.year, month=today.month, target_confirmed=5, target_leads=10)
        SalesTarget.objects.create(user=bdm2, project=self.proj_a, year=today.year, month=today.month, target_confirmed=8, target_leads=20)

        # Check Admin Dashboard filtered by Team, BDM, Status, Date Preset
        self.client.force_authenticate(self.admin_a)
        r_adm_team = self.client.get(f"/api/admin/dashboard/?team={team1.id}&range=today&date_field=submitted")
        self.assertEqual(r_adm_team.status_code, 200)
        self.assertEqual(r_adm_team.data["total_leads"], 1)
        self.assertEqual(r_adm_team.data["orders_confirmed"], 1)
        self.assertEqual(r_adm_team.data["filter_summary"]["team_name"], "Alpha Squad")
        self.assertEqual(len(r_adm_team.data["team_stats"]), 1)
        self.assertEqual(r_adm_team.data["team_stats"][0]["id"], self.bdm_a.id)

        # Invalid/unknown team ID must return 0 leads (not unfiltered leak)
        r_bad_team = self.client.get("/api/leads/?team=999999")
        self.assertEqual(r_bad_team.status_code, 200)
        self.assertEqual(r_bad_team.data["count"], 0)

        # Filter Admin Dashboard & Performance Reports by BDM2 + Status
        r_adm_bdm = self.client.get(f"/api/admin/dashboard/?bdm={bdm2.id}&status=interested")
        self.assertEqual(r_adm_bdm.status_code, 200)
        self.assertEqual(r_adm_bdm.data["total_leads"], 1)
        self.assertEqual(r_adm_bdm.data["orders_confirmed"], 0)

        r_rep = self.client.get(f"/api/reports/performance/?team={team1.id}&range=today")
        self.assertEqual(r_rep.status_code, 200)
        self.assertEqual(r_rep.data["summary"]["total_leads"], 1)
        self.assertEqual(r_rep.data["filter_summary"]["team_name"], "Alpha Squad")

        # Exports with Team + Date filters
        r_exp = self.client.get(f"/api/admin/export/?format=pdf&team={team1.id}&range=today&date_field=submitted")
        self.assertEqual(r_exp.status_code, 200)

        # Visits, Verification Queue, Follow-ups, Users, Sales Targets all respect Team/BDM/q filters
        r_vis = self.client.get(f"/api/visits/?team={team1.id}&today=1")
        self.assertEqual(r_vis.status_code, 200)
        self.assertEqual(len(r_vis.data), 1)

        r_vw = self.client.get(f"/api/verification-works/?team={team1.id}&submitted_by={self.bdm_a.id}&range=today")
        self.assertEqual(r_vw.status_code, 200)
        self.assertEqual(len(r_vw.data), 1)

        r_fu = self.client.get(f"/api/follow-ups/?bdm={bdm2.id}&q=TeamTwo")
        self.assertEqual(r_fu.status_code, 200)
        self.assertEqual(r_fu.data["counts"]["upcoming"], 1)

        r_tgt = self.client.get(f"/api/sales-targets/?team={team1.id}&year={today.year}&month={today.month}")
        self.assertEqual(r_tgt.status_code, 200)
        self.assertEqual(len(r_tgt.data), 1)
        self.assertEqual(r_tgt.data[0]["user"], self.bdm_a.id)
        SalesTarget.objects.create(user=self.bdm_a, year=today.year - 1, month=12,
                                   target_confirmed=15, target_leads=40)
        for params, expected in [({}, 15), ({"project": self.proj_a.pk}, 5)]:
            report = self.client.get("/api/reports/performance/", {"team": team1.id, **params})
            self.assertEqual(report.status_code, 200)
            row = report.data["bdm_stats"][0]
            self.assertEqual(row["target_confirmed"], expected)
            self.assertEqual(row["actual_confirmed"], 1)

        r_usr = self.client.get(f"/api/users/?team={team1.id}")
        self.assertEqual(r_usr.status_code, 200)
        self.assertEqual([u["id"] for u in r_usr.data], [self.bdm_a.id])

        # Manager Dashboard & Mobile Bootstrap expose teams/bdms & apply filters in 1 request
        self.client.force_authenticate(self.mgr_a)
        r_mgr_dash = self.client.get(f"/api/dashboard/?project={self.proj_a.id}&team={team1.id}&range=today")
        self.assertEqual(r_mgr_dash.status_code, 200)
        self.assertEqual(r_mgr_dash.data["total_leads"], 1)

        r_mob = self.client.get(f"/api/mobile/bootstrap/?project={self.proj_a.id}&team={team1.id}&bdm={self.bdm_a.id}&range=today")
        self.assertEqual(r_mob.status_code, 200)
        self.assertEqual(len(r_mob.data["teams"]), 1)
        self.assertGreaterEqual(len(r_mob.data["bdms"]), 2)
        self.assertEqual(r_mob.data["dashboard"]["total_leads"], 1)
        self.assertEqual(len(r_mob.data["leads"]), 1)

        # Ensure management commands ensure_superadmin & backfill_form_submissions run cleanly & preserve submitter
        call_command("ensure_superadmin")
        from api.models import FormSubmission, FormSubmissionHistory

        before_sub = FormSubmission.objects.get(lead_id=l1_id)
        before_hist = FormSubmissionHistory.objects.filter(lead_id=l1_id).count()
        call_command("backfill_form_submissions")
        before_sub.refresh_from_db()
        self.assertEqual(FormSubmissionHistory.objects.filter(lead_id=l1_id).count(), before_hist)
        self.assertEqual(before_sub.submitted_by_id, self.bdm_a.id)
        self.assertTrue(Merchant.objects.filter(id=m1.id).exists() and Merchant.objects.filter(id=m2.id).exists())

    def test_live_camera_gps_stamp_and_india_map_pins(self):
        import io
        from PIL import Image
        from django.core.files.storage import default_storage
        from django.core.files.uploadedfile import SimpleUploadedFile
        from api.geo import stamp_gps_overlay_on_image
        from api.models import FormSubmission

        # Configure live_camera_only file field in Form Builder schema
        self.client.force_authenticate(self.admin_a)
        r_form = self.client.put(
            f"/api/projects/{self.proj_a.id}/custom-form/",
            {
                "title": "Geo Form",
                "is_active": True,
                "schema": [
                    {"field_id": "shop_name", "label": "Shop Name", "type": "text", "required": True},
                    {
                        "field_id": "shop_live_photo",
                        "label": "Shop Live Photo",
                        "type": "file",
                        "file_accept": "image",
                        "live_camera_only": True,
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(r_form.status_code, 200)

        def make_solid_jpeg():
            img = Image.new("RGB", (640, 480), color=(40, 110, 175))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=90)
            return buf.getvalue()

        # Non-image upload rejected when live_camera_only=True
        self.client.force_authenticate(self.bdm_a)
        r_bad = self.client.post(
            "/api/leads/upload-temp-file/",
            {
                "project": self.proj_a.id,
                "field_id": "shop_live_photo",
                "file": SimpleUploadedFile("doc.pdf", b"%PDF-1.4 dummy", content_type="application/pdf"),
            },
            format="multipart",
        )
        self.assertEqual(r_bad.status_code, 400)

        # Valid live camera capture with GPS -> stamps bottom-left corner & saves JPEG
        r_temp = self.client.post(
            "/api/leads/upload-temp-file/",
            {
                "project": self.proj_a.id,
                "field_id": "shop_live_photo",
                "capture_mode": "camera",
                "latitude": "26.846700",
                "longitude": "80.946200",
                "location_accuracy": "12",
                "location_address": "Gomti Nagar, Lucknow, Uttar Pradesh 226010",
                "location_city": "Lucknow",
                "location_state": "Uttar Pradesh",
                "file": SimpleUploadedFile("camera.jpg", make_solid_jpeg(), content_type="image/jpeg"),
            },
            format="multipart",
        )
        self.assertEqual(r_temp.status_code, 200, r_temp.data)
        self.assertTrue(r_temp.data["stamped"])
        self.assertEqual(r_temp.data["capture_mode"], "camera")
        self.assertEqual(r_temp.data["location"]["city"], "Lucknow")
        self.assertTrue(default_storage.exists(r_temp.data["path"]))
        with default_storage.open(r_temp.data["path"], "rb") as fh:
            stamped_img = Image.open(fh)
            stamped_img.load()
        # Bottom-left corner pixel was altered to dark translucent card (original pixel R=40, G=110, B=175)
        corner_px = stamped_img.getpixel((25, stamped_img.height - 25))
        self.assertLess(corner_px[2], 120)

        # Direct helper handles missing GPS gracefully too (never crashes)
        fallback_cf, _ = stamp_gps_overlay_on_image(
            SimpleUploadedFile("nogps.jpg", make_solid_jpeg(), content_type="image/jpeg"),
            captured_by="BDM A",
        )
        self.assertIsNotNone(fallback_cf)

        # Fresh Direct submission with default GPS pinning
        r_lead = self.client.post(
            "/api/leads/",
            {
                "project": self.proj_a.id,
                "merchant_name": "Lucknow Electronics",
                "merchant_mobile": "9555512345",
                "fresh_direct": True,
                "answers": {"shop_name": "Lucknow Electronics", "shop_live_photo": r_temp.data["url"]},
                "location": {
                    "latitude": 26.8467,
                    "longitude": 80.9462,
                    "accuracy": 14,
                    "address": "Gomti Nagar, Lucknow, Uttar Pradesh",
                    "city": "Lucknow",
                    "state": "Uttar Pradesh",
                    "source": "mobile_gps",
                },
            },
            format="json",
        )
        self.assertEqual(r_lead.status_code, 201, r_lead.data)
        lead_id = r_lead.data["id"]
        sub = FormSubmission.objects.get(lead_id=lead_id)
        self.assertAlmostEqual(float(sub.latitude), 26.8467, places=4)
        self.assertAlmostEqual(float(sub.longitude), 80.9462, places=4)
        self.assertEqual(sub.location_state, "Uttar Pradesh")

        # Existing-lead upload-form-file stamps photo cleanly & does not clobber submission location
        r_up = self.client.post(
            f"/api/leads/{lead_id}/upload-form-file/",
            {
                "field_id": "shop_live_photo",
                "capture_mode": "camera",
                "latitude": "26.850000",
                "longitude": "80.950000",
                "location_address": "Hazratganj, Lucknow, Uttar Pradesh",
                "location_city": "Lucknow",
                "location_state": "Uttar Pradesh",
                "file": SimpleUploadedFile("retake.jpg", make_solid_jpeg(), content_type="image/jpeg"),
            },
            format="multipart",
        )
        self.assertEqual(r_up.status_code, 200, r_up.data)
        self.assertTrue(r_up.data["stamped"])

        # Verify India Map pins + cleanup temp test uploads
        saved_paths = [r_temp.data["path"], r_up.data["path"]]
        try:
            # Desktop Ops edit without GPS preserves original GPS coordinates cleanly
            self.client.force_authenticate(self.ops_a)
            sub_after_edit = self.client.get(f"/api/verification-works/?lead={lead_id}")
            self.assertEqual(sub_after_edit.status_code, 200)
            vw_id = sub_after_edit.data[0]["id"]
            self.assertIsNotNone(sub_after_edit.data[0]["submission_location"])
            self.client.patch(f"/api/verification-works/{vw_id}/answers/", {"answers": {"shop_name": "Lucknow Electronics Pvt"}}, format="json")
            sub.refresh_from_db()
            self.assertAlmostEqual(float(sub.latitude), 26.8467, places=4)

            # India Map pins appear across Admin Dashboard, Role Dashboard & Reports (zero extra API calls)
            self.client.force_authenticate(self.admin_a)
            r_adm = self.client.get(f"/api/admin/dashboard/?project={self.proj_a.id}")
            self.assertEqual(r_adm.status_code, 200)
            pins = r_adm.data.get("submission_pins") or []
            self.assertEqual(len(pins), 1)
            self.assertEqual(pins[0]["lead_id"], lead_id)
            self.assertEqual(pins[0]["state"], "Uttar Pradesh")
            self.assertTrue(pins[0]["photo_url"])

            r_rep = self.client.get(f"/api/reports/performance/?project={self.proj_a.id}")
            self.assertEqual(r_rep.status_code, 200)
            self.assertEqual(len(r_rep.data.get("submission_pins") or []), 1)

            self.client.force_authenticate(self.mgr_a)
            r_dash = self.client.get(f"/api/dashboard/?project={self.proj_a.id}")
            self.assertEqual(r_dash.status_code, 200)
            self.assertEqual(len(r_dash.data.get("submission_pins") or []), 1)
            self.assertEqual(r_dash.data["recent_submissions"][0]["submission_location"]["city"], "Lucknow")
        finally:
            for p in saved_paths:
                if p and default_storage.exists(p):
                    default_storage.delete(p)

class OnboardingSubmissionTests(TestCase):
    def setUp(self):
        organization = Organization.objects.create(
            name="Test organization", slug="onboarding-org", email="test@example.test"
        )
        self.user = User.objects.create_user(
            username="onboarding-user", role=User.Role.BDM, organization=organization
        )
        self.project = Project.objects.create(
            name="Onboarding", slug="onboarding-project", organization=organization,
        )
        self.user.assigned_projects.add(self.project)
        self.form = CustomForm.objects.create(
            project=self.project, title="Merchant form", is_active=True,
            schema=[
                {"field_id": "legacy_name", "label": "Merchant Name", "type": "text", "required": True},
                {"field_id": "legacy_phone", "label": "Merchant Mobile Number", "type": "phone", "required": True},
                {"field_id": "photo", "label": "Store photo", "type": "file", "file_accept": "image", "required": True},
            ],
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = "/api/leads/submit-onboarding/"

    def submit(self, mobile="+91 98765 43210", **fields):
        answers = {"legacy_name": "Demo Store", "legacy_phone": mobile}
        return self.client.post(
            self.url, {"project": self.project.id, "answers": json.dumps(answers), **fields},
            format="multipart",
        )

    def test_required_file_failure_leaves_no_partial_lead(self):
        response = self.submit()
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Lead.objects.exists())
        self.assertFalse(Merchant.objects.exists())

    def test_save_with_file_and_reject_normalized_duplicate(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            response = self.submit(photo=SimpleUploadedFile("store.jpg", b"fixture"))
            self.assertEqual(response.status_code, 201, response.data)
            lead = Lead.objects.get(pk=response.data["lead_id"])
            self.assertEqual(lead.merchant.name, "Demo Store")
            self.assertEqual(lead.merchant.mobile, "9876543210")
            submission = FormSubmission.objects.get(lead=lead)
            self.assertIn("store.jpg", submission.answers["photo"])

            retry = self.submit(mobile="98765-43210")
            self.assertEqual(retry.status_code, 409, retry.data)
            self.assertTrue(retry.data["duplicate"])
            self.assertEqual(Lead.objects.count(), 1)
            self.assertEqual(FormSubmission.objects.count(), 1)

    def test_unassigned_project_rejected(self):
        self.user.assigned_projects.clear()
        response = self.submit()
        self.assertEqual(response.status_code, 403, response.data)
        self.assertFalse(Lead.objects.exists())

    def test_staged_photo_json_submission(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            upload = self.client.post("/api/leads/upload-temp-file/", {
                "project": self.project.pk, "field_id": "photo",
                "file": SimpleUploadedFile("store.jpg", b"fixture"),
            }, format="multipart")
            self.assertEqual(upload.status_code, 200, upload.data)
            answers = {"legacy_name": "Store", "legacy_phone": "9876543210", "photo": "/media/other/store.jpg"}
            payload = {"project": self.project.pk, "answers": answers}
            self.assertEqual(self.client.post(self.url, payload, format="json").status_code, 400)
            self.assertFalse(Lead.objects.exists())
            answers["photo"] = upload.data["url"]
            response = self.client.post(self.url, payload, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(FormSubmission.objects.get().answers["photo"], answers["photo"])

    def test_ownly_geo_photo_and_retake_preserve_saved_answers(self):
        import io
        from PIL import Image

        self.project.name = "Ownly (dummy)"
        self.project.save(update_fields=["name"])
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            response = self.submit(photo=SimpleUploadedFile("original.jpg", b"fixture"))
            self.assertEqual(response.status_code, 201, response.data)
            lead = Lead.objects.get(pk=response.data["lead_id"])
            sub = FormSubmission.objects.get(lead=lead)
            # Simulate an older partial lead cache alongside a complete submission.
            Lead.objects.filter(pk=lead.pk).update(custom_data={"legacy_name": "", "other_photo": "/media/other.jpg"})
            image = io.BytesIO()
            Image.new("RGB", (960, 720), "blue").save(image, "JPEG")
            for mode in ("camera", "gallery"):
                result = self.client.post(f"/api/leads/{lead.pk}/upload-form-file/", {
                    "field_id": "photo", "capture_mode": mode,
                    "latitude": "26.8467", "longitude": "80.9462",
                    "location_address": "Gomti Nagar, Lucknow, Uttar Pradesh",
                    "location_city": "Lucknow", "location_state": "Uttar Pradesh",
                    "file": SimpleUploadedFile(mode + ".jpg", image.getvalue(), content_type="image/jpeg"),
                }, format="multipart")
                self.assertEqual(result.status_code, 200, result.data)
                if mode == "camera":
                    self.assertTrue(result.data["stamped"])
                sub.refresh_from_db()
                lead.refresh_from_db()
                self.assertEqual(sub.answers.get("legacy_name"), "Demo Store")
                self.assertEqual(sub.answers.get("legacy_phone"), "+91 98765 43210")
                self.assertEqual(sub.answers["other_photo"], "/media/other.jpg")
                self.assertEqual(sub.answers["photo"], result.data["url"])
                self.assertEqual(lead.custom_data, sub.answers)

    def test_directory_removal_keeps_submission_and_webp(self):
        import io
        from PIL import Image
        from django.core.files.storage import default_storage
        from urllib.parse import urlsplit
        img = io.BytesIO()
        Image.new("RGB", (2400, 1800), "navy").save(img, "JPEG")
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            result = self.submit(photo=SimpleUploadedFile("store.jpg", img.getvalue(), "image/jpeg"))
            self.assertEqual(result.status_code, 201, result.data)
            sub = FormSubmission.objects.get()
            path = urlsplit(sub.answers["photo"]).path.split("/media/")[-1]
            self.assertTrue(path.endswith(".webp"))
            with default_storage.open(path) as fh:
                self.assertLess(fh.size, len(img.getvalue()))
                with Image.open(fh) as image:
                    self.assertEqual(image.format, "WEBP")
                    self.assertEqual(image.size, (1600, 1200))
            admin = User.objects.create_user(username="directory-admin", role=User.Role.ADMIN,
                                             organization=self.user.organization)
            url = f"/api/users/{self.user.pk}/"
            self.client.force_authenticate(admin)
            self.assertEqual(self.client.post(url + "archive/").status_code, 400)
            self.assertEqual(self.client.delete(url).status_code, 204)
            self.assertEqual(self.client.patch(url, {"is_active_user": True}, format="json").status_code, 200)
            self.user.refresh_from_db()
            self.assertTrue(self.user.is_active and self.user.is_active_user)
            self.assertEqual(self.client.delete(url).status_code, 204)
            self.assertEqual(self.client.post(url + "archive/").status_code, 204)
            self.assertEqual(self.client.patch(url, {"is_active_user": True}, format="json").status_code, 404)
            self.assertNotIn(self.user.pk, [u["id"] for u in self.client.get("/api/users/?all=1").data])
            sub.refresh_from_db()
            self.assertEqual(sub.submitted_by.username, "onboarding-user")
            self.assertEqual(sub.answers["legacy_name"], "Demo Store")
            self.assertTrue(default_storage.exists(path))
            self.assertTrue(sub.history.filter(submitted_by=self.user).exists())
            from .hrms_sso import resolve_crm_user
            User.objects.filter(pk=self.user.pk).update(hrms_user_id="demo-locked")
            with self.assertRaisesRegex(ValueError, "disabled"):
                resolve_crm_user({"hrms_user_id": "demo-locked", "username": self.user.username})


    def test_legacy_app_stamp_from_selected_photo(self):
        import io
        from unittest.mock import patch
        from PIL import Image, ImageDraw
        from .views import _build_submission_map_pins

        merchant = Merchant.objects.create(project=self.project, name="Ownly Store", mobile="9876543210")
        lead = Lead.objects.create(project=self.project, merchant=merchant, bdm=self.user)
        img = Image.new("RGB", (680, 900), "black")
        ImageDraw.Draw(img).rectangle((0, 700, 7, 900), fill="#f36826")
        jpeg = io.BytesIO()
        img.save(jpeg, "JPEG", quality=88)
        urls = []
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory), patch(
            "api.geo.reverse_geocode", return_value={"state": "Uttar Pradesh"}
        ), patch("api.camera_stamp._read_line", side_effect=[
            "Lat 26.846700° Long 80.946200°", "Lat 95.000000° Long 80.946200°",
            "Lat 28.600000° Long 77.200000°",
        ]):
            for i in range(3):
                result = self.client.post(f"/api/leads/{lead.pk}/upload-form-file/", {
                    "field_id": "photo", "file": SimpleUploadedFile(f"shot{i}.jpg", jpeg.getvalue(), "image/jpeg"),
                }, format="multipart")
                self.assertEqual(result.status_code, 200, result.data)
                urls.append(result.data["url"])
            response = self.client.post(f"/api/leads/{lead.pk}/form_submission/", {
                "answers": {"legacy_name": merchant.name, "legacy_phone": merchant.mobile, "photo": urls[:2]},
            }, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            sub = FormSubmission.objects.get(lead=lead)
            self.assertEqual(sub.location_source, "photo_stamp_ocr")
            self.assertAlmostEqual(float(sub.latitude), 26.8467, places=4)
            self.assertEqual(sub.history.filter(action="file_upload").count(), 2)
            self.assertEqual(len(_build_submission_map_pins(FormSubmission.objects.all())), 1)


            from django.core.management import call_command
            sub.history.all().delete()
            FormSubmission.objects.filter(pk=sub.pk).update(latitude=None, longitude=None)
            with patch("api.camera_stamp._read_line", return_value="Lat 26.846700  Long 80.946200 "):
                call_command("backfill_camera_gps")
                sub.refresh_from_db()
                self.assertIsNone(sub.latitude)
                call_command("backfill_camera_gps", "--apply")
                sub.refresh_from_db()
                self.assertAlmostEqual(float(sub.longitude), 80.9462, places=4)

    def test_ownly_before_submit_photo_does_not_publish_or_refresh_form(self):
        import io
        from unittest.mock import patch
        from PIL import Image
        from api.models import VerificationWork

        self.project.name = "Ownly (dummy)"
        self.project.save(update_fields=["name"])
        draft = {"legacy_name": "Ownly Store", "legacy_phone": "9876543210"}
        schema_url = f"/api/projects/{self.project.pk}/custom-form/"
        before = self.client.get(schema_url)
        self.assertEqual(before.status_code, 200)
        jpeg = io.BytesIO()
        Image.new("RGB", (960, 720), "green").save(jpeg, "JPEG")
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            for has_lead in (False, True):
                endpoint = "/api/leads/upload-temp-file/"
                if has_lead:
                    merchant = Merchant.objects.create(project=self.project, name="Ownly Store", mobile="9876543210")
                    lead = Lead.objects.create(project=self.project, merchant=merchant, bdm=self.user)
                    endpoint = f"/api/leads/{lead.pk}/upload-form-file/"
                    workspace = f"/api/leads/{lead.pk}/workspace/"
                    initial = self.client.get(workspace)
                    self.assertEqual(initial.status_code, 200, initial.data)
                for mode in ("camera", "gallery"):
                    with patch("api.signals._broadcast") as broadcast:
                        response = self.client.post(endpoint, {
                            "project": self.project.pk, "field_id": "photo", "capture_mode": mode,
                            "latitude": "26.8467", "longitude": "80.9462",
                            "location_address": "Lucknow", "location_state": "Uttar Pradesh",
                            "file": SimpleUploadedFile("ownly.jpg", jpeg.getvalue(), content_type="image/jpeg"),
                        }, format="multipart")
                    self.assertEqual(response.status_code, 200, response.data)
                    if mode == "camera":
                        self.assertTrue(response.data["stamped"])
                    self.assertFalse(FormSubmission.objects.exists())
                    self.assertFalse(VerificationWork.objects.exists())
                    broadcast.assert_not_called()
                    self.assertEqual(self.client.get(schema_url).data, before.data)
                    if has_lead:
                        lead.refresh_from_db()
                        self.assertEqual(lead.custom_data, {})
                        current = self.client.get(workspace)
                        self.assertEqual(current.data, initial.data)
                    else:
                        self.assertFalse(Lead.objects.exists())
            submitted = self.client.post(f"/api/leads/{lead.pk}/form_submission/", {
                "answers": {**draft, "photo": response.data["url"]},
            }, format="json")
            self.assertEqual(submitted.status_code, 200, submitted.data)
            self.assertEqual(FormSubmission.objects.get().answers, {**draft, "photo": response.data["url"]})
            self.assertEqual(VerificationWork.objects.count(), 1)
            sub = FormSubmission.objects.get()
            self.assertAlmostEqual(float(sub.latitude), 26.8467, places=4)
            self.assertEqual(sub.history.filter(action="file_upload").count(), 1)
