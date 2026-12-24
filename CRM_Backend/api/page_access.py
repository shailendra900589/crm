"""Role-based CRM page access catalog and helpers."""

from django.contrib.auth import get_user_model

User = get_user_model()

# Field pages Admin can toggle for Manager / TL / BDM / Ops
FIELD_PAGE_CATALOG = [
    {"page_key": "dashboard", "label": "Dashboard / Workdesk", "href": "/dashboard", "description": "Role home with KPIs and forms"},
    {"page_key": "verification", "label": "Verification queue", "href": "/verification", "description": "Assign and complete document verification"},
    {"page_key": "leads", "label": "Leads", "href": "/leads", "description": "Lead list and merchant records"},
    {"page_key": "pipeline", "label": "Pipeline", "href": "/pipeline", "description": "Kanban pipeline board"},
    {"page_key": "duplicates", "label": "Duplicates", "href": "/duplicates", "description": "Duplicate lead review"},
    {"page_key": "follow-ups", "label": "Follow-ups", "href": "/follow-ups", "description": "Follow-up hub"},
    {"page_key": "alerts", "label": "Alerts", "href": "/alerts", "description": "Ops and document alerts"},
    {"page_key": "reports", "label": "Reports", "href": "/reports", "description": "Performance reports"},
    {"page_key": "targets", "label": "Targets", "href": "/targets", "description": "Sales targets"},
    {"page_key": "visits", "label": "Visits", "href": "/visits", "description": "Visit calendar"},
    {"page_key": "team", "label": "Teams", "href": "/team", "description": "Team roster and reporting"},
    {
        "page_key": "team-manage",
        "label": "Manage team members",
        "href": "/team-members",
        "description": "Add, edit and deactivate own team members, and set their targets",
    },
    {"page_key": "profile", "label": "Profile", "href": "/profile", "description": "Own profile (always on)", "locked": True},
]

FIELD_PAGE_KEYS = [p["page_key"] for p in FIELD_PAGE_CATALOG]
LOCKED_PAGE_KEYS = {p["page_key"] for p in FIELD_PAGE_CATALOG if p.get("locked")}

TEAM_MANAGE_PAGE = "team-manage"

# Pages without their own package module inherit entitlement from another module.
PAGE_MODULE_OVERRIDES = {TEAM_MANAGE_PAGE: "admin.users"}

DEFAULT_ROLE_PAGES = {
    # Team management is granted explicitly by the company Admin, never by default.
    User.Role.MANAGER: {k: k != TEAM_MANAGE_PAGE for k in FIELD_PAGE_KEYS},
    User.Role.TL: {k: k != TEAM_MANAGE_PAGE for k in FIELD_PAGE_KEYS},
    User.Role.OPS: {
        "dashboard": True,
        "verification": True,
        "leads": True,
        "pipeline": False,
        "duplicates": False,
        "follow-ups": False,
        "alerts": True,
        "reports": False,
        "targets": False,
        "visits": False,
        "team": False,
        "team-manage": False,
        "profile": True,
    },
    User.Role.BDM: {
        "dashboard": True,
        "verification": False,
        "leads": True,
        "pipeline": True,
        "duplicates": False,
        "follow-ups": True,
        "alerts": True,
        "reports": True,
        "targets": True,
        "visits": True,
        "team": False,
        "team-manage": False,
        "profile": True,
    },
}

ADMIN_PAGE_KEYS = [
    "targets",
    "admin",
    "admin.projects",
    "admin.users",
    "admin.forms",
    "admin.audit",
    "admin.permissions",
    "verification",
    "leads",
    "team",
    "reports",
    "profile",
]


def ensure_default_page_permissions():
    from .models import RolePagePermission

    created = 0
    for role, pages in DEFAULT_ROLE_PAGES.items():
        for page_key, enabled in pages.items():
            _, was_created = RolePagePermission.objects.get_or_create(
                role=role,
                page_key=page_key,
                defaults={"enabled": enabled},
            )
            if was_created:
                created += 1
    return created


def _org_module_set(user):
    """Modules Super Admin enabled for this company (empty → defaults)."""
    from .entitlements import org_enabled_modules

    org = getattr(user, "organization", None)
    return set(org_enabled_modules(org))


def _page_entitled(page_key, org_modules):
    return PAGE_MODULE_OVERRIDES.get(page_key, page_key) in org_modules


def allowed_pages_for_user(user):
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if user.role == User.Role.SUPERADMIN:
        return ["admin.organizations", "admin.packages", "profile"]

    org_modules = _org_module_set(user)

    if user.role == User.Role.ADMIN:
        pages = [k for k in ADMIN_PAGE_KEYS if k in org_modules]
        # Verification "Open lead" must land on /leads, not bounce to the org dashboard.
        for always in ("admin.permissions", "leads", "profile"):
            if always not in pages:
                pages.append(always)
        return pages

    org = getattr(user, "organization", None)
    org_role = getattr(user, "organization_role", None)
    if org is not None:
        from .org_roles import ensure_org_roles, pages_for_org_role

        ensure_org_roles(org)
        if org_role is None or getattr(org_role, "organization_id", None) != org.id:
            org_role = (
                org.roles.filter(is_active=True, is_system=True, base_role=user.role).first()
                or org.roles.filter(is_active=True, base_role=user.role).first()
            )
        if org_role is not None:
            enabled = [k for k in pages_for_org_role(org_role) if _page_entitled(k, org_modules)]
            if "profile" not in enabled:
                enabled.append("profile")
            return enabled

    ensure_default_page_permissions()
    from .models import RolePagePermission

    enabled = list(
        RolePagePermission.objects.filter(role=user.role, enabled=True).values_list("page_key", flat=True)
    )
    enabled = [k for k in enabled if _page_entitled(k, org_modules)]
    if "profile" not in enabled:
        enabled.append("profile")
    return enabled


def user_can_access_page(user, page_key: str) -> bool:
    if not page_key:
        return False
    if user.role == User.Role.SUPERADMIN:
        return page_key in ("admin.organizations", "admin.packages", "profile")
    return page_key in allowed_pages_for_user(user)


def page_permissions_matrix():
    """Admin UI payload: one row per page with Manager/TL/BDM/Ops toggles."""
    ensure_default_page_permissions()
    from .models import RolePagePermission

    roles = [User.Role.MANAGER, User.Role.TL, User.Role.BDM, User.Role.OPS]
    rows = RolePagePermission.objects.filter(role__in=roles)
    lookup = {(r.page_key, r.role): r.enabled for r in rows}

    pages = []
    for meta in FIELD_PAGE_CATALOG:
        key = meta["page_key"]
        pages.append(
            {
                "page_key": key,
                "label": meta["label"],
                "href": meta["href"],
                "description": meta.get("description", ""),
                "locked": bool(meta.get("locked")),
                "roles": {
                    role: lookup.get((key, role), DEFAULT_ROLE_PAGES.get(role, {}).get(key, False))
                    for role in roles
                },
            }
        )
    return pages
