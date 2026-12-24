/**
 * API / WS base URLs.
 * - Local dev: http://127.0.0.1:8000
 * - Production (Docker/nginx): NEXT_PUBLIC_API_URL=same-origin → browser calls /api on crm.trackbook.co
 */
function resolveApiBase(): string {
  const raw = (process.env.NEXT_PUBLIC_API_URL || "").trim();
  if (raw === "same-origin" || raw === "/") return "";
  if (raw) return raw.replace(/\/$/, "");
  // Safety: never call the user's localhost when the app is opened on a real host
  if (typeof window !== "undefined") {
    const h = window.location.hostname;
    if (h && h !== "localhost" && h !== "127.0.0.1") return "";
  }
  return "http://127.0.0.1:8000";
}

const API = resolveApiBase();

export function getWsUrl(): string {
  const raw = (process.env.NEXT_PUBLIC_WS_URL || "").trim();
  if (raw && raw !== "same-origin") return raw.replace(/\/$/, "");
  if (typeof window !== "undefined") {
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    // same-origin or empty → use current host (crm.trackbook.co)
    if (!raw || raw === "same-origin" || API === "") {
      return `${proto}://${window.location.host}`;
    }
  }
  if (API === "") return "";
  return "ws://127.0.0.1:8000";
}


type Tokens = { access: string; refresh: string; role?: string; username?: string; user?: CrmUser };

function getToken() {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("access");
}

function getRefresh() {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("refresh");
}

export const PROJECT_CHANGE_EVENT = "crm-project-change";

export function getProjectId() {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("project");
}

export function setProjectId(id: string) {
  if (!id) return;
  const prev = typeof window !== "undefined" ? localStorage.getItem("project") : null;
  localStorage.setItem("project", id);
  if (typeof window !== "undefined" && prev !== id) {
    window.dispatchEvent(new CustomEvent(PROJECT_CHANGE_EVENT, { detail: { id } }));
  }
}

/** Subscribe to global project switches (header, filters, search, etc.). */
export function onProjectChange(handler: (id: string) => void) {
  if (typeof window === "undefined") return () => undefined;
  const listener = (e: Event) => {
    const id = (e as CustomEvent<{ id: string }>).detail?.id;
    if (id) handler(id);
  };
  window.addEventListener(PROJECT_CHANGE_EVENT, listener);
  return () => window.removeEventListener(PROJECT_CHANGE_EVENT, listener);
}

export function mediaUrl(path: string | null | undefined) {
  if (!path) return null;
  if (path.startsWith("http")) return path;
  return `${API}${path.startsWith("/") ? "" : "/"}${path}`;
}

export function fileUrl(path?: string | null, url?: string | null) {
  return mediaUrl(url || path || null);
}

function buildQuery(params: Record<string, string | undefined> = {}) {
  const sp = new URLSearchParams();
  // Auto-inject shell project only when caller omitted the key entirely.
  // Explicit project: "" means "all projects" (Admin). Non-admin UIs must always pass a real id.
  if (!("project" in params)) {
    const pid = getProjectId();
    if (pid) sp.set("project", pid);
  } else if (params.project) {
    sp.set("project", String(params.project));
  }
  Object.entries(params).forEach(([k, v]) => {
    if (k === "project") return;
    if (v) sp.set(k, v);
  });
  const s = sp.toString();
  return s ? `?${s}` : "";
}

function buildAdminQuery(filters?: AdminFilters) {
  const sp = new URLSearchParams();
  if (filters) {
    Object.entries(filters).forEach(([k, v]) => { if (v) sp.set(k, v); });
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

async function refreshToken(): Promise<boolean> {
  const refresh = getRefresh();
  if (!refresh) return false;
  try {
    const res = await fetch(`${API}/api/auth/refresh/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh }),
    });
    if (!res.ok) return false;
    const data = await res.json();
    localStorage.setItem("access", data.access);
    return true;
  } catch {
    return false;
  }
}

function formatApiError(err: unknown): string {
  if (!err || typeof err !== "object") return "";
  const parts: string[] = [];
  const push = (value: unknown, key?: string) => {
    if (value == null || value === "") return;
    if (typeof value === "string") {
      const label = key && key !== "detail" && key !== "message" && key !== "non_field_errors" ? `${key}: ` : "";
      parts.push(`${label}${value}`);
      return;
    }
    if (Array.isArray(value)) {
      const text = value
        .map((item) => {
          if (typeof item === "string") return item;
          if (item && typeof item === "object" && "message" in item) return String((item as { message?: string }).message || "");
          return "";
        })
        .filter(Boolean)
        .join(", ");
      if (!text) return;
      const label = key && key !== "detail" && key !== "non_field_errors" ? `${key}: ` : "";
      parts.push(`${label}${text}`);
      return;
    }
    if (typeof value === "object") {
      for (const [childKey, child] of Object.entries(value as Record<string, unknown>)) {
        push(child, childKey);
      }
    }
  };
  const body = err as Record<string, unknown>;
  if (body.detail != null) push(body.detail, "detail");
  else {
    for (const [key, value] of Object.entries(body)) {
      if (key === "message") continue;
      push(value, key);
    }
  }
  if (!parts.length && typeof body.message === "string") parts.push(body.message);
  return parts.join(" · ");
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  retry = true,
  opts: { skipAuth?: boolean; blob?: boolean } = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  const token = getToken();
  // Public endpoints must not send stale JWTs — SimpleJWT rejects invalid Bearer tokens
  // even on AllowAny views ("Given token not valid for any token type").
  if (!opts.skipAuth && token) headers.set("Authorization", `Bearer ${token}`);
  if (!(options.body instanceof FormData)) headers.set("Content-Type", "application/json");

  const res = await fetch(`${API}${path}`, { ...options, headers });
  if (res.status === 401 && retry && !opts.skipAuth) {
    const ok = await refreshToken();
    if (ok) return request<T>(path, options, false, opts);
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(formatApiError(err) || "Request failed");
  }
  if (opts.blob) {
    if (!res.headers.get("content-type")?.startsWith("image/")) throw new Error("Invalid image response");
    return (await res.blob()) as T;
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

async function requestList<T>(path: string): Promise<T[]> {
  const data = await request<T[] | Paginated<T>>(path);
  return Array.isArray(data) ? data : data.results;
}

function appendGeoToFormData(
  form: FormData,
  geo?: Partial<GeoLocationPayload> & { capture_mode?: "camera" | "file"; already_stamped?: boolean },
) {
  if (!geo) return;
  if (geo.capture_mode) form.append("capture_mode", geo.capture_mode);
  if (typeof geo.latitude === "number") form.append("latitude", String(geo.latitude));
  if (typeof geo.longitude === "number") form.append("longitude", String(geo.longitude));
  if (typeof geo.accuracy === "number") form.append("location_accuracy", String(geo.accuracy));
  if (geo.address) form.append("location_address", geo.address);
  if (geo.city) form.append("location_city", geo.city);
  if (geo.state) form.append("location_state", geo.state);
  if (geo.source) form.append("location_source", geo.source);
  if (geo.captured_at) form.append("captured_at", geo.captured_at);
  if (geo.already_stamped) form.append("already_stamped", "1");
}

export const api = {
  login: async (username: string, password: string) => {
    const res = await fetch(`${API}/api/auth/login/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: username.trim(), password }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      const detail = err.detail;
      const msg =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((d: { message?: string } | string) => (typeof d === "string" ? d : d.message || "")).filter(Boolean).join(", ")
            : "Invalid username or password";
      throw new Error(msg || "Invalid username or password");
    }
    return res.json() as Promise<Tokens>;
  },

  forgotPassword: async (identifier: string) => {
    const res = await fetch(`${API}/api/auth/forgot-password/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ identifier: identifier.trim() }),
    });
    const data = (await res.json().catch(() => ({}))) as { detail?: string; email_hint?: string };
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not send OTP");
    return data;
  },

  resetPassword: async (data: {
    identifier: string;
    otp: string;
    new_password: string;
    confirm_password: string;
  }) => {
    const res = await fetch(`${API}/api/auth/reset-password/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        identifier: data.identifier.trim(),
        otp: data.otp.trim(),
        new_password: data.new_password,
        confirm_password: data.confirm_password,
      }),
    });
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Password reset failed");
    return body;
  },

  /** Exchange Trackbook HRMS SSO ticket for CRM JWT (iframe / mobile embed). */
  loginWithTrackbookSso: async (ticket: string) => {
    const res = await fetch(`${API}/api/auth/hrms-sso/`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        "X-Trackbook-SSO": ticket,
      },
      body: JSON.stringify({ ticket, trackbook_sso: ticket }),
    });
    const data = (await res.json().catch(() => ({}))) as Tokens & {
      detail?: string;
      login_mode?: string;
    };
    if (!res.ok) {
      throw new Error(
        typeof data.detail === "string" ? data.detail : "Trackbook SSO login failed",
      );
    }
    if (data?.access && data?.refresh) saveTokens(data);
    return data;
  },

  me: () => request<CrmUser>("/api/me/"),
  updateMe: (data: { first_name?: string; last_name?: string; email?: string; mobile_number?: string }) =>
    request<CrmUser>("/api/me/", { method: "PATCH", body: JSON.stringify(data) }),
  changePassword: (data: { current_password: string; new_password: string; confirm_password: string }) =>
    request<{ detail: string }>("/api/me/password/", { method: "POST", body: JSON.stringify(data) }),
  search: (q: string) => request<GlobalSearchResult>(`/api/search/?q=${encodeURIComponent(q)}`),
  projects: () => request<Project[]>("/api/projects/"),
  project: (id: number) => request<Project>(`/api/projects/${id}/`),
  createProject: (data: Partial<Project>) =>
    request<Project>("/api/projects/", { method: "POST", body: JSON.stringify(data) }),
  updateProject: (id: number, data: Partial<Project>) =>
    request<Project>(`/api/projects/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteProject: (id: number) => request<void>(`/api/projects/${id}/`, { method: "DELETE" }),

  products: (projectId?: number) =>
    request<ProductItem[]>(`/api/products/${buildQuery({ project: projectId ? String(projectId) : undefined })}`),
  createProduct: (data: { project: number; name: string; description?: string; is_active?: boolean }) =>
    request<ProductItem>("/api/products/", { method: "POST", body: JSON.stringify(data) }),
  updateProduct: (id: number, data: Partial<ProductItem>) =>
    request<ProductItem>(`/api/products/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteProduct: (id: number) => request<void>(`/api/products/${id}/`, { method: "DELETE" }),
  merchants: (projectId?: number) =>
    requestList<MerchantItem>(`/api/merchants/${buildQuery({ project: projectId ? String(projectId) : undefined })}`),

  customForm: (projectId: number) => request<CustomForm>(`/api/projects/${projectId}/custom-form/`),
  saveCustomForm: (projectId: number, data: Partial<CustomForm>) =>
    request<CustomForm>(`/api/projects/${projectId}/custom-form/`, { method: "PUT", body: JSON.stringify(data) }),

  registerOrganization: (data: Record<string, unknown>) =>
    request<{ detail: string; organization: Organization; documents_uploaded?: number }>(
      `/api/public/register-organization/`,
      { method: "POST", body: JSON.stringify(data) },
      true,
      { skipAuth: true },
    ),
  registerOrganizationForm: (form: FormData) =>
    request<{ detail: string; organization: Organization; documents_uploaded?: number }>(
      `/api/public/register-organization/`,
      { method: "POST", body: form },
      true,
      { skipAuth: true },
    ),
  organizationDocuments: (id: number) =>
    request<{ docs_verification_status: string; docs_rejection_reason: string; results: OrganizationDocument[] }>(
      `/api/organizations/${id}/documents/`,
    ),
  uploadOrganizationDocuments: (id: number, form: FormData) =>
    request<{ uploaded: number; organization: Organization }>(`/api/organizations/${id}/documents/`, {
      method: "POST",
      body: form,
    }),
  reviewOrganizationDocument: (orgId: number, docId: number, data: { status: string; notes?: string }) =>
    request<{ document: OrganizationDocument; organization: Organization }>(
      `/api/organizations/${orgId}/documents/${docId}/review/`,
      { method: "POST", body: JSON.stringify(data) },
    ),
  verifyOrganizationDocuments: (id: number, data: { status: string; reason?: string; force?: boolean }) =>
    request<Organization>(`/api/organizations/${id}/verify_documents/`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  organizations: () => requestList<Organization>(`/api/organizations/`),
  organization: (id: number) => request<Organization>(`/api/organizations/${id}/`),
  createOrganization: (data: Record<string, unknown>) =>
    request<Organization>(`/api/organizations/`, { method: "POST", body: JSON.stringify(data) }),
  platformSummary: () =>
    request<PlatformSummary>(`/api/organizations/platform_summary/`),
  approveOrganization: (id: number, data: Record<string, unknown>) =>
    request<Organization>(`/api/organizations/${id}/approve/`, { method: "POST", body: JSON.stringify(data) }),
  rejectOrganization: (id: number, data?: Record<string, unknown>) =>
    request<Organization>(`/api/organizations/${id}/reject/`, { method: "POST", body: JSON.stringify(data || {}) }),
  suspendOrganization: (id: number, data?: Record<string, unknown>) =>
    request<Organization>(`/api/organizations/${id}/suspend/`, { method: "POST", body: JSON.stringify(data || {}) }),
  reactivateOrganization: (id: number, data?: Record<string, unknown>) =>
    request<Organization>(`/api/organizations/${id}/reactivate/`, { method: "POST", body: JSON.stringify(data || {}) }),
  setOrganizationPayment: (id: number, data: Record<string, unknown>) =>
    request<Organization>(`/api/organizations/${id}/set_payment/`, { method: "POST", body: JSON.stringify(data) }),
  adjustOrganizationTrial: (id: number, data: { delta_days?: number; trial_days?: number; payment_notes?: string }) =>
    request<Organization>(`/api/organizations/${id}/adjust_trial/`, { method: "POST", body: JSON.stringify(data) }),
  setOrganizationModules: (id: number, data: { modules: string[]; package_id?: number }) =>
    request<Organization>(`/api/organizations/${id}/set_modules/`, { method: "POST", body: JSON.stringify(data) }),
  recordOrganizationPayment: (id: number, data: Record<string, unknown>) =>
    request<Organization>(`/api/organizations/${id}/record_payment/`, { method: "POST", body: JSON.stringify(data) }),
  packages: () => requestList<SubscriptionPackage>(`/api/packages/`),
  packageModuleCatalog: () => request<{ modules: ModuleCatalogItem[] }>(`/api/packages/module_catalog/`),
  createPackage: (data: Partial<SubscriptionPackage>) =>
    request<SubscriptionPackage>(`/api/packages/`, { method: "POST", body: JSON.stringify(data) }),
  updatePackage: (id: number, data: Partial<SubscriptionPackage>) =>
    request<SubscriptionPackage>(`/api/packages/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  deletePackage: (id: number) => request<void>(`/api/packages/${id}/`, { method: "DELETE" }),
  syncHrmsEmployees: (
    id: number,
    data: { hrms_token: string; force?: boolean; hrms_company_id?: string; hrms_api_base_url?: string },
  ) =>
    request<{
      created: number;
      updated: number;
      fetched: number;
      hierarchy_linked?: number;
      errors: string[];
      hrms_connected?: boolean;
      hrms_company_id?: string;
      source?: string;
      detail?: string;
    }>(`/api/organizations/${id}/sync-hrms-employees/`, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  decideMany: (ids: number[], decision: string, notes: string) =>
    request<{ updated: number }>("/api/verification-works/bulk-decision/", {
      method: "POST", body: JSON.stringify({ ids, decision, notes }),
    }),
  verificationPhoto: (id: number, field: string, signal: AbortSignal) =>
    request<Blob>(`/api/verification-works/${id}/photo/?field=${encodeURIComponent(field)}`, {signal}, true, {blob:true}),
  verificationWork: (id: number) => request<VerificationWork>(`/api/verification-works/${id}/`),
  verificationWorks: (opts: {
    page: number;
    page_size: number;
    status?: string;
    mine?: boolean;
    open?: boolean;
    project?: string | number;
    team?: string;
    bdm?: string;
    manager?: string;
    submitted_by?: string;
    assigned_to?: string;
    priority?: string;
    from?: string;
    to?: string;
    date_field?: string;
    range?: string;
    q?: string;
  }) =>
    request<{ count: number; page: number; results: VerificationWork[] }>(`/api/verification-works/${buildQuery({
      page: String(opts.page),
      page_size: String(opts.page_size),
      status: opts?.status,
      mine: opts?.mine ? "1" : undefined,
      open: opts?.open ? "1" : undefined,
      project: opts?.project !== undefined ? String(opts.project || "") : "",
      team: opts?.team,
      bdm: opts?.bdm,
      manager: opts?.manager,
      submitted_by: opts?.submitted_by,
      assigned_to: opts?.assigned_to,
      priority: opts?.priority,
      from: opts?.from,
      to: opts?.to,
      date_field: opts?.date_field,
      range: opts?.range,
      q: opts?.q,
    })}`),
  verificationSummary: () => request<VerificationSummary>(`/api/verification-works/summary/`),
  verificationAssignees: () =>
    request<{ ops: { id: number; username: string; first_name: string; last_name: string; role: string }[]; team: { id: number; username: string; first_name: string; last_name: string; role: string }[] }>(
      `/api/verification-works/assignees/`,
    ),
  assignVerification: (id: number, data: { assigned_to: number; due_date?: string; assign_notes?: string; allow_edit?: boolean; priority?: string }) =>
    request<VerificationWork>(`/api/verification-works/${id}/assign/`, { method: "POST", body: JSON.stringify(data) }),
  startVerification: (id: number) =>
    request<VerificationWork>(`/api/verification-works/${id}/start/`, { method: "POST", body: "{}" }),
  completeVerification: (id: number, data?: { completion_notes?: string; approve_documents?: boolean }) =>
    request<VerificationWork>(`/api/verification-works/${id}/complete/`, { method: "POST", body: JSON.stringify(data || {}) }),
  rejectVerification: (id: number, data?: { completion_notes?: string }) =>
    request<VerificationWork>(`/api/verification-works/${id}/reject/`, { method: "POST", body: JSON.stringify(data || {}) }),
  reopenVerification: (id: number) =>
    request<VerificationWork>(`/api/verification-works/${id}/reopen/`, { method: "POST", body: "{}" }),
  saveVerificationAnswers: (id: number, answers: Record<string, unknown>) =>
    request<{ detail: string; custom_data: Record<string, unknown> }>(`/api/verification-works/${id}/save-answers/`, {
      method: "POST",
      body: JSON.stringify({ answers }),
    }),

  dashboard: (filters?: DashboardFilters) =>
    request<DashboardStats>(`/api/dashboard/${buildQuery({
      // Always scope to shell project when filter project is empty (hierarchy users)
      project: filters?.project || getProjectId() || undefined,
      product: filters?.product,
      company: filters?.company,
      manager: filters?.manager,
      team: filters?.team,
      bdm: filters?.bdm,
      status: filters?.status,
      submitted_by: filters?.submitted_by,
      date_field: filters?.date_field,
      range: filters?.range,
      from: filters?.from,
      to: filters?.to,
      q: filters?.q,
    })}`),
  followUpsHub: (opts?: {
    project?: string;
    team?: string;
    bdm?: string;
    manager?: string;
    status?: string;
    from?: string;
    to?: string;
    q?: string;
  }) =>
    request<FollowUpsHub>(`/api/follow-ups/${buildQuery({
      ...(opts?.project !== undefined ? { project: opts.project } : {}),
      team: opts?.team,
      bdm: opts?.bdm,
      manager: opts?.manager,
      status: opts?.status,
      from: opts?.from,
      to: opts?.to,
      q: opts?.q,
    })}`),
  alertsHub: (opts?: string | { project?: string; team?: string; bdm?: string; manager?: string }) => {
    const o = typeof opts === "string" ? { project: opts } : (opts || {});
    return request<AlertsHub>(`/api/alerts/${buildQuery({
      project: o.project || getProjectId() || undefined,
      team: o.team,
      bdm: o.bdm,
      manager: o.manager,
    })}`);
  },
  reportsPerformance: (filters?: ReportFilters) =>
    request<PerformanceReport>(`/api/reports/performance/${buildQuery({
      project: filters?.project,
      product: filters?.product,
      company: filters?.company,
      manager: filters?.manager,
      team: filters?.team,
      bdm: filters?.bdm,
      status: filters?.status,
      submitted_by: filters?.submitted_by,
      date_field: filters?.date_field,
      range: filters?.range,
      from: filters?.from,
      to: filters?.to,
      q: filters?.q,
    })}`),
  salesTargets: (opts?: { year?: number; month?: number; project?: string; user?: number | string; team?: string; manager?: string; q?: string }) =>
    requestList<SalesTarget>(`/api/sales-targets/${buildQuery({
      year: opts?.year ? String(opts.year) : undefined,
      month: opts?.month ? String(opts.month) : undefined,
      project: opts?.project,
      user: opts?.user ? String(opts.user) : undefined,
      team: opts?.team,
      manager: opts?.manager,
      q: opts?.q,
    })}`),
  createSalesTarget: (data: CreateSalesTargetData) =>
    request<SalesTarget>("/api/sales-targets/", { method: "POST", body: JSON.stringify(data) }),
  updateSalesTarget: (id: number, data: Partial<CreateSalesTargetData>) =>
    request<SalesTarget>(`/api/sales-targets/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteSalesTarget: (id: number) => request<void>(`/api/sales-targets/${id}/`, { method: "DELETE" }),
  adminDashboard: (filters?: AdminFilters) =>
    request<AdminDashboardStats>(`/api/admin/dashboard/${buildAdminQuery(filters)}`),
  adminManagers: () => request<ManagerSummary[]>("/api/admin/managers/"),
  managerDashboard: (id: number) => request<{ manager: User; stats: DashboardStats }>(`/api/admin/managers/${id}/dashboard/`),
  pagePermissions: () => request<PagePermissionMatrix>("/api/admin/page-permissions/"),
  updatePagePermissions: (permissions: { page_key: string; role: string; enabled: boolean }[]) =>
    request<PagePermissionMatrix>("/api/admin/page-permissions/", {
      method: "PUT",
      body: JSON.stringify({ permissions }),
    }),
  orgRoles: async () => {
    const raw = await request<Record<string, unknown> | OrgRole[]>("/api/admin/roles/");
    if (Array.isArray(raw)) {
      return { results: raw as OrgRole[], page_catalog: [], base_roles: [] };
    }
    const results = Array.isArray(raw?.results)
      ? (raw.results as OrgRole[])
      : Array.isArray((raw as { data?: OrgRole[] })?.data)
        ? ((raw as { data: OrgRole[] }).data)
        : [];
    return {
      results,
      page_catalog: (raw?.page_catalog as OrgRolePage[] | undefined) || [],
      base_roles: (raw?.base_roles as { value: string; label: string }[] | undefined) || [],
    };
  },
  createOrgRole: (data: {
    name: string;
    description?: string;
    base_role: string;
    pages?: { page_key: string; enabled: boolean }[];
  }) => request<OrgRole>("/api/admin/roles/", { method: "POST", body: JSON.stringify(data) }),
  updateOrgRole: (
    id: number,
    data: {
      name?: string;
      description?: string;
      base_role?: string;
      is_active?: boolean;
      pages?: { page_key: string; enabled: boolean }[];
    },
  ) => request<OrgRole>(`/api/admin/roles/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteOrgRole: (id: number) => request<void>(`/api/admin/roles/${id}/`, { method: "DELETE" }),

  teams: (opts?: { project?: string | number; manager?: string; q?: string }) =>
    requestList<Team>(`/api/teams/${buildQuery({
      project: opts?.project !== undefined ? String(opts.project || "") : "",
      manager: opts?.manager,
      q: opts?.q,
    })}`),
  createTeam: (data: Partial<Team> & { members?: number[] }) =>
    request<Team>("/api/teams/", { method: "POST", body: JSON.stringify(data) }),
  updateTeam: (id: number, data: Partial<Team> & { members?: number[] }) =>
    request<Team>(`/api/teams/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteTeam: (id: number) => request<void>(`/api/teams/${id}/`, { method: "DELETE" }),
  teamReporting: (id: number, opts?: { from?: string; to?: string; range?: string; bdm?: string; status?: string }) =>
    request<TeamReport>(`/api/teams/${id}/reporting/${buildQuery({
      project: "",
      from: opts?.from,
      to: opts?.to,
      range: opts?.range,
      bdm: opts?.bdm,
      status: opts?.status,
    })}`),
  users: (opts?: { role?: string; all?: boolean; team?: string; project?: string; manager?: string; q?: string }) =>
    requestList<CrmUser>(`/api/users/${buildQuery({
      ...(opts?.project !== undefined ? { project: opts.project } : { project: "" }),
      role: opts?.role,
      all: opts?.all ? "1" : undefined,
      team: opts?.team,
      manager: opts?.manager,
      q: opts?.q,
    })}`),
  createUser: (data: CreateUserData) =>
    request<CrmUser>("/api/users/", { method: "POST", body: JSON.stringify(data) }),
  updateUser: (id: number, data: UpdateUserData) =>
    request<CrmUser>(`/api/users/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  archiveUser: (id: number) => request<void>(`/api/users/${id}/archive/`, { method: "POST" }),
  deactivateUser: (id: number) => request<void>(`/api/users/${id}/`, { method: "DELETE" }),

  leads: (opts?: {
    status?: string;
    overdue?: boolean;
    page?: number;
    project?: number | string;
    product?: string;
    company?: string;
    team?: string;
    manager?: string;
    bdm?: string;
    submitted_by?: string;
    from?: string;
    to?: string;
    submitted_from?: string;
    submitted_to?: string;
    date_field?: "created" | "submitted" | "updated" | "follow_up";
    range?: string;
    q?: string;
  }) =>
    request<Paginated<Lead>>(`/api/leads/${buildQuery({
      project: opts?.project !== undefined ? String(opts.project || "") : undefined,
      status: opts?.status,
      overdue: opts?.overdue ? "1" : undefined,
      page: opts?.page ? String(opts.page) : undefined,
      product: opts?.product,
      company: opts?.company,
      team: opts?.team,
      manager: opts?.manager,
      bdm: opts?.bdm,
      submitted_by: opts?.submitted_by,
      from: opts?.from,
      to: opts?.to,
      submitted_from: opts?.submitted_from,
      submitted_to: opts?.submitted_to,
      date_field: opts?.date_field,
      range: opts?.range,
      q: opts?.q,
    })}`),
  leadWorkspace: (id: number) => request<LeadWorkspace>(`/api/leads/${id}/workspace/`),
  uploadTempFormFile: async (
    projectId: number,
    fieldId: string,
    file: File,
    geo?: Partial<GeoLocationPayload> & { capture_mode?: "camera" | "file"; already_stamped?: boolean },
  ) => {
    const form = new FormData();
    form.append("project", String(projectId));
    form.append("field_id", fieldId);
    form.append("file", file);
    appendGeoToFormData(form, geo);
    const token = getToken();
    const res = await fetch(`${API}/api/leads/upload-temp-file/`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      const detail = err.detail;
      throw new Error(Array.isArray(detail) ? detail.join(", ") : detail || "Upload failed");
    }
    return res.json() as Promise<UploadedFormFileResponse>;
  },
  pipeline: (opts?: {
    project?: string;
    team?: string;
    bdm?: string;
    manager?: string;
    from?: string;
    to?: string;
    range?: string;
    date_field?: string;
    q?: string;
  }) =>
    request<{ columns: Record<string, Lead[]>; counts: Record<string, number>; total: number }>(
      `/api/leads/pipeline/${buildQuery({
        ...(opts?.project !== undefined ? { project: opts.project } : {}),
        team: opts?.team,
        bdm: opts?.bdm,
        manager: opts?.manager,
        from: opts?.from,
        to: opts?.to,
        range: opts?.range,
        date_field: opts?.date_field,
        q: opts?.q,
      })}`
    ),
  checkDuplicate: (opts: { mobile: string; project?: number; exclude_lead?: number }) =>
    request<{ duplicate: boolean; count: number; leads: Lead[] }>(
      `/api/leads/check-duplicate/${buildQuery({
        mobile: opts.mobile,
        project: opts.project ? String(opts.project) : undefined,
        exclude_lead: opts.exclude_lead ? String(opts.exclude_lead) : undefined,
      })}`
    ),
  duplicateGroups: () =>
    request<{ count: number; duplicate_leads: number; groups: DuplicateGroup[] }>(
      `/api/leads/duplicates/${buildQuery({})}`
    ),
  mergeLeads: (primaryId: number, sourceIds: number[]) =>
    request<Lead>(`/api/leads/${primaryId}/merge/`, {
      method: "POST",
      body: JSON.stringify({ source_ids: sourceIds }),
    }),
  lead: (id: number) => request<Lead>(`/api/leads/${id}/`),
  leadActivity: (id: number) => request<{ lead_id: number; events: LeadActivityEvent[] }>(`/api/leads/${id}/activity/`),
  createLead: (data: CreateLeadData) => request<Lead>("/api/leads/", { method: "POST", body: JSON.stringify(data) }),
  updateLead: (id: number, data: Partial<UpdateLeadData>) =>
    request<Lead>(`/api/leads/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteLead: (id: number) => request<void>(`/api/leads/${id}/`, { method: "DELETE" }),
  followUpLead: (id: number, data: { follow_up_date: string; notes?: string }) =>
    request<Lead>(`/api/leads/${id}/follow_up/`, { method: "PATCH", body: JSON.stringify(data) }),
  logCall: (id: number, data: { outcome: CallOutcome; notes?: string; follow_up_date?: string }) =>
    request<Lead>(`/api/leads/${id}/log-call/`, { method: "POST", body: JSON.stringify(data) }),
  reassignLead: (id: number, data: { bdm: number; notes?: string }) =>
    request<Lead>(`/api/leads/${id}/reassign/`, { method: "PATCH", body: JSON.stringify(data) }),
  formSubmissionsRecent: (opts?: {
    project?: number;
    limit?: number;
    team?: string;
    bdm?: string;
    manager?: string;
    submitted_by?: string;
    from?: string;
    to?: string;
    range?: string;
    q?: string;
  }) =>
    request<{ count: number; results: (FormSubmission & { verification_work_id?: number | null })[] }>(
      `/api/form-submissions/recent/${buildQuery({
        project: opts?.project !== undefined ? String(opts.project || "") : "",
        limit: opts?.limit ? String(opts.limit) : undefined,
        team: opts?.team,
        bdm: opts?.bdm,
        manager: opts?.manager,
        submitted_by: opts?.submitted_by,
        from: opts?.from,
        to: opts?.to,
        range: opts?.range,
        q: opts?.q,
      })}`,
    ),
  submitOnboarding: (
    project: number,
    answers: Record<string, unknown>,
    remarks: string,
    location?: GeoLocationPayload | null,
  ) => request<FormSubmission & { lead_id: number; verification_work_id?: number }>(
    "/api/leads/submit-onboarding/",
    { method: "POST", body: JSON.stringify({ project, answers, remarks, location }) },
  ),

  submitForm: (
    id: number,
    answers: Record<string, unknown>,
    opts?: { visit_id?: number; remarks?: string; location?: GeoLocationPayload | null },
  ) =>
    request<FormSubmission & { verification_work_id?: number; verification_status?: string }>(
      `/api/leads/${id}/form_submission/`,
      {
        method: "POST",
        body: JSON.stringify({
          answers,
          visit_id: opts?.visit_id,
          remarks: opts?.remarks,
          ...(opts?.location ? { location: opts.location } : {}),
        }),
      },
    ),
  uploadDocuments: (id: number, form: FormData) =>
    request<LeadDocument>(`/api/leads/${id}/upload_documents/`, { method: "POST", body: form }),
  uploadFormFile: async (
    leadId: number,
    fieldId: string,
    file: File,
    geo?: Partial<GeoLocationPayload> & { capture_mode?: "camera" | "file"; already_stamped?: boolean },
  ) => {
    const form = new FormData();
    form.append("field_id", fieldId);
    form.append("file", file);
    appendGeoToFormData(form, geo);
    const token = getToken();
    const res = await fetch(`${API}/api/leads/${leadId}/upload-form-file/`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      const detail = err.detail;
      throw new Error(Array.isArray(detail) ? detail.join(", ") : detail || "Upload failed");
    }
    return res.json() as Promise<UploadedFormFileResponse>;
  },
  verifyDocuments: (id: number, status: string) =>
    request<LeadDocument>(`/api/leads/${id}/verify_documents/`, { method: "PATCH", body: JSON.stringify({ verification_status: status }) }),
  downloadDocument: async (leadId: number, field: "gst_file" | "pan_file" | "cheque_file", filename?: string) => {
    const token = getToken();
    const res = await fetch(`${API}/api/leads/${leadId}/download-document/?field=${field}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new Error("Download failed");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || `${field}.bin`;
    a.click();
    URL.revokeObjectURL(url);
  },

  downloadBulkTemplate: async (projectId: number) => {
    const token = getToken();
    const res = await fetch(`${API}/api/projects/${projectId}/bulk-template/`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "bulk_template.xlsx";
    a.click();
    URL.revokeObjectURL(url);
  },
  bulkUpload: async (projectId: number, file: File) => {
    const form = new FormData();
    form.append("file", file);
    const token = getToken();
    const res = await fetch(`${API}/api/projects/${projectId}/bulk-upload/`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (!res.ok) throw new Error("Upload failed");
    return res.json() as Promise<BulkJob>;
  },
  bulkJob: (id: number) => request<BulkJob>(`/api/bulk-jobs/${id}/`),

  visits: (opts?: {
    upcoming?: boolean;
    today?: boolean;
    status?: string;
    from?: string;
    to?: string;
    project?: string;
    team?: string;
    bdm?: string;
    manager?: string;
    q?: string;
  }) => {
    const params: Record<string, string | undefined> = {
      upcoming: opts?.upcoming ? "1" : undefined,
      today: opts?.today ? "1" : undefined,
      status: opts?.status,
      from: opts?.from,
      to: opts?.to,
      team: opts?.team,
      bdm: opts?.bdm,
      manager: opts?.manager,
      q: opts?.q,
    };
    if (opts?.project !== undefined) params.project = opts.project;
    return requestList<LeadVisit>(`/api/visits/${buildQuery(params)}`);
  },
  createVisit: (data: Partial<LeadVisit>) =>
    request<LeadVisit>("/api/visits/", { method: "POST", body: JSON.stringify(data) }),
  completeVisit: (id: number, remarks?: string) =>
    request<LeadVisit>(`/api/visits/${id}/complete/`, { method: "PATCH", body: JSON.stringify({ remarks }) }),
  cancelVisit: (id: number, remarks?: string) =>
    request<LeadVisit>(`/api/visits/${id}/`, {
      method: "PATCH",
      body: JSON.stringify({ status: "cancelled", ...(remarks ? { remarks } : {}) }),
    }),
  notifications: () => request<AppNotification[]>("/api/notifications/"),
  markNotificationRead: (id: number) =>
    request<AppNotification>(`/api/notifications/${id}/read/`, { method: "PATCH" }),
  markAllNotificationsRead: () =>
    request<{ detail: string }>("/api/notifications/read_all/", { method: "POST" }),

  exportLeads: async (opts?: {
    project?: string | number;
    status?: string;
    overdue?: boolean;
    product?: string;
    company?: string;
    bdm?: string;
    submitted_by?: string;
    manager?: string;
    team?: string;
    from?: string;
    to?: string;
    submitted_from?: string;
    submitted_to?: string;
    date_field?: "created" | "submitted" | "updated" | "follow_up";
    range?: string;
    q?: string;
    format?: "xlsx" | "csv" | "pdf";
  }) => {
    const token = getToken();
    const fmt = opts?.format || "xlsx";
    const q = buildQuery({
      project: opts?.project !== undefined ? String(opts.project || "") : undefined,
      status: opts?.status,
      overdue: opts?.overdue ? "1" : undefined,
      product: opts?.product,
      company: opts?.company,
      bdm: opts?.bdm,
      submitted_by: opts?.submitted_by,
      manager: opts?.manager,
      team: opts?.team,
      from: opts?.from,
      to: opts?.to,
      submitted_from: opts?.submitted_from,
      submitted_to: opts?.submitted_to,
      date_field: opts?.date_field,
      range: opts?.range,
      q: opts?.q,
      format: fmt,
    });
    const res = await fetch(`${API}/api/leads/export/${q}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(formatApiError(err) || `Export failed (${res.status})`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `leads_export_${new Date().toISOString().slice(0, 10)}.${fmt}`;
    a.click();
    URL.revokeObjectURL(url);
  },
  exportAdminReport: async (filters?: AdminFilters, format: "xlsx" | "csv" | "pdf" = "xlsx") => {
    const token = getToken();
    const base = buildAdminQuery(filters);
    const join = base ? "&" : "?";
    const res = await fetch(`${API}/api/admin/export/${base}${join}format=${format}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(formatApiError(err) || `Export failed (${res.status})`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `crm_report_${new Date().toISOString().slice(0, 10)}.${format}`;
    a.click();
    URL.revokeObjectURL(url);
  },
  sendDigest: (username?: string) =>
    request<{ sent: number; skipped: number; errors: { user?: string; error: string }[]; detail?: string }>(
      "/api/admin/digest/",
      {
        method: "POST",
        body: JSON.stringify(username ? { username } : {}),
      }
    ),
  auditLogs: (opts?: { action?: string; entity_type?: string; actor?: string; q?: string; from?: string; to?: string }) => {
    const sp = new URLSearchParams();
    Object.entries(opts || {}).forEach(([k, v]) => { if (v) sp.set(k, v); });
    const q = sp.toString();
    return request<AuditLogEntry[]>(`/api/admin/audit-logs/${q ? `?${q}` : ""}`);
  },
};

export type AdminFilters = {
  project?: string;
  product?: string;
  company?: string;
  manager?: string;
  team?: string;
  bdm?: string;
  status?: string;
  submitted_by?: string;
  date_field?: "created" | "submitted" | "updated" | "follow_up";
  range?: string;
  from?: string;
  to?: string;
  q?: string;
};
export type AuditLogEntry = {
  id: number;
  actor: number | null;
  actor_name: string;
  action: string;
  entity_type: string;
  entity_id: number | null;
  message: string;
  meta: Record<string, unknown>;
  created_at: string;
};
export type DashboardFilters = Pick<
  AdminFilters,
  | "project"
  | "product"
  | "company"
  | "manager"
  | "team"
  | "bdm"
  | "status"
  | "submitted_by"
  | "date_field"
  | "range"
  | "from"
  | "to"
  | "q"
>;
export type ReportFilters = DashboardFilters;
export type BdmStatRow = {
  id: number;
  name: string;
  username: string;
  role: string;
  lead_count: number;
  confirmed: number;
  conversion: number;
  follow_ups_today: number;
  overdue: number;
  target_confirmed?: number | null;
  target_leads?: number | null;
  actual_confirmed?: number;
  actual_leads?: number;
  confirmed_pct?: number | null;
  leads_pct?: number | null;
};
export type SalesTarget = {
  inherited?: boolean;
  id: number;
  user: number;
  user_name: string;
  project: number | null;
  project_name: string | null;
  year: number;
  month: number;
  target_confirmed: number;
  target_leads: number;
  created_by?: number | null;
  created_by_name?: string | null;
  actual_confirmed?: number;
  actual_leads?: number;
  confirmed_pct?: number;
  leads_pct?: number;
  created_at?: string;
  updated_at?: string;
};
export type CreateSalesTargetData = {
  user: number;
  project?: number | null;
  year: number;
  month: number;
  target_confirmed: number;
  target_leads?: number;
};
export type PerformanceReport = {
  summary: {
    total_leads: number;
    orders_confirmed: number;
    conversion_rate: number;
    follow_ups_due_today: number;
    overdue_follow_ups: number;
  };
  disposition: { status: string; count: number }[];
  bdm_stats: BdmStatRow[];
  weekly_trend: { week: string | null; leads: number; confirmed: number }[];
  top_products: { id: number; name: string; lead_count: number; confirmed_count: number; conversion: number }[];
  submission_pins?: SubmissionMapPin[];
  filter_summary?: FilterSummary;
};
export type FollowUpsHub = {
  counts: { overdue: number; due_today: number; upcoming: number };
  overdue: Lead[];
  due_today: Lead[];
  upcoming: Lead[];
};
export type AlertsHub = {
  counts: {
    overdue_follow_ups: number;
    due_today: number;
    pending_documents: number;
    missed_visits: number;
    targets_at_risk: number;
    duplicate_groups: number;
  };
  team_overdue: { bdm_id: number; name: string; username: string; overdue: number }[];
  overdue_follow_ups: Lead[];
  due_today: Lead[];
  pending_documents: {
    id: number;
    lead_id: number;
    merchant_name: string;
    project_name: string;
    bdm_name: string;
    uploaded_at: string;
  }[];
  missed_visits: LeadVisit[];
  targets_at_risk: {
    user_id: number;
    user_name: string;
    project_name: string;
    target_confirmed: number;
    actual_confirmed: number;
    confirmed_pct: number;
  }[];
};
export type KpiRow = {
  id: number;
  name: string;
  lead_count: number;
  confirmed_count: number;
  conversion: number;
  city?: string;
  project_name?: string;
  project_id?: number;
};
export type FormFieldType =
  | "text"
  | "textarea"
  | "number"
  | "currency"
  | "email"
  | "phone"
  | "url"
  | "date"
  | "time" 
  | "datetime"
  | "dropdown"
  | "radio"
  | "multiselect"
  | "file"
  | "step_break";

/** Tags currency/number fields so dashboards can roll up Collection / Pending / Deal value */
export type FormMetricRole = "collection" | "pending_amount" | "deal_value";

/**
 * Per-option flow when a dropdown / radio / multiselect value is chosen.
 * - continue: keep normal wizard flow
 * - end: stop here — submit without later step panels
 * - next_step: unlock / require the next step panel (e.g. documents)
 */
export type FormOptionFlow = "continue" | "end" | "next_step";

/** Calendar shown only after this option is chosen (dropdown, radio, or checkboxes). */
export type FormOptionCapture = "date" | "datetime";

export type FormOptionRule = {
  option: string;
  flow?: FormOptionFlow;
  /** Reveal these fields when this option is selected */
  show_field_ids?: string[];
  /** Ask the BDM for a date when this option is selected */
  capture?: FormOptionCapture;
  capture_label?: string;
  capture_required?: boolean;
};

export type FormField = {
  field_id: string;
  label: string;
  type: FormFieldType | string;
  required?: boolean;
  options?: string[];
  /** Rules keyed by option label for choice fields */
  option_rules?: FormOptionRule[];
  placeholder?: string;
  help_text?: string;
  min?: number;
  max?: number;
  file_accept?: string;
  max_file_mb?: number;
  /** Enforce live camera capture + corner GPS stamp on mobile/web */
  live_camera_only?: boolean;
  /** INR by default — used by currency fields */
  currency?: string;
  /** When set, field values feed dashboard money KPIs */
  metric_role?: FormMetricRole | string;
};

export type GeoLocationPayload = {
  latitude: number;
  longitude: number;
  accuracy?: number | null;
  address?: string;
  city?: string;
  state?: string;
  source?: string;
  captured_at?: string | null;
};

export type UploadedFormFileResponse = {
  url: string;
  name: string;
  path: string;
  field_id: string;
  stamped?: boolean;
  capture_mode?: string;
  location?: GeoLocationPayload | null;
};

export type SubmissionMapPin = {
  category?: string;
  product_name?: string;
  id: number;
  lead_id: number;
  merchant_name: string;
  merchant_city: string;
  project_id?: number | null;
  project_name: string;
  project_color: string;
  status: string;
  status_display: string;
  bdm_name: string;
  submitted_by_name: string;
  submitted_at?: string | null;
  latitude: number;
  longitude: number;
  accuracy?: number | null;
  address: string;
  city: string;
  state: string;
  source: string;
  photo_url?: string | null;
};

export type MoneyMetric = {
  role: string;
  label: string;
  total: number;
  currency: string;
};

export type MoneyMetrics = {
  has_money: boolean;
  metrics: MoneyMetric[];
  total_collection: number;
  total_pending: number;
  total_deal_value: number;
};
export type CustomForm = {
  id: number;
  project: number;
  project_name: string;
  title: string;
  schema: FormField[];
  is_active: boolean;
  enable_collection?: boolean;
};
export type TeamMember = { id: number; name: string; role: string; username: string };
export type Team = {
  id: number; name: string; project: number; project_name: string;
  manager: number; manager_name: string;
  members: number[]; member_names: string[]; member_details?: TeamMember[];
};
export type CrmUser = User & {
  reports_to?: number | null;
  reports_to_name?: string | null;
  assigned_project_ids?: number[];
  email?: string;
  is_active_user?: boolean;
  allowed_pages?: string[];
  crm_pro_mobile_access?: boolean;
  crm_pro_mobile_reason?: string | null;
  organization_role_id?: number | null;
  organization_role_name?: string | null;
};
export type OrgRolePage = {
  page_key: string;
  label: string;
  href: string;
  description?: string;
  locked?: boolean;
  enabled: boolean;
};
export type OrgRole = {
  id: number;
  name: string;
  slug: string;
  description?: string;
  base_role: string;
  is_system: boolean;
  is_active: boolean;
  users_count?: number;
  pages?: OrgRolePage[];
};
export type PagePermissionRow = {
  page_key: string;
  label: string;
  href: string;
  description?: string;
  locked?: boolean;
  roles: { Manager: boolean; TL: boolean; BDM: boolean; Ops?: boolean };
};
export type PagePermissionMatrix = { pages: PagePermissionRow[] };
export type CreateUserData = {
  username: string;
  password: string;
  first_name?: string;
  last_name?: string;
  email?: string;
  role: User["role"];
  mobile_number?: string;
  reports_to?: number | null;
  assigned_projects?: number[];
  organization_role?: number | null;
};
export type UpdateUserData = Partial<Omit<CreateUserData, "username" | "password">> & {
  password?: string;
  is_active_user?: boolean;
  organization_role?: number | null;
};
export type TeamReport = { team: Team; total_leads: number; confirmed: number; conversion: number; leaderboard: { bdm__first_name: string; bdm__username: string; total: number; confirmed: number }[] };
export type ManagerSummary = { id: number; name: string; role: string; lead_count: number; confirmed: number; follow_ups_today: number };
export type BulkJob = { id: number; status: string; total_rows: number; success_rows: number; error_log: { row?: number; error: string }[] };
export type FormAnswerPreview = { field_id: string; label: string; value: string };
export type FormSubmissionHistoryItem = {
  id: number;
  action: string;
  action_display: string;
  submitted_by: number | null;
  submitted_by_name: string | null;
  submitted_at: string;
  answer_count: number;
  meta?: Record<string, unknown>;
};
export type FormSubmission = {
  id: number; lead: number; lead_name: string; project_name: string;
  submitted_by: number; submitted_by_name: string; answers: Record<string, unknown>;
  first_submitted_by?: number | null; first_submitted_by_name?: string | null; first_submitted_at?: string | null;
  last_updated_by?: number | null; last_updated_by_name?: string | null;
  answer_preview?: FormAnswerPreview[]; answer_count?: number; submitted_at: string;
  submission_location?: GeoLocationPayload | null;
};
export type LeadVisit = {
  id: number; lead: number; lead_name: string; merchant_city: string; project_name: string;
  bdm_name: string; assigned_to: number; assigned_to_name: string;
  assigned_by: number | null; assigned_by_name: string | null;
  scheduled_date: string; status: string; visit_type: string; remarks: string;
  completed_at: string | null; created_at: string;
};
export type RevisitLead = {
  id: number; merchant_name: string; merchant_city: string;
  bdm_name: string; bdm_id: number; last_visit: string | null; status: string;
};

export type Project = {
  id: number; name: string; slug: string; description: string; color: string;
  is_active: boolean; crm_pro_mobile_enabled?: boolean; fresh_direct_enabled?: boolean; lead_count?: number; product_count?: number; created_at: string;
};
export type ProductItem = {
  id: number; project: number; project_name: string; name: string; slug: string;
  description: string; is_active: boolean; lead_count?: number; created_at: string;
};
export type MerchantItem = {
  id: number; project: number; name: string; mobile: string; email: string;
  brand_name: string; city: string; created_at: string;
};
export type User = {
  id: number; username: string; first_name: string; last_name: string;
  role: "SuperAdmin" | "Admin" | "BDM" | "TL" | "Manager" | "Ops";
  mobile_number: string;
  organization?: number | null;
  organization_name?: string | null;
  can_edit_leads?: boolean;
  hrms_user_id?: string;
  is_superadmin?: boolean;
  organization_detail?: Organization | null;
};
export type LeadDocument = {
  id: number;
  gst_file: string | null;
  pan_file: string | null;
  cheque_file: string | null;
  gst_file_url?: string | null;
  pan_file_url?: string | null;
  cheque_file_url?: string | null;
  verification_status: "pending" | "approved" | "rejected";
  verified_by?: number | null;
  verified_by_name?: string | null;
  uploaded_at: string;
};
export type Lead = {
  id: number; project?: number; project_name: string; product?: number | null; product_name?: string | null;
  merchant_name: string;
  merchant_mobile?: string; merchant_email?: string; brand_name?: string; merchant_city: string;
  bdm: number; bdm_name: string; status: string; status_display: string;
  follow_up_date: string | null; notes: string; custom_data?: Record<string, unknown>;
  submitted_by?: number | null; submitted_by_name?: string | null; submitted_at?: string | null;
  first_submitted_by?: number | null; first_submitted_by_name?: string | null; first_submitted_at?: string | null;
  last_updated_by?: number | null; last_updated_by_name?: string | null;
  submission_count?: number; submission_history?: FormSubmissionHistoryItem[];
  submission_location?: GeoLocationPayload | null;
  documents: LeadDocument[];
  created_at?: string; updated_at?: string;
};
export type LeadWorkspace = {
  lead: Lead;
  custom_form: CustomForm | null;
  form_submission: FormSubmission | null;
  submission_history: FormSubmissionHistoryItem[];
  activity: LeadActivityEvent[];
  products: ProductItem[];
  verification_work: VerificationWork | null;
};
export type LeadActivityEvent = {
  id: string;
  type: "lead_created" | "visit" | "form" | "document" | "note" | string;
  title: string;
  detail: string;
  actor: string;
  at: string;
  meta?: Record<string, string>;
};
export type CallOutcome = "answered" | "no_answer" | "busy" | "callback" | "interested" | "not_interested";
export type CreateLeadData = {
  project: number; merchant_name: string; merchant_mobile: string;
  merchant_email?: string; brand_name?: string; city?: string;
  product?: number | null;
  status?: string; follow_up_date?: string | null; notes?: string;
  force?: boolean;
  fresh_direct?: boolean;
  answers?: Record<string, unknown>;
  remarks?: string;
  visit_id?: number;
  location?: GeoLocationPayload | null;
};
export type DuplicateGroup = {
  merchant_id: number;
  merchant_name: string;
  mobile: string;
  project_id: number;
  project_name: string;
  lead_count: number;
  leads: Lead[];
};
export type UpdateLeadData = Partial<CreateLeadData> & { custom_data?: Record<string, unknown> };
export const LEAD_STATUSES = [
  { value: "interested", label: "Interested" }, { value: "follow_up", label: "Follow Up" },
  { value: "callback", label: "Callback" }, { value: "order_confirmed", label: "Order Confirmed" },
  { value: "not_interested", label: "Not Interested" },
] as const;
export type DashboardStats = {
  total_leads: number; orders_confirmed: number; follow_ups_due_today: number;
  overdue_follow_ups?: number; conversion_rate: number;
  total_companies?: number; total_products?: number;
  disposition: { status: string; count: number }[];
  leaderboard: { bdm__username: string; bdm__first_name: string; confirmed: number }[];
  company_stats?: KpiRow[];
  product_stats?: KpiRow[];
  filter_summary?: FilterSummary;
  money_metrics?: MoneyMetrics;
  project_form: CustomForm | null;
  forms_filled_today: number;
  verification_summary?: VerificationSummary;
  next_visit: LeadVisit | null;
  upcoming_visits: LeadVisit[];
  recent_submissions: FormSubmission[];
  revisit_leads: RevisitLead[];
  team_form_activity: FormSubmission[];
  submission_pins?: SubmissionMapPin[];
};

export type ModuleCatalogItem = {
  key: string;
  label: string;
  group: string;
  default?: boolean;
  locked?: boolean;
};

export type SubscriptionPackage = {
  id: number;
  name: string;
  slug: string;
  description?: string;
  price: string | number;
  currency: string;
  trial_days: number;
  module_keys: string[];
  is_active: boolean;
  is_default: boolean;
  sort_order: number;
  created_at?: string;
  updated_at?: string;
};

export type OrganizationDocument = {
  id: number;
  organization: number;
  doc_type: string;
  doc_type_display?: string;
  label?: string;
  file?: string;
  file_url?: string | null;
  status: "pending" | "approved" | "rejected";
  status_display?: string;
  notes?: string;
  verified_by_name?: string | null;
  verified_at?: string | null;
  created_at?: string;
};

export type Organization = {
  id: number;
  name: string;
  slug: string;
  email: string;
  phone?: string;
  city?: string;
  status: "pending" | "trial" | "active" | "suspended" | "rejected";
  status_display?: string;
  plan_label?: string;
  trial_ends_at?: string | null;
  payment_notes?: string;
  package?: number | null;
  package_name?: string | null;
  package_price?: string | number | null;
  enabled_modules?: string[];
  payment_status?: "none" | "pending" | "paid";
  payment_status_display?: string;
  amount_paid?: string | number | null;
  paid_at?: string | null;
  package_assigned_at?: string | null;
  docs_verification_status?: "pending" | "in_review" | "verified" | "rejected";
  docs_verification_status_display?: string;
  docs_verified_at?: string | null;
  docs_verified_by_name?: string | null;
  docs_rejection_reason?: string;
  documents?: OrganizationDocument[];
  document_count?: number;
  hrms_connected?: boolean;
  hrms_company_id?: string;
  hrms_api_base_url?: string;
  admin_name?: string;
  is_public?: boolean;
  created_at?: string;
  approved_at?: string | null;
  approved_by_name?: string | null;
  user_count?: number;
  project_count?: number;
  access_allowed?: boolean;
};

export type PlatformSummary = {
  companies_total: number;
  by_status: {
    pending: number;
    trial: number;
    active: number;
    suspended: number;
    rejected: number;
  };
  users_total: number;
  projects_total: number;
  pending_registrations: number;
  access_allowed: number;
};

export type VerificationWork = {
  merchant_profile_fields?: string[];
  id: number;
  organization?: number | null;
  lead: number;
  lead_name: string;
  project_name?: string;
  bdm_name?: string | null;
  submitted_by_name?: string | null;
  submitted_at?: string | null;
  first_submitted_by_name?: string | null;
  first_submitted_at?: string | null;
  last_updated_by_name?: string | null;
  merchant_city?: string;
  form_submission?: number | null;
  document?: number | null;
  document_status?: string | null;
  title: string;
  status: "open" | "assigned" | "in_progress" | "done" | "rejected" | "reopened";
  status_display?: string;
  priority: "normal" | "high" | "urgent";
  assigned_to?: number | null;
  assigned_to_name?: string | null;
  assigned_by?: number | null;
  assigned_by_name?: string | null;
  due_date?: string | null;
  assign_notes?: string;
  completion_notes?: string;
  allow_edit?: boolean;
  answers?: Record<string, unknown>;
  answer_preview?: FormAnswerPreview[];
  form_schema?: { field_id: string; label: string; type: string; required?: boolean; live_camera_only?: boolean }[];
  submission_location?: GeoLocationPayload | null;
  completed_at?: string | null;
  created_at: string;
  updated_at?: string;
};

export type VerificationSummary = {
  open: number;
  assigned: number;
  in_progress: number;
  done: number;
  rejected?: number;
  mine: number;
};
export type AdminDashboardStats = {
  total_projects: number; active_projects: number; total_companies: number; total_products: number;
  total_bdm: number; total_tl: number;
  total_leads: number; orders_confirmed: number; follow_ups_due_today: number;
  overdue_follow_ups?: number; conversion_rate: number;
  disposition: { status: string; count: number }[];
  project_stats: { id: number; name: string; color: string; is_active: boolean; lead_count: number; confirmed_count: number; conversion: number }[];
  company_stats: KpiRow[];
  product_stats: KpiRow[];
  team_stats: { id: number; name: string; role: string; lead_count: number; confirmed: number }[];
  filter_summary?: FilterSummary;
  money_metrics?: MoneyMetrics;
  forms_filled_today: number;
  visits_scheduled_today: number;
  upcoming_team_visits: LeadVisit[];
  recent_submissions: FormSubmission[];
  pending_verifications?: VerificationWork[];
  submission_pins?: SubmissionMapPin[];
};
export type FilterSummary = {
  project_id?: number | null;
  project_name?: string | null;
  product_id?: number | null;
  company_id?: number | null;
  manager_id?: number | null;
  manager_name?: string | null;
  team_id?: number | null;
  team_name?: string | null;
  bdm_id?: number | null;
  bdm_name?: string | null;
  submitted_by?: number | null;
  submitted_by_name?: string | null;
  status?: string | null;
  date_field?: string | null;
  range?: string | null;
  from?: string | null;
  to?: string | null;
  q?: string | null;
};
export type AppNotification = {
  id: number;
  message: string;
  is_read: boolean;
  link: string;
  created_at: string;
};
export type GlobalSearchResult = {
  leads: {
    id: number;
    merchant_name: string;
    city: string;
    project_name: string;
    product_name?: string | null;
    status: string;
    bdm_name: string;
  }[];
  companies: {
    id: number;
    name: string;
    city: string;
    mobile: string;
    project_id: number;
    project_name: string;
  }[];
  products: { id: number; name: string; project_id: number; project_name: string }[];
  projects: { id: number; name: string; color: string; description: string }[];
};
type Paginated<T> = { results: T[]; count: number; next?: string; previous?: string };

export function saveTokens(tokens: Tokens) {
  localStorage.setItem("access", tokens.access);
  localStorage.setItem("refresh", tokens.refresh);
}
export function clearTokens() {
  localStorage.removeItem("access");
  localStorage.removeItem("refresh");
  localStorage.removeItem("project");
}
export function isLoggedIn() {
  return typeof window !== "undefined" && !!localStorage.getItem("access");
}
