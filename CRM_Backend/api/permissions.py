from collections import deque

from django.contrib.auth import get_user_model
from django.db.models import Q

User = get_user_model()


def is_superadmin(user):
    return getattr(user, "role", None) == User.Role.SUPERADMIN


def is_admin(user):
    return user.role in (User.Role.ADMIN, User.Role.SUPERADMIN)


def is_company_admin(user):
    return user.role == User.Role.ADMIN


def tenant_org_id(user):
    """Organization id for tenant-scoped users. SuperAdmin is platform-wide (None)."""
    if not user or is_superadmin(user):
        return None
    return getattr(user, "organization_id", None)


def _clamp_projects_to_org(qs, user):
    oid = tenant_org_id(user)
    if oid:
        return qs.filter(organization_id=oid)
    if is_company_admin(user) and not oid:
        return qs.none()
    return qs


def _clamp_leads_to_org(qs, user):
    oid = tenant_org_id(user)
    if oid:
        return qs.filter(project__organization_id=oid)
    if is_company_admin(user) and not oid:
        return qs.none()
    return qs


def is_ops(user):
    return user.role == User.Role.OPS


def is_manager(user):
    return user.role == User.Role.MANAGER


def is_manager_or_admin(user):
    return user.role in (User.Role.ADMIN, User.Role.SUPERADMIN, User.Role.MANAGER, User.Role.TL)


def can_assign_verification(user):
    return user.role in (User.Role.ADMIN, User.Role.SUPERADMIN, User.Role.MANAGER, User.Role.TL)


def can_delete_leads(user):
    return user.role in (User.Role.ADMIN, User.Role.SUPERADMIN, User.Role.MANAGER)


def can_manage_merchants(user):
    return user.role in (User.Role.ADMIN, User.Role.SUPERADMIN, User.Role.MANAGER, User.Role.TL)


def build_me_payload(user) -> dict:
    """Unified /api/me/ payload reused across login, /api/me/, and /api/mobile/bootstrap/."""
    from .entitlements import ensure_org_entitlements
    from .page_access import allowed_pages_for_user
    from .serializers import OrganizationSerializer, UserSerializer

    org = getattr(user, "organization", None)
    if org is not None:
        ensure_org_entitlements(org)
        org.refresh_from_db()
        try:
            from .org_roles import ensure_org_roles

            ensure_org_roles(org)
        except Exception:
            pass

    data = UserSerializer(user).data
    data["allowed_pages"] = allowed_pages_for_user(user)
    allowed = user_has_crm_pro_mobile_access(user)
    data["crm_pro_mobile_access"] = allowed
    data["crm_pro_mobile_reason"] = None if allowed else (
        "CRM Pro mobile is not enabled for your account or project. Ask your Admin."
    )
    data["organization_detail"] = OrganizationSerializer(org).data if org else None
    data["is_superadmin"] = user.role == User.Role.SUPERADMIN
    return data


def can_edit_lead_data(user, lead=None):
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if is_superadmin(user) or is_company_admin(user):
        return True
    if not getattr(user, "can_edit_leads", True):
        return False
    if user.role in (User.Role.MANAGER, User.Role.TL, User.Role.BDM, User.Role.OPS):
        return True
    return False


def verification_works_for_user(user):
    from django.db.models import Q

    from .models import VerificationWork

    qs = VerificationWork.objects.select_related(
        "lead",
        "lead__merchant",
        "lead__project",
        "lead__project__custom_form",
        "lead__bdm",
        "assigned_to",
        "assigned_by",
        "document",
        "form_submission",
        "form_submission__submitted_by",
        "form_submission__custom_form",
    )
    if is_superadmin(user):
        return qs
    if is_company_admin(user):
        oid = tenant_org_id(user)
        if not oid:
            return qs.none()
        # Strict tenant isolation — never include other orgs or orphan cross-tenant rows
        return qs.filter(
            Q(organization_id=oid) | Q(lead__project__organization_id=oid)
        ).distinct()
    if user.role in (User.Role.MANAGER, User.Role.TL):
        ids = get_descendant_ids(user)
        ids.add(user.id)
        pids = set(project_ids_for_user(user) or set())
        # Inherit projects from team BDMs so Manager sees their submissions even without own assignment
        if ids:
            from .models import Team

            pids.update(
                User.objects.filter(id__in=ids)
                .exclude(id=user.id)
                .values_list("assigned_projects", flat=True)
            )
            pids.update(
                Team.objects.filter(Q(manager_id__in=ids) | Q(members__id__in=ids))
                .exclude(project_id=None)
                .values_list("project_id", flat=True)
            )
            pids = {i for i in pids if i}

        q = (
            Q(assigned_to_id__in=ids)
            | Q(assigned_by=user)
            | Q(lead__bdm_id__in=ids)
            | Q(form_submission__submitted_by_id__in=ids)
        )
        if pids:
            q |= Q(lead__project_id__in=pids)
        oid = tenant_org_id(user)
        if oid:
            qs = qs.filter(q).filter(
                Q(organization_id=oid) | Q(lead__project__organization_id=oid)
            )
            return qs.distinct()
        return qs.filter(q).distinct()

    if user.role == User.Role.OPS:
        q = Q(assigned_to=user)
        oid = tenant_org_id(user)
        if oid:
            q |= Q(
                status__in=["open", "reopened"],
            ) & (
                Q(organization_id=oid) | Q(lead__project__organization_id=oid)
            )
        return qs.filter(q).distinct()

    # BDM — own queue if assigned verification tasks
    qs = qs.filter(Q(assigned_to=user) | Q(lead__bdm=user))
    oid = tenant_org_id(user)
    if oid:
        qs = qs.filter(Q(organization_id=oid) | Q(lead__project__organization_id=oid))
    return qs.distinct()


def leads_for_user(user):
    from .models import Lead

    if is_superadmin(user):
        return Lead.objects.all()

    if is_company_admin(user):
        oid = tenant_org_id(user)
        if not oid:
            return Lead.objects.none()
        return Lead.objects.filter(project__organization_id=oid)

    if user.role == User.Role.MANAGER:
        descendants = get_descendant_ids(user)
        qs = Lead.objects.filter(Q(bdm=user) | Q(bdm_id__in=descendants))
    elif user.role == User.Role.TL:
        team_ids = get_descendant_ids(user)
        qs = Lead.objects.filter(Q(bdm=user) | Q(bdm_id__in=team_ids))
    elif user.role == User.Role.OPS:
        # Ops need lead/form data for verification — via assigned or open company work
        from .models import VerificationWork

        oid = tenant_org_id(user)
        work_q = Q(assigned_to=user)
        if oid:
            work_q |= Q(status__in=["open", "reopened"], organization_id=oid) | Q(
                status__in=["open", "reopened"], lead__project__organization_id=oid
            )
        work_lead_ids = VerificationWork.objects.filter(work_q).values_list("lead_id", flat=True)
        qs = Lead.objects.filter(id__in=work_lead_ids)
    else:
        qs = Lead.objects.filter(bdm=user)

    # Only clamp when user has an explicit project list — never wipe hierarchy leads
    project_ids = project_ids_for_user(user)
    if project_ids:
        if user.role in (User.Role.MANAGER, User.Role.TL):
            descendants = get_descendant_ids(user)
            qs = qs.filter(Q(project_id__in=project_ids) | Q(bdm_id__in=descendants) | Q(bdm=user))
        elif user.role != User.Role.OPS:
            qs = qs.filter(project_id__in=project_ids)

    return _clamp_leads_to_org(qs, user)


def get_descendant_ids(user):
    """All users in the reporting chain below this user (recursive), same organization only."""
    ids = set()
    oid = tenant_org_id(user)
    base = User.objects.all()
    if oid:
        base = base.filter(organization_id=oid)
    queue = deque(base.filter(reports_to=user).values_list("id", flat=True))
    while queue:
        uid = queue.popleft()
        if uid in ids:
            continue
        ids.add(uid)
        queue.extend(base.filter(reports_to_id=uid).values_list("id", flat=True))
    return ids


def _direct_project_ids(user):
    """Projects explicitly assigned to a user or via team membership/management."""
    from .models import Team

    ids = set(user.assigned_projects.values_list("id", flat=True))
    ids.update(
        Team.objects.filter(Q(manager=user) | Q(members=user))
        .exclude(project_id=None)
        .values_list("project_id", flat=True)
    )
    return {i for i in ids if i}


def project_ids_for_user(user):
    """
    Effective project scope for hierarchy ACL.

    SuperAdmin → None (unrestricted platform).
    Company Admin → set of project ids in their organization only.
    Others → assigned/team/hierarchy projects, clamped to their organization.
    """
    from .models import Project

    if not user or not getattr(user, "is_authenticated", False):
        return set()
    if is_superadmin(user):
        return None
    if is_company_admin(user):
        oid = tenant_org_id(user)
        if not oid:
            return set()
        return set(Project.objects.filter(organization_id=oid).values_list("id", flat=True))

    ids = set(_direct_project_ids(user))

    # Inherit from reporting chain so Manager's project access flows to TL/BDM team
    ancestor = getattr(user, "reports_to", None)
    seen = {user.id}
    while ancestor and ancestor.id not in seen:
        seen.add(ancestor.id)
        if ancestor.role in (User.Role.MANAGER, User.Role.TL, User.Role.ADMIN, User.Role.SUPERADMIN):
            ids |= _direct_project_ids(ancestor)
        ancestor = getattr(ancestor, "reports_to", None)

    # Inherit from descendants so Manager/TL see BDM-assigned projects
    if user.role in (User.Role.MANAGER, User.Role.TL):
        desc = get_descendant_ids(user)
        if desc:
            from .models import Team

            ids.update(
                User.objects.filter(id__in=desc).values_list("assigned_projects", flat=True)
            )
            ids.update(
                Team.objects.filter(Q(manager_id__in=desc) | Q(members__id__in=desc))
                .exclude(project_id=None)
                .values_list("project_id", flat=True)
            )

    ids = {i for i in ids if i}
    oid = tenant_org_id(user)
    if oid and ids:
        ids = set(
            Project.objects.filter(id__in=ids, organization_id=oid).values_list("id", flat=True)
        )
    elif oid and not ids:
        # No assigned projects yet — empty is correct (don't leak other orgs)
        ids = set()
    return ids


def projects_for_user(user):
    """Project queryset visible to the user — strictly org-scoped for tenants."""
    from .models import Project

    if is_superadmin(user):
        return Project.objects.all()
    if is_company_admin(user):
        oid = tenant_org_id(user)
        if not oid:
            return Project.objects.none()
        return Project.objects.filter(organization_id=oid)

    ids = project_ids_for_user(user)
    if not ids:
        # Fallback: projects of leads the user can already see (avoid empty shell)
        lead_pids = set(
            leads_for_user(user).exclude(project_id=None).values_list("project_id", flat=True).distinct()[:200]
        )
        if not lead_pids:
            return Project.objects.none()
        return _clamp_projects_to_org(Project.objects.filter(id__in=lead_pids), user)
    return _clamp_projects_to_org(Project.objects.filter(id__in=ids), user)


def user_can_access_project(user, project_id):
    if not project_id:
        return False
    if is_superadmin(user):
        return True
    from .models import Project

    if is_company_admin(user):
        oid = tenant_org_id(user)
        if not oid:
            return False
        return Project.objects.filter(id=project_id, organization_id=oid).exists()
    ids = project_ids_for_user(user)
    if ids is not None and int(project_id) in ids:
        return True
    # Allow if user has leads on this project (hierarchy fallback) — still org-clamped
    return leads_for_user(user).filter(project_id=project_id).exists()


ROLE_RANK = {
    User.Role.ADMIN: 0,
    User.Role.MANAGER: 1,
    User.Role.TL: 2,
    User.Role.BDM: 3,
    User.Role.OPS: 3,
}
TEAM_MEMBER_ROLES = (User.Role.MANAGER, User.Role.TL, User.Role.BDM, User.Role.OPS)


def can_manage_team_members(user):
    """Company Admin, or a field user whose role has the "Manage team members" permission."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if is_company_admin(user):
        return True
    if user.role not in TEAM_MEMBER_ROLES or not getattr(user, "organization_id", None):
        return False
    from .page_access import TEAM_MANAGE_PAGE, user_can_access_page

    return user_can_access_page(user, TEAM_MANAGE_PAGE)


def team_assignable_roles(actor):
    """Base roles an actor may give to people they add or edit."""
    if is_company_admin(actor):
        return list(TEAM_MEMBER_ROLES)
    if not can_manage_team_members(actor):
        return []
    rank = ROLE_RANK.get(actor.role)
    if rank is None:
        return []
    # Field-level leads (BDM / Ops) may add peers below them; everyone else only lower ranks.
    return [r for r in TEAM_MEMBER_ROLES if ROLE_RANK[r] > rank or (rank >= 3 and ROLE_RANK[r] >= 3)]


def users_for_user(user):
    """Users visible in hierarchy for listing/management. SuperAdmin accounts are never listed."""
    base = User.objects.exclude(role=User.Role.SUPERADMIN)
    if is_superadmin(user):
        # Platform operator does not manage org staff via Users API
        return base.none()
    if is_company_admin(user):
        qs = base.filter(is_active_user=True)
        if user.organization_id:
            qs = qs.filter(organization_id=user.organization_id)
        return qs
    if user.role in (User.Role.MANAGER, User.Role.TL) or can_manage_team_members(user):
        descendants = get_descendant_ids(user)
        return base.filter(Q(id=user.id) | Q(id__in=descendants))
    return base.filter(id=user.id)


def can_manage_user(actor, target):
    if not target or target.role == User.Role.SUPERADMIN:
        return False
    if is_superadmin(actor):
        return False  # company staff managed by company Admin only
    if is_company_admin(actor):
        if actor.organization_id and target.organization_id != actor.organization_id:
            return False
        return True
    if target.id == actor.id or target.role == User.Role.ADMIN:
        return False
    if not can_manage_team_members(actor):
        return False
    if target.organization_id != actor.organization_id:
        return False
    return target.id in get_descendant_ids(actor)


def can_deactivate_user(actor, target):
    """
    Deactivate / disable login.
    Company Admin accounts may only be deactivated by platform Super Admin
    (e.g. org suspend / reject). Nobody else — including other Admins — can.
    """
    if not target:
        return False
    if target.role == User.Role.SUPERADMIN:
        return False
    if target.role == User.Role.ADMIN:
        return is_superadmin(actor)
    if is_superadmin(actor):
        return True
    if is_company_admin(actor):
        if actor.organization_id and target.organization_id != actor.organization_id:
            return False
        # Never allow self-deactivate via Users API either for safety
        if target.id == actor.id:
            return False
        return True
    return can_manage_user(actor, target)


def teams_for_user(user):
    from .models import Team

    if is_superadmin(user):
        return Team.objects.all()
    if is_company_admin(user):
        oid = tenant_org_id(user)
        if not oid:
            return Team.objects.none()
        return Team.objects.filter(project__organization_id=oid)
    if user.role == User.Role.MANAGER:
        qs = Team.objects.filter(manager=user)
    elif user.role == User.Role.TL:
        qs = Team.objects.filter(Q(manager=user) | Q(members=user)).distinct()
    elif can_manage_team_members(user):
        qs = Team.objects.filter(manager=user)
    else:
        return Team.objects.none()
    oid = tenant_org_id(user)
    if oid:
        qs = qs.filter(project__organization_id=oid)
    return qs


def can_manage_team(user):
    return user.role in (User.Role.ADMIN, User.Role.MANAGER, User.Role.TL) or can_manage_team_members(user)


def can_assign_visits(user):
    return user.role in (User.Role.ADMIN, User.Role.MANAGER, User.Role.TL)


def can_reassign_leads(user):
    return user.role in (User.Role.ADMIN, User.Role.MANAGER, User.Role.TL)


from .utils import normalize_mobile


def find_duplicate_leads(user, project_id, mobile, *, exclude_lead_id=None):
    """Leads for the same normalized mobile within a project (visible to user)."""
    from .models import Lead

    norm = normalize_mobile(mobile)
    if not norm or not project_id:
        return []
    if not user_can_access_project(user, project_id):
        return []
    qs = leads_for_user(user).filter(project_id=project_id).select_related("merchant", "bdm", "product", "project")
    if exclude_lead_id:
        qs = qs.exclude(id=exclude_lead_id)
    return [lead for lead in qs if normalize_mobile(lead.merchant.mobile) == norm]


def can_reassign_to(actor, target):
    """Target must be an active BDM/TL in actor's visible hierarchy (Admin: any in same org)."""
    if not target or not target.is_active_user:
        return False
    if target.role not in (User.Role.BDM, User.Role.TL, User.Role.MANAGER):
        return False
    if is_superadmin(actor):
        return True
    if is_company_admin(actor):
        if actor.organization_id and target.organization_id != actor.organization_id:
            return False
        return True
    if target.id == actor.id:
        return True
    return target.id in get_descendant_ids(actor)


def user_can_access_project_form(user, project_id):
    return user_can_access_project(user, project_id)


def visits_for_user(user):
    from .models import LeadVisit

    qs = LeadVisit.objects.select_related("lead", "assigned_to", "assigned_by", "lead__merchant")
    if is_superadmin(user):
        return qs
    if is_company_admin(user):
        oid = tenant_org_id(user)
        if not oid:
            return LeadVisit.objects.none()
        return qs.filter(lead__project__organization_id=oid)
    if user.role == User.Role.BDM:
        qs = qs.filter(assigned_to=user)
    else:
        descendants = get_descendant_ids(user)
        qs = qs.filter(Q(assigned_to=user) | Q(assigned_to_id__in=descendants) | Q(assigned_by=user))

    project_ids = project_ids_for_user(user)
    if project_ids is not None:
        if not project_ids:
            return LeadVisit.objects.none()
        qs = qs.filter(lead__project_id__in=project_ids)
    oid = tenant_org_id(user)
    if oid:
        qs = qs.filter(lead__project__organization_id=oid)
    return qs


def my_assigned_visits(user):
    """Visits in the current user's personal workdesk queue."""
    from .models import LeadVisit

    qs = LeadVisit.objects.select_related(
        "lead", "assigned_to", "assigned_by", "lead__merchant"
    ).filter(assigned_to=user)
    project_ids = project_ids_for_user(user)
    if project_ids is not None:
        if not project_ids:
            return LeadVisit.objects.none()
        qs = qs.filter(lead__project_id__in=project_ids)
    oid = tenant_org_id(user)
    if oid:
        qs = qs.filter(lead__project__organization_id=oid)
    return qs


def effective_form_schema(form_or_schema, enable_collection=None):
    """
    Return schema used for fill/validation.
    Collection (Amount Collected) fields stay hidden until enable_collection is on.
    """
    if hasattr(form_or_schema, "schema"):
        schema = list(form_or_schema.schema or [])
        if enable_collection is None:
            enable_collection = bool(getattr(form_or_schema, "enable_collection", False))
    else:
        schema = list(form_or_schema or [])
        if enable_collection is None:
            enable_collection = False
    if enable_collection:
        return schema
    return [f for f in schema if f.get("metric_role") != "collection"]


_FILE_EXT_MAP = {
    "pdf": [".pdf"],
    "excel": [".xls", ".xlsx"],
    "word": [".doc", ".docx"],
    "image": [".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"],
    "csv": [".csv"],
    "document": [".pdf", ".doc", ".docx", ".xls", ".xlsx"],
}


def allowed_extensions_for_file_field(field_def):
    if not isinstance(field_def, dict):
        return None
    if field_def.get("live_camera_only"):
        return _FILE_EXT_MAP["image"]
    accept_key = field_def.get("file_accept") or "any"
    return _FILE_EXT_MAP.get(accept_key)


def validate_single_file_field(field_def, filename):
    """Validate one file upload without requiring other form answers."""
    if not field_def or field_def.get("type") != "file":
        return ["Invalid file field."]
    allowed = allowed_extensions_for_file_field(field_def)
    if allowed and filename:
        lower = str(filename).lower()
        if not any(lower.endswith(ext) for ext in allowed):
            label = field_def.get("label") or "File"
            if field_def.get("live_camera_only"):
                return [f"{label}: live camera photo image required (JPG/PNG/WEBP)"]
            return [f"{label}: invalid file type for this field"]
    return []


def validate_form_answers(schema, answers):
    import re

    errors = []

    def selected_options(field):
        fid = field.get("field_id")
        raw = answers.get(fid)
        if field.get("type") == "multiselect":
            return [str(x) for x in raw] if isinstance(raw, list) else []
        if raw is None or raw == "":
            return []
        return [str(raw)]

    # Fields only shown when an option rule reveals them
    conditional_ids = set()
    revealed_ids = set()
    for field in schema or []:
        for rule in field.get("option_rules") or []:
            for sid in rule.get("show_field_ids") or []:
                conditional_ids.add(sid)
        if not field.get("option_rules"):
            continue
        selected = selected_options(field)
        for rule in field.get("option_rules") or []:
            if rule.get("option") in selected:
                for sid in rule.get("show_field_ids") or []:
                    revealed_ids.add(sid)

    # Early-end flow: skip required checks on later step panels
    end_early = False
    for field in schema or []:
        for rule in field.get("option_rules") or []:
            if rule.get("option") in selected_options(field) and rule.get("flow") == "end":
                end_early = True
                break
        if end_early:
            break

    # If next_step is also selected, it wins over end
    if end_early:
        for field in schema or []:
            for rule in field.get("option_rules") or []:
                if rule.get("option") in selected_options(field) and rule.get("flow") == "next_step":
                    end_early = False
                    break

    past_break_after_end = False
    for field in schema or []:
        fid = field.get("field_id")
        if not fid:
            continue
        ftype = field.get("type", "text")
        if ftype == "step_break":
            if end_early:
                past_break_after_end = True
            continue
        if past_break_after_end:
            continue
        if fid in conditional_ids and fid not in revealed_ids:
            continue

        if ftype in ("dropdown", "radio", "multiselect"):
            from .form_sync import validate_option_captures

            errors.extend(validate_option_captures(field, answers))

        val = answers.get(fid)
        label = field.get("label", fid)

        if field.get("required"):
            empty = val is None or (isinstance(val, str) and not str(val).strip())
            if ftype == "multiselect":
                empty = not isinstance(val, list) or len(val) == 0
            if empty:
                errors.append(f"{label} is required")
                continue

        if val is None or val == "" or (isinstance(val, list) and not val):
            continue

        if ftype == "email" and isinstance(val, str):
            if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", val.strip()):
                errors.append(f"{label} must be a valid email address")

        if ftype == "url" and isinstance(val, str):
            if not re.match(r"^https?://", val.strip(), re.I):
                errors.append(f"{label} must be a valid URL (starting with http:// or https://)")

        if ftype in ("number", "currency"):
            try:
                num = float(val)
                if field.get("min") is not None and num < float(field["min"]):
                    errors.append(f"{label} must be at least {field['min']}")
                if field.get("max") is not None and num > float(field["max"]):
                    errors.append(f"{label} must be at most {field['max']}")
            except (TypeError, ValueError):
                errors.append(f"{label} must be a valid number")

        if ftype == "file" and isinstance(val, str) and val.strip():
            if val.startswith("http://") or val.startswith("https://") or val.startswith("/media/"):
                continue
            allowed = allowed_extensions_for_file_field(field)
            if allowed:
                lower = val.lower()
                if not any(lower.endswith(ext) for ext in allowed):
                    errors.append(f"{label}: invalid file type for this field")

    return errors


ROLE_LABELS = {
    "collection": "Amount Collected",
    "pending_amount": "Collection Pending",
    "deal_value": "Deal Value",
}


def discover_money_fields(project_ids=None):
    """Map field_id -> {role, label, currency} from project form schemas."""
    from .models import CustomForm

    qs = CustomForm.objects.all()
    if project_ids is not None:
        ids = [int(x) for x in project_ids if x is not None and str(x).strip() != ""]
        qs = qs.filter(project_id__in=ids or [-1])

    mapping = {}
    for form in qs.only("schema"):
        schema = form.schema or []
        if isinstance(schema, str):
            continue
        if not isinstance(schema, list):
            continue
        for field in schema:
            if not isinstance(field, dict):
                continue
            fid = field.get("field_id")
            role = field.get("metric_role")
            ftype = field.get("type", "text")
            if not fid or ftype not in ("currency", "number"):
                continue
            # Infer KPI role from label when form builder left metric_role blank
            if not role:
                label_l = (field.get("label") or "").lower()
                fid_l = str(fid).lower()
                hay = f"{label_l} {fid_l}"
                if any(x in hay for x in ("collected", "amount collected", "payment received", "collection amount")):
                    role = "collection"
                elif any(x in hay for x in ("pending", "outstanding", "due amount", "collection pending")):
                    role = "pending_amount"
                elif any(x in hay for x in ("deal value", "order value", "gmv", "deal_value")):
                    role = "deal_value"
                else:
                    continue
            if role not in ("collection", "pending_amount", "deal_value"):
                continue
            mapping[fid] = {
                "role": role,
                "label": field.get("label") or ROLE_LABELS.get(role, role),
                "currency": field.get("currency") or "INR",
            }
    return mapping


def aggregate_money_metrics(leads_qs, project_ids=None):
    """Sum tagged amount fields from lead.custom_data for dashboard KPIs."""
    empty = {
        "has_money": False,
        "metrics": [],
        "total_collection": 0,
        "total_pending": 0,
        "total_deal_value": 0,
    }
    try:
        mapping = discover_money_fields(project_ids)
        if not mapping:
            return empty

        totals = {}
        labels = {}
        currencies = {}
        for meta in mapping.values():
            role = meta["role"]
            totals.setdefault(role, 0.0)
            labels.setdefault(role, meta["label"])
            currencies.setdefault(role, meta["currency"])

        # Use values() — avoids FieldError when leads_qs already has select_related()
        for row in leads_qs.values("custom_data").iterator(chunk_size=500):
            data = row.get("custom_data") or {}
            if not isinstance(data, dict):
                continue
            for fid, meta in mapping.items():
                raw = data.get(fid)
                if raw is None or raw == "":
                    continue
                try:
                    totals[meta["role"]] += float(raw)
                except (TypeError, ValueError):
                    continue

        metrics = [
            {
                "role": role,
                "label": labels.get(role, ROLE_LABELS.get(role, role)),
                "total": round(total, 2),
                "currency": currencies.get(role, "INR"),
            }
            for role, total in totals.items()
        ]
        metrics.sort(key=lambda m: {"pending_amount": 0, "collection": 1, "deal_value": 2}.get(m["role"], 9))

        return {
            "has_money": True,
            "metrics": metrics,
            "total_collection": round(totals.get("collection", 0), 2),
            "total_pending": round(totals.get("pending_amount", 0), 2),
            "total_deal_value": round(totals.get("deal_value", 0), 2),
        }
    except Exception:
        # Never take down dashboard / admin console for money rollups
        return empty


def user_has_crm_pro_mobile_access(user) -> bool:
    """Trackbook mobile CRM — Admin + field roles (Manager/TL/BDM/Ops) by default.

    Admin can hard-disable a user with ``crm_pro_mobile_enabled=False``.
    Otherwise Manager / TL / BDM / Ops can use the app (same CRM APIs as web).
    Legacy project flag still grants access when set.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not getattr(user, "is_active_user", True) or not user.is_active:
        return False
    if is_admin(user) or is_superadmin(user):
        return True
    explicit = getattr(user, "crm_pro_mobile_enabled", None)
    if explicit is False:
        return False
    if explicit is True:
        return True
    # Field staff work on mobile by default (not BDM-only)
    if user.role in (User.Role.MANAGER, User.Role.TL, User.Role.BDM, User.Role.OPS):
        return True
    from .models import Project

    pids = project_ids_for_user(user)
    if pids is None:
        return Project.objects.filter(is_active=True, crm_pro_mobile_enabled=True).exists()
    if not pids:
        return False
    return Project.objects.filter(id__in=pids, crm_pro_mobile_enabled=True).exists()
