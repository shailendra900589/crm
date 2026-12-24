"use client";

import { MonthlyTarget } from "./monthly-target";
import { Badge, Button, Card, Input } from "@/components/ui";
import { api, type CreateUserData, type CrmUser, type OrgRole, type UpdateUserData } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Crosshair, Eye, EyeOff, Mail, Pencil, Plus, Search, Shield, UserCog, UserPlus, Users } from "lucide-react";
import Link from "next/link";
import { createPortal } from "react-dom";
import { useEffect, useMemo, useRef, useState } from "react";

const ROLES: CrmUser["role"][] = ["Admin", "Manager", "TL", "BDM", "Ops"];
const ROLE_RANK: Record<string, number> = { Admin: 0, Manager: 1, TL: 2, BDM: 3, Ops: 3 };

/** Base roles a team manager may assign — mirrors permissions.team_assignable_roles. */
function teamAssignableRoles(actorRole?: string): CrmUser["role"][] {
  const rank = actorRole ? ROLE_RANK[actorRole] : undefined;
  if (rank == null) return [];
  return (["Manager", "TL", "BDM", "Ops"] as CrmUser["role"][]).filter(
    (r) => ROLE_RANK[r] > rank || (rank >= 3 && ROLE_RANK[r] >= 3),
  );
}

function isEmailAddress(value: string) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
}

function PasswordField({
  value,
  onChange,
  placeholder,
  autoComplete,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  autoComplete?: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <Input
        type={visible ? "text" : "password"}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        autoComplete={autoComplete}
        className="pr-11"
      />
      <button
        type="button"
        aria-label={visible ? "Hide password" : "Show password"}
        onClick={() => setVisible((v) => !v)}
        className="absolute right-1.5 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-lg text-slate-500 transition hover:bg-slate-100 hover:text-slate-800 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white"
      >
        {visible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
      </button>
    </div>
  );
}

const emptyCreate = (): CreateUserData => ({
  username: "",
  password: "",
  first_name: "",
  last_name: "",
  email: "",
  role: "BDM",
  mobile_number: "",
  reports_to: null,
  assigned_projects: [],
  organization_role: null,
});

/** Match a base hierarchy role to an org role id (system first, then any). */
function pickOrgRole(roles: OrgRole[], preferredBase = "BDM"): OrgRole | null {
  if (!roles.length) return null;
  return (
    roles.find((r) => r.is_system && r.base_role === preferredBase) ||
    roles.find((r) => r.base_role === preferredBase) ||
    roles.find((r) => r.is_system && r.base_role === "BDM") ||
    roles[0] ||
    null
  );
}

function roleSelectValue(
  role: string | undefined,
  organizationRoleId: number | null | undefined,
  roles: OrgRole[],
): string {
  if (role === "Admin") return "Admin";
  if (organizationRoleId != null && roles.some((r) => r.id === organizationRoleId)) {
    return `role:${organizationRoleId}`;
  }
  const match = pickOrgRole(roles, role || "BDM");
  if (match) return `role:${match.id}`;
  return `base:${role || "BDM"}`;
}
function pageOf<T>(items: T[], requested: number, go: (page: number) => void) {
  const pages = Math.max(1, Math.ceil(items.length / 10));
  const current = Math.min(requested, pages);
  const start = (current - 1) * 10;
  const button = "rounded-lg border border-slate-300 px-3 py-1.5 font-medium hover:bg-indigo-50 disabled:opacity-40 dark:border-slate-600 dark:hover:bg-slate-800";
  return {
    rows: items.slice(start, start + 10),
    footer: items.length > 10 && (
      <nav aria-label="User pages" className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 p-4 text-sm dark:border-slate-700">
        <span aria-live="polite">{start + 1}-{Math.min(start + 10, items.length)} of {items.length}</span>
        <div className="flex items-center gap-3">
          <button className={button} disabled={current === 1} onClick={() => go(current - 1)}>Previous</button>
          <span>{current} / {pages}</span>
          <button className={button} disabled={current === pages} onClick={() => go(current + 1)}>Next</button>
        </div>
      </nav>
    ),
  };
}

export function AdminUsersPage({ scope = "org" }: { scope?: "org" | "team" }) {
  const isTeam = scope === "team";
  const [summaryHost, setSummaryHost] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!isTeam) setSummaryHost(document.getElementById("user-directory-summary"));
  }, [isTeam]);
  const qc = useQueryClient();
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: api.me });
  const drawer = useRef<HTMLDialogElement>(null);
  const [page, setPage] = useState(1);
  const [inactivePage, setInactivePage] = useState(1);
  const [inactiveSearch, setInactiveSearch] = useState("");
  const [search, setSearch] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [modal, setModal] = useState<"create" | "edit" | null>(null);
  const [editing, setEditing] = useState<CrmUser | null>(null);
  const [createForm, setCreateForm] = useState<CreateUserData>(emptyCreate());
  const [editForm, setEditForm] = useState<UpdateUserData>({});
  const [error, setError] = useState("");
  const emailEdited = useRef(false);

  const { data: users = [], isLoading, isError: failed, refetch } = useQuery({
    queryKey: ["users", "all"],
    queryFn: () => api.users({ all: true }),
  });
  const { data: projects = [] } = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const {
    data: rolesPayload,
    refetch: refetchRoles,
    isFetching: rolesFetching,
    isError: rolesError,
  } = useQuery({
    queryKey: ["org-roles"],
    queryFn: () => api.orgRoles(),
    staleTime: 0,
    refetchOnMount: "always",
  });
  const orgRoles = useMemo(() => {
    const list = rolesPayload?.results || [];
    return list.filter((r) => r && r.is_active !== false);
  }, [rolesPayload]);

  // Super Admin must never appear in company Users UI; team mode lists only people below "me".
  const orgUsers = useMemo(
    () => users.filter((u) => u.role !== "SuperAdmin" && (!isTeam || u.id !== me?.id)),
    [users, isTeam, me?.id],
  );

  const assignableRoles = useMemo(
    () => (isTeam ? teamAssignableRoles(me?.role) : ROLES.filter((r) => r !== "Admin")),
    [isTeam, me?.role],
  );

  /** Who can appear in Reports To: hierarchy supervisors + anyone with a custom org role. */
  const reportToCandidates = useMemo(() => {
    if (isTeam) {
      // Team managers may only place people under themselves or someone already in their team.
      const team = orgUsers.filter((u) => u.is_active_user !== false);
      return me ? [me, ...team] : team;
    }
    const supervisorBases = new Set(["Admin", "Manager", "TL"]);
    const rank = (u: CrmUser) => {
      if (u.role === "Admin") return 0;
      if (u.role === "Manager") return 1;
      if (u.role === "TL") return 2;
      return 3;
    };
    return orgUsers
      .filter((u) => u.is_active_user !== false)
      .filter((u) => {
        if (supervisorBases.has(u.role)) return true;
        if (!u.organization_role_id) return false;
        const orgRole = orgRoles.find((r) => r.id === u.organization_role_id);
        if (!orgRole) {
          // Role name present from API — treat as assignable supervisor option
          return Boolean(u.organization_role_name);
        }
        if (supervisorBases.has(orgRole.base_role)) return true;
        // Custom roles (any base) so newly created role holders show for reporting
        return !orgRole.is_system;
      })
      .sort((a, b) => {
        const d = rank(a) - rank(b);
        if (d !== 0) return d;
        const an = `${a.first_name || ""} ${a.username}`.trim().toLowerCase();
        const bn = `${b.first_name || ""} ${b.username}`.trim().toLowerCase();
        return an.localeCompare(bn);
      });
  }, [orgUsers, orgRoles, isTeam, me]);

  const reportToLabel = (u: CrmUser) => {
    const name = [u.first_name, u.last_name].filter(Boolean).join(" ").trim() || u.username;
    const roleLabel = u.organization_role_name || u.role;
    return u.id === me?.id ? `You — ${name} (${roleLabel})` : `${name} (${roleLabel})`;
  };
  const canSetTargets = !!me?.allowed_pages?.includes("targets");

  const directory = useMemo(() => {
    const names = new Map(projects.map((p) => [p.id, p.name]));
    return orgUsers.map((u) => ({
      user: u,
      text: [u.first_name, u.last_name, u.username, u.email, u.role, u.organization_role_name,
        u.reports_to_name, u.mobile_number, u.mobile_number?.replace(/\D/g, ""),
        ...(u.assigned_project_ids || []).map((id) => names.get(id))].join(" ").toLowerCase(),
    }));
  }, [orgUsers, projects]);
  function matches(query: string, inactive: boolean) {
    const terms = query.trim().toLowerCase().replace(/^@/, "").split(/\s+/);
    return directory.filter(({ user, text }) =>
      (user.is_active_user === false) === inactive &&
      (inactive || !roleFilter || user.role === roleFilter) &&
      terms.every((word) => text.includes(word))
    ).map(({ user }) => user);
  }
  const filtered = matches(search, false);
  const active = pageOf(filtered, page, setPage);
  const inactive = pageOf(matches(inactiveSearch, true), inactivePage, setInactivePage);

  const stats = useMemo(() => ({
    total: orgUsers.length,
    active: orgUsers.filter((u) => u.is_active_user !== false).length,
    managers: orgUsers.filter((u) => u.role === "Manager").length,
    bdms: orgUsers.filter((u) => u.role === "BDM").length,
  }), [orgUsers]);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["users"] });
    qc.invalidateQueries({ queryKey: ["admin-dashboard"] });
    qc.invalidateQueries({ queryKey: ["admin-managers"] });
  };

  const create = useMutation({
    mutationFn: () => api.createUser(createForm),
    onSuccess: () => {
      invalidate();
      setModal(null);
      setCreateForm(emptyCreate());
      setError("");
    },
    onError: (e: Error) => setError(e.message || "Failed to create user"),
  });

  const update = useMutation({
    mutationFn: () => {
      const payload: UpdateUserData = { ...editForm };
      if (!payload.password) delete payload.password;
      return api.updateUser(editing!.id, payload);
    },
    onSuccess: () => {
      invalidate();
      setModal(null);
      setEditing(null);
      setError("");
    },
    onError: (e: Error) => setError(e.message || "Failed to update user"),
  });

  const deactivate = useMutation({
    mutationFn: (id: number) => api.deactivateUser(id),
    onSuccess: invalidate,
  });

  const manage = useMutation({
    mutationFn: async ({ id, remove }: { id: number; remove: boolean }) => {
      if (remove) await api.archiveUser(id);
      else await api.updateUser(id, { is_active_user: true });
    },
    onSuccess: invalidate,
  });

  const openCreate = () => {
    emailEdited.current = false;
    const match = pickOrgRole(orgRoles, "BDM");
    setCreateForm({
      ...emptyCreate(),
      organization_role: match?.id ?? null,
      role: (match?.base_role as CrmUser["role"]) || assignableRoles[0] || "BDM",
      reports_to: isTeam ? me?.id ?? null : null,
    });
    setError("");
    setModal("create");
    void refetchRoles().then((res) => {
      const list = (res.data?.results || []).filter((r) => r && r.is_active !== false);
      const next = pickOrgRole(list, "BDM");
      if (!next) return;
      setCreateForm((prev) => {
        if (prev.role === "Admin") return prev;
        if (prev.organization_role != null && list.some((r) => r.id === prev.organization_role)) {
          return prev;
        }
        return {
          ...prev,
          organization_role: next.id,
          role: (next.base_role as CrmUser["role"]) || prev.role,
        };
      });
    });
  };

  const openEdit = (u: CrmUser) => {
    let orgRoleId = u.organization_role_id ?? null;
    if (orgRoleId == null && u.role !== "Admin") {
      orgRoleId = pickOrgRole(orgRoles, u.role)?.id ?? null;
    }
    setEditing(u);
    setEditForm({
      first_name: u.first_name || "",
      last_name: u.last_name || "",
      email: u.email || "",
      role: u.role,
      mobile_number: u.mobile_number || "",
      reports_to: u.reports_to ?? null,
      assigned_projects: u.assigned_project_ids || [],
      is_active_user: u.is_active_user !== false,
      organization_role: orgRoleId,
      password: "",
    });
    setError("");
    setModal("edit");
    void refetchRoles();
  };

  const projectName = (id: number) => projects.find((p) => p.id === id)?.name || `#${id}`;

  return (
    <div className="w-full min-w-0 space-y-5">
      {isTeam ? (
      <section className="rounded-xl border border-indigo-100 bg-gradient-to-br from-indigo-50 via-white to-white p-4 shadow-sm dark:border-slate-700 dark:from-slate-900 dark:via-slate-900 dark:to-slate-950 sm:p-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-start gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-100 shadow-sm dark:bg-indigo-500/20">
              <UserCog className="h-5 w-5 text-indigo-600 dark:text-indigo-300" />
            </div>
            <div>
              <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
                My team members
              </h2>
              <p className="mt-1 max-w-xl text-sm text-slate-500 dark:text-slate-400">
                Add, update and deactivate people in your reporting line. Everyone you add reports to you or someone in your team.
              </p>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="Team size" value={stats.total} />
            <Stat label="Active" value={stats.active} accent="text-emerald-600" />
            <Stat label="TLs" value={orgUsers.filter((u) => u.role === "TL").length} />
            <Stat label="BDMs" value={stats.bdms} accent="text-indigo-600" />
          </div>
        </div>
      </section>
      ) : summaryHost && createPortal(
        <dl aria-label="User statistics" className="grid grid-cols-4 divide-x divide-slate-700 rounded-xl border border-slate-700 bg-slate-900 py-1.5 lg:w-[320px] xl:w-[376px]">
          {[
            { label: "Total", value: stats.total, color: "text-white" },
            { label: "Active", value: stats.active, color: "text-emerald-400" },
            { label: "Managers", value: stats.managers, color: "text-white" },
            { label: "BDMs", value: stats.bdms, color: "text-indigo-300" },
          ].map(({ label, value, color }) => (
            <div key={label} className="flex flex-col-reverse items-center gap-0.5">
              <dt className="text-[10px] font-medium leading-3 text-slate-300">{label}</dt>
              <dd className={cn("text-base font-bold leading-5 tabular-nums", color)}>{isLoading || failed ? "–" : value}</dd>
            </div>
          ))}
        </dl>, summaryHost
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <Input
              value={search}
              type="search" aria-label="Search active users" onChange={(e) => { setPage(1); setSearch(e.target.value); }}
              placeholder="Name, phone, email or project"
              className="w-72 max-w-full pl-9"
            />
          </div>
          <select
            value={roleFilter}
            aria-label="Filter by role" onChange={(e) => { setPage(1); setRoleFilter(e.target.value); }}
            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
          >
            <option value="">All Roles</option>
            {(isTeam ? assignableRoles : ROLES).map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </div>
        <div className="flex flex-wrap gap-2">
          {isTeam && canSetTargets && (
            <Link
              href="/targets"
              className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-200"
            >
              <Crosshair className="h-4 w-4" />
              Set targets
            </Link>
          )}
          <button className="rounded-xl border border-slate-300 px-3 py-2 text-sm font-medium dark:border-slate-600"
            onClick={() => { setInactiveSearch(""); setInactivePage(1); manage.reset(); drawer.current?.showModal(); }}>
            Deactivated ({stats.total - stats.active})
          </button>
          <Button className="gap-2 bg-indigo-600 hover:bg-indigo-700" onClick={openCreate}>
            <UserPlus className="h-4 w-4" />
            {isTeam ? "Add member" : "Add User"}
          </Button>
        </div>
      </div>

      {deactivate.error && <p role="alert" className="text-rose-500">{deactivate.error.message}</p>}
      <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase text-slate-500">
            <tr>
              <th className="px-5 py-3">User</th>
              <th className="px-5 py-3">Role</th>
              <th className="px-5 py-3">Reports To</th>
              <th className="px-5 py-3">Projects</th>
              <th className="px-5 py-3">Status</th>
              <th className="px-5 py-3">Actions</th>
            </tr>
          </thead>
          <tbody>
            {failed ? (
              <tr><td colSpan={6} className="p-6 text-center">Could not load users. <button className="underline" onClick={() => refetch()}>Retry</button></td></tr>
            ) : isLoading ? (
              <tr><td colSpan={6} className="px-5 py-8 text-center text-slate-400">Loading...</td></tr>
            ) : !filtered.length ? (
              <tr>
                <td colSpan={6} className="px-5 py-8 text-center text-slate-400">
                  {isTeam && !orgUsers.length ? "No one reports to you yet — use Add member to build your team." : "No users found"}
                </td>
              </tr>
            ) : active.rows.map((u) => (
              <tr key={u.id} className="border-t border-slate-100 hover:bg-slate-50/50">
                <td className="px-5 py-3">
                  <p className="font-semibold text-slate-900">{[u.first_name, u.last_name].filter(Boolean).join(" ") || u.username}</p>
                  <p className="text-xs text-slate-500">@{u.username}{u.mobile_number ? ` · ${u.mobile_number}` : ""}</p>
                </td>
                <td className="px-5 py-3">
                  <RoleBadge role={u.role} />
                  {u.organization_role_name && u.organization_role_name !== u.role && (
                    <p className="mt-0.5 text-[10px] text-slate-400">{u.organization_role_name}</p>
                  )}
                </td>
                <td className="px-5 py-3 text-slate-600">{u.reports_to_name || "—"}</td>
                <td className="px-5 py-3">
                  <div className="flex flex-wrap gap-1">
                    {(u.assigned_project_ids || []).slice(0, 3).map((id) => (
                      <span key={id} className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                        {projectName(id)}
                      </span>
                    ))}
                    {(u.assigned_project_ids || []).length > 3 && (
                      <span className="text-[10px] text-slate-400">+{(u.assigned_project_ids || []).length - 3}</span>
                    )}
                    {!(u.assigned_project_ids || []).length && <span className="text-slate-400">—</span>}
                  </div>
                </td>
                <td className="px-5 py-3">
                  <Badge
                    status={u.is_active_user === false ? "rejected" : "approved"}
                    label={u.is_active_user === false ? "Inactive" : "Active"}
                  />
                </td>
                <td className="px-5 py-3">
                  <div className="flex gap-2">
                    {(me?.role === "Admin" || me?.allowed_pages?.includes("team-manage")) &&
                      <MonthlyTarget id={u.id} name={[u.first_name, u.last_name].filter(Boolean).join(" ") || u.username} />}
                    <button type="button" onClick={() => openEdit(u)} className="rounded-lg p-1.5 hover:bg-slate-100">
                      <Pencil className="h-4 w-4 text-slate-500" />
                    </button>
                    {u.role !== "Admin" && u.id !== me?.id && (
                      <button
                        type="button"
                        disabled={deactivate.isPending} onClick={() => confirm(`Deactivate ${u.username}?`) && deactivate.mutate(u.id)}
                        className="rounded-lg px-2 py-1 text-xs font-medium text-rose-600 hover:bg-rose-50"
                      >
                        Deactivate
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {active.footer}
      </div>

      <dialog ref={drawer} aria-labelledby="disabled-heading"
        className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-full max-w-lg overflow-y-auto bg-white text-slate-900 shadow-2xl backdrop:bg-slate-950/50 dark:bg-slate-900 dark:text-white">
        <div className="sticky top-0 z-10 space-y-3 border-b bg-white p-5 dark:border-slate-700 dark:bg-slate-900">
          <div className="flex items-center justify-between">
            <h2 id="disabled-heading" className="text-lg font-semibold">Deactivated accounts ({stats.total - stats.active})</h2>
            <button className="rounded-lg border px-3 py-1 text-sm" onClick={() => drawer.current?.close()}>Close</button>
          </div>
          <p className="text-sm text-slate-500 dark:text-slate-300">Login is disabled. {me?.role === "Admin" && "Deleting from this panel keeps all submissions and submitter details."}</p>
          <Input type="search" aria-label="Search deactivated accounts" placeholder="Search deactivated accounts" value={inactiveSearch}
            onChange={(e) => { setInactivePage(1); setInactiveSearch(e.target.value); }} />
          {manage.error && <p role="alert" className="text-sm text-rose-500">{manage.error.message}</p>}
        </div>
        {!inactive.rows.length && <p className="p-6 text-center text-sm">No matching deactivated accounts</p>}
        {inactive.rows.map((u) => (
          <div key={u.id} className="space-y-2 border-b p-5 dark:border-slate-700">
            <div className="flex items-center justify-between gap-2"><strong className="break-all">{[u.first_name,u.last_name].filter(Boolean).join(" ") || u.username}</strong><RoleBadge role={u.role} /></div>
            <p className="break-all text-xs text-slate-500 dark:text-slate-300">@{u.username} {u.mobile_number}</p>
            {u.role !== "Admin" && <div className="flex gap-3 text-sm font-medium">
              <button className="rounded-lg bg-emerald-700 px-3 py-2 text-white" disabled={manage.isPending}
                onClick={() => confirm(`Restore login for ${u.username}?`) && manage.mutate({id:u.id, remove:false})}>Activate</button>
              {me?.role === "Admin" && <button className="rounded-lg px-3 py-2 text-rose-600 dark:text-rose-400" disabled={manage.isPending}
                onClick={() => confirm(`Remove ${u.username} from the directory? You cannot restore login from this panel afterward. All CRM records and attribution will remain.`) && manage.mutate({id:u.id, remove:true})}>Delete from panel</button>}
            </div>}
          </div>
        ))}
        {inactive.footer}
      </dialog>

      {modal === "create" && (
        <UserModal
          title={isTeam ? "Add team member" : "Add User"}
          error={error}
          onClose={() => setModal(null)}
          onSave={() => create.mutate()}
          saving={create.isPending}
          disabled={!createForm.username || !createForm.password}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Username *">
              <Input
                value={createForm.username}
                placeholder="name or candidate email"
                autoComplete="off"
                onChange={(e) => {
                  const username = e.target.value;
                  setCreateForm((prev) => {
                    const next = { ...prev, username };
                    if (!emailEdited.current) {
                      next.email = isEmailAddress(username) ? username.trim() : "";
                    }
                    return next;
                  });
                }}
              />
            </Field>
            <Field label="Password *">
              <PasswordField
                value={createForm.password}
                placeholder="Set a password"
                autoComplete="new-password"
                onChange={(password) => setCreateForm((prev) => ({ ...prev, password }))}
              />
            </Field>
            <Field label="First Name">
              <Input value={createForm.first_name} onChange={(e) => setCreateForm({ ...createForm, first_name: e.target.value })} />
            </Field>
            <Field label="Last Name">
              <Input value={createForm.last_name} onChange={(e) => setCreateForm({ ...createForm, last_name: e.target.value })} />
            </Field>
            <Field label="Email">
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <Input
                  type="email"
                  value={createForm.email}
                  placeholder="candidate@company.com"
                  autoComplete="off"
                  className="pl-9"
                  onChange={(e) => {
                    emailEdited.current = true;
                    setCreateForm((prev) => ({ ...prev, email: e.target.value }));
                  }}
                />
              </div>
              {!emailEdited.current && isEmailAddress(createForm.username) && createForm.email ? (
                <p className="mt-1 text-[11px] text-slate-400">Filled from the username email.</p>
              ) : null}
            </Field>
            <Field label="Mobile">
              <Input value={createForm.mobile_number} onChange={(e) => setCreateForm({ ...createForm, mobile_number: e.target.value })} />
            </Field>
            <Field label="Role">
              <select
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
                value={roleSelectValue(createForm.role, createForm.organization_role, orgRoles)}
                onChange={(e) => {
                  const v = e.target.value;
                  if (v === "Admin") {
                    setCreateForm({ ...createForm, role: "Admin", organization_role: null });
                    return;
                  }
                  if (v.startsWith("role:")) {
                    const id = Number(v.slice(5));
                    const r = orgRoles.find((x) => x.id === id);
                    setCreateForm({
                      ...createForm,
                      organization_role: id,
                      role: (r?.base_role as CrmUser["role"]) || "BDM",
                    });
                    return;
                  }
                  const base = v.replace("base:", "") as CrmUser["role"];
                  const match = pickOrgRole(orgRoles, base);
                  setCreateForm({
                    ...createForm,
                    role: base,
                    organization_role: match?.id ?? null,
                  });
                }}
              >
                {!isTeam && <option value="Admin">Admin</option>}
                {orgRoles.map((r) => (
                  <option key={r.id} value={`role:${r.id}`}>
                    {r.name} ({r.base_role}){r.is_system ? "" : " · custom"}
                  </option>
                ))}
                {!orgRoles.length &&
                  assignableRoles.map((r) => (
                    <option key={r} value={`base:${r}`}>
                      {r}
                    </option>
                  ))}
              </select>
              {rolesError ? (
                <p className="mt-1 text-[11px] text-rose-400">
                  Could not load roles.{" "}
                  <button type="button" className="underline" onClick={() => void refetchRoles()}>
                    Retry
                  </button>
                </p>
              ) : rolesFetching && !orgRoles.length ? (
                <p className="mt-1 text-[11px] text-slate-400">Loading roles…</p>
              ) : (
                <p className="mt-1 text-[11px] text-slate-400">
                  {isTeam
                    ? "Only roles below yours that your Admin allows are listed."
                    : "Create custom roles under Admin → Roles — they appear here automatically."}
                </p>
              )}
            </Field>
            <Field label="Reports To">
              <select
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
                value={createForm.reports_to ?? ""}
                onChange={(e) => setCreateForm({ ...createForm, reports_to: e.target.value ? Number(e.target.value) : null })}
              >
                {!isTeam && <option value="">None</option>}
                {reportToCandidates.map((m) => (
                  <option key={m.id} value={m.id}>{reportToLabel(m)}</option>
                ))}
              </select>
              <p className="mt-1 text-[11px] text-slate-400">
                {isTeam
                  ? "Members report to you or to someone already in your team."
                  : "Admins, Managers, TLs, and users with custom roles appear here."}
              </p>
            </Field>
          </div>
          <Field label="Assigned Projects">
            <ProjectChecks
              projects={projects}
              selected={createForm.assigned_projects || []}
              onChange={(ids) => setCreateForm({ ...createForm, assigned_projects: ids })}
            />
          </Field>
        </UserModal>
      )}

      {modal === "edit" && editing && (
        <UserModal
          title={`Edit ${editing.username}`}
          error={error}
          onClose={() => setModal(null)}
          onSave={() => update.mutate()}
          saving={update.isPending}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="First Name">
              <Input value={editForm.first_name || ""} onChange={(e) => setEditForm({ ...editForm, first_name: e.target.value })} />
            </Field>
            <Field label="Last Name">
              <Input value={editForm.last_name || ""} onChange={(e) => setEditForm({ ...editForm, last_name: e.target.value })} />
            </Field>
            <Field label="Email">
              <Input value={editForm.email || ""} onChange={(e) => setEditForm({ ...editForm, email: e.target.value })} />
            </Field>
            <Field label="Mobile">
              <Input value={editForm.mobile_number || ""} onChange={(e) => setEditForm({ ...editForm, mobile_number: e.target.value })} />
            </Field>
            <Field label="Role">
              <select
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm disabled:bg-slate-50 disabled:text-slate-500 dark:border-slate-700 dark:bg-slate-900"
                value={
                  editing?.role === "Admin"
                    ? "Admin"
                    : roleSelectValue(editForm.role || editing?.role, editForm.organization_role, orgRoles)
                }
                disabled={editing?.role === "Admin"}
                onChange={(e) => {
                  const v = e.target.value;
                  if (v === "Admin") {
                    setEditForm({ ...editForm, role: "Admin", organization_role: null });
                    return;
                  }
                  if (v.startsWith("role:")) {
                    const id = Number(v.slice(5));
                    const r = orgRoles.find((x) => x.id === id);
                    setEditForm({
                      ...editForm,
                      organization_role: id,
                      role: (r?.base_role as CrmUser["role"]) || "BDM",
                    });
                    return;
                  }
                  const base = v.replace("base:", "") as CrmUser["role"];
                  const match = pickOrgRole(orgRoles, base);
                  setEditForm({
                    ...editForm,
                    role: base,
                    organization_role: match?.id ?? null,
                  });
                }}
              >
                {(!isTeam || editing?.role === "Admin") && <option value="Admin">Admin</option>}
                {orgRoles.map((r) => (
                  <option key={r.id} value={`role:${r.id}`}>
                    {r.name} ({r.base_role}){r.is_system ? "" : " · custom"}
                  </option>
                ))}
                {!orgRoles.length &&
                  assignableRoles.map((r) => (
                    <option key={r} value={`base:${r}`}>
                      {r}
                    </option>
                  ))}
              </select>
              {editing?.role === "Admin" ? (
                <p className="mt-1 text-[11px] text-slate-400">Admin role can only be changed by Super Admin.</p>
              ) : rolesError ? (
                <p className="mt-1 text-[11px] text-rose-400">
                  Could not load roles.{" "}
                  <button type="button" className="underline" onClick={() => void refetchRoles()}>
                    Retry
                  </button>
                </p>
              ) : (
                <p className="mt-1 text-[11px] text-slate-400">
                  {isTeam ? "Only roles below yours that your Admin allows are listed." : "Custom roles are managed under Admin → Roles."}
                </p>
              )}
            </Field>
            <Field label="Reports To">
              <select
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
                value={editForm.reports_to ?? ""}
                onChange={(e) => setEditForm({ ...editForm, reports_to: e.target.value ? Number(e.target.value) : null })}
              >
                {!isTeam && <option value="">None</option>}
                {reportToCandidates.filter((m) => m.id !== editing.id).map((m) => (
                  <option key={m.id} value={m.id}>{reportToLabel(m)}</option>
                ))}
              </select>
              <p className="mt-1 text-[11px] text-slate-400">
                {isTeam
                  ? "Members report to you or to someone already in your team."
                  : "Admins, Managers, TLs, and users with custom roles appear here."}
              </p>
            </Field>
            <Field label="New Password (optional)">
              <PasswordField
                value={editForm.password || ""}
                placeholder="Leave blank to keep"
                autoComplete="new-password"
                onChange={(password) => setEditForm({ ...editForm, password })}
              />
            </Field>
            <Field label="Status">
              {editing?.role === "Admin" ? (
                <p className="flex h-11 items-center text-sm text-slate-500">
                  Active — only Super Admin can deactivate Admin
                </p>
              ) : (
                <label className="flex h-11 items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={editForm.is_active_user !== false}
                    onChange={(e) => setEditForm({ ...editForm, is_active_user: e.target.checked })}
                  />
                  Active user
                </label>
              )}
            </Field>
          </div>
          <Field label="Assigned Projects">
            <ProjectChecks
              projects={projects}
              selected={editForm.assigned_projects || []}
              onChange={(ids) => setEditForm({ ...editForm, assigned_projects: ids })}
            />
          </Field>
        </UserModal>
      )}
    </div>
  );
}

function UserModal({
  title, children, onClose, onSave, saving, disabled, error,
}: {
  title: string;
  children: React.ReactNode;
  onClose: () => void;
  onSave: () => void;
  saving?: boolean;
  disabled?: boolean;
  error?: string;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-sm">
      <Card className="max-h-[90vh] w-full max-w-2xl overflow-y-auto">
        <div className="mb-4 flex items-center gap-2">
          <Plus className="h-5 w-5 text-indigo-600" />
          <h3 className="text-lg font-bold text-slate-900">{title}</h3>
        </div>
        <div className="space-y-4">{children}</div>
        {error && <p className="mt-3 text-sm text-rose-600">{error}</p>}
        <div className="mt-5 flex gap-2">
          <Button className="bg-indigo-600 hover:bg-indigo-700" onClick={onSave} disabled={saving || disabled}>
            {saving ? "Saving..." : "Save"}
          </Button>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
        </div>
      </Card>
    </div>
  );
}

function ProjectChecks({
  projects,
  selected,
  onChange,
}: {
  projects: { id: number; name: string; is_active: boolean }[];
  selected: number[];
  onChange: (ids: number[]) => void;
}) {
  return (
    <div className="grid max-h-40 gap-2 overflow-y-auto rounded-xl border border-slate-200 p-3 sm:grid-cols-2">
      {projects.filter((p) => p.is_active).map((p) => {
        const checked = selected.includes(p.id);
        return (
          <label key={p.id} className="flex cursor-pointer items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={checked}
              onChange={(e) =>
                onChange(e.target.checked ? [...selected, p.id] : selected.filter((id) => id !== p.id))
              }
            />
            {p.name}
          </label>
        );
      })}
      {!projects.length && <p className="text-xs text-slate-400">No projects yet</p>}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="mb-1 block text-sm font-medium text-slate-600">{label}</label>
      {children}
    </div>
  );
}

function Stat({ label, value, accent }: { label: string; value: number; accent?: string }) {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white px-4 py-3 text-center shadow-sm">
      <p className={cn("text-xl font-bold", accent || "text-slate-900")}>{value}</p>
      <p className="mt-0.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">{label}</p>
    </div>
  );
}

function RoleBadge({ role }: { role: string }) {
  const colors: Record<string, string> = {
    Admin: "bg-violet-100 text-violet-700",
    Manager: "bg-indigo-100 text-indigo-700",
    TL: "bg-blue-100 text-blue-700",
    BDM: "bg-slate-100 text-slate-700",
    Ops: "bg-cyan-100 text-cyan-800",
    SuperAdmin: "bg-violet-100 text-violet-800",
  };
  return (
    <span className={cn("inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold", colors[role] || "bg-slate-100")}>
      {role === "Admin" ? <Shield className="h-3 w-3" /> : role === "Manager" ? <UserCog className="h-3 w-3" /> : <Users className="h-3 w-3" />}
      {role}
    </span>
  );
}
