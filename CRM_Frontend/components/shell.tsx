"use client";

import { BrandLogo } from "@/components/brand-logo";
import { GlobalSearch } from "@/components/global-search";
import { LiveSyncProvider, liveScopeForRole } from "@/components/live-sync";
import { NotificationsBell } from "@/components/notifications-bell";
import { useTheme } from "@/app/providers";
import { api, clearTokens, getProjectId, onProjectChange, setProjectId } from "@/lib/api";
import {
  ADMIN_NAV,
  SUPER_ADMIN_NAV,
  canAccessPage,
  FIELD_NAV,
  homeHrefForUser,
  hrefToPageKey,
  navLabel,
  type AppRole,
} from "@/lib/nav-catalog";
import { cn } from "@/lib/utils";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  FolderKanban,
  LogOut,
  Menu,
  Moon,
  Sun,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

type Role = AppRole;
const ROLE_THEME: Record<
  Role,
  {
    brand: string;
  }
> = {
  SuperAdmin: {
    brand: "Super Admin",
  },
  Admin: {
    brand: "Admin Console",
  },
  Manager: {
    brand: "Manager Hub",
  },
  TL: {
    brand: "Team Lead Desk",
  },
  BDM: {
    brand: "Field Workdesk",
  },
  Ops: {
    brand: "Office Ops",
  },
};

export function Shell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const qc = useQueryClient();
  const { theme, toggleTheme } = useTheme();
  const { data: user, isError } = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  const { data: projects } = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [activeProject, setActiveProject] = useState<string>("");
  const [mobileOpen, setMobileOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [hint, setHint] = useState<{ label: string; top: number } | null>(null);
  useEffect(() => {
    setExpanded(localStorage.getItem("crm.sidebar") === "expanded");
  }, []);
  useEffect(() => {
    setHint(null);
    setMobileOpen(false);
  }, [pathname]);
  function toggleSidebar() {
    const next = !expanded;
    setHint(null);
    setExpanded(next);
    localStorage.setItem("crm.sidebar", next ? "expanded" : "icons");
  }
  function iconLabel(label: string) {
    const show = (event: React.SyntheticEvent<HTMLElement>) => {
      if (expanded || !window.matchMedia("(min-width: 1024px)").matches) return;
      const rect = event.currentTarget.getBoundingClientRect();
      setHint({ label, top: rect.top + rect.height / 2 });
    };
    const hide = () => setHint(null);
    return { "aria-label": label, onMouseEnter: show, onMouseLeave: hide, onFocus: show, onBlur: hide };
  }
  const embedMode =
    searchParams.get("embed") === "1" && searchParams.get("mobile_app") === "1";

  const role = (user?.role || "BDM") as Role;
  const themeCfg = ROLE_THEME[role] || ROLE_THEME.BDM;

  useEffect(() => {
    if (isError) router.replace("/");
  }, [isError, router]);

  useEffect(() => {
    if ((user?.role === "Admin" || user?.role === "SuperAdmin") && pathname === "/dashboard") {
      router.replace(user.role === "SuperAdmin" ? "/admin/organizations" : "/admin");
    }
  }, [user, pathname, router]);

  useEffect(() => {
    if (user && pathname.startsWith("/admin") && user.role !== "Admin" && user.role !== "SuperAdmin") {
      router.replace(homeHrefForUser(user.role as Role, user.allowed_pages));
    }
  }, [user, pathname, router]);

  useEffect(() => {
    if (!projects?.length || !user) return;
    // Org Admin / Super Admin work across projects — do not force a shell project into localStorage
    if (user.role === "Admin" || user.role === "SuperAdmin") {
      const saved = getProjectId();
      if (saved && projects.some((p) => String(p.id) === saved)) {
        setActiveProject(saved);
      } else {
        setActiveProject("");
      }
      return;
    }
    const saved = getProjectId();
    const valid = projects.find((p) => String(p.id) === saved && p.is_active);
    const pick = valid || projects.find((p) => p.is_active) || projects[0];
    if (pick) {
      const id = String(pick.id);
      setActiveProject(id);
      if (saved !== id) setProjectId(id);
    }
  }, [projects, user]);

  useEffect(
    () =>
      onProjectChange((id) => {
        setActiveProject(id);
        qc.invalidateQueries();
      }),
    [qc],
  );

  const switchProject = (id: string) => {
    if (!id || id === activeProject) return;
    setActiveProject(id);
    setProjectId(id);
  };

  const current = projects?.find((p) => String(p.id) === activeProject);
  const navItems = useMemo(() => {
    if (!user) return [];
    const role = user.role as Role;
    const source = role === "SuperAdmin" ? SUPER_ADMIN_NAV : role === "Admin" ? ADMIN_NAV : FIELD_NAV;
    return source
      .filter((n) => canAccessPage(role, n.pageKey, user.allowed_pages))
      .map((n) => ({
        href: n.href,
        label: navLabel(n, role),
        icon: n.icon,
        pageKey: n.pageKey,
      }));
  }, [user]);

  // Soft-block deep links to pages Admin turned off
  useEffect(() => {
    if (!user) return;
    const pageKey = hrefToPageKey(pathname);
    if (!pageKey) return;
    if (!canAccessPage(user.role as Role, pageKey, user.allowed_pages)) {
      router.replace(homeHrefForUser(user.role as Role, user.allowed_pages));
    }
  }, [user, pathname, router]);

  const logout = () => {
    clearTokens();
    router.replace("/");
  };

  const parts = pathname.split("/").filter(Boolean);
  const titleKey = parts.length >= 2 && parts[0] === "admin" ? parts[1] : parts[0] || "dashboard";
  const isProjectDetail = parts.length >= 3 && parts[0] === "admin" && parts[1] === "projects";
  const pageTitle: Record<string, string> = {
    dashboard: role === "Manager" ? "Team Hub" : role === "TL" ? "TL Desk" : role === "BDM" ? "My Workdesk" : "Dashboard",
    leads: role === "Manager" ? "Team Leads" : role === "BDM" ? "My Leads" : "Leads",
    pipeline: "Pipeline",
    duplicates: "Duplicates",
    "follow-ups": "Follow-ups",
    alerts: "Ops Alerts",
    reports: role === "Admin" ? "Org Reports" : "Reports",
    targets: "Targets",
    visits: "Visits",
    team: role === "TL" ? "Squad" : "Teams",
    "team-members": "Team Members",
    admin: "Organization dashboard",
    organizations: "Platform",
    forms: "Form Builder",
    permissions: "Roles",
    projects: isProjectDetail ? "Project Details" : "Projects",
    users: "Users",
    audit: "Audit Log",
    verification: "Verification",
    packages: "Subscription packages",
    profile: "Profile",
  };

  /** Admin uses org filters on the dashboard — no forced project chip in the chrome */
  const showProjectSwitcher = role !== "Admin" && role !== "SuperAdmin";
  const usersPage = pathname === "/admin/users";
  const isAdminSurface = (role === "Admin" || role === "SuperAdmin") && pathname.startsWith("/admin");

  if (embedMode) {
    return (
      <LiveSyncProvider scope={liveScopeForRole(user?.role)}>
        <div className="min-h-screen bg-slate-50 dark:bg-slate-950">
          <div className="p-3 sm:p-4">{children}</div>
        </div>
      </LiveSyncProvider>
    );
  }

  return (
    <LiveSyncProvider scope={liveScopeForRole(user?.role)}>
      <div className={cn("flex min-h-screen", isAdminSurface ? "bg-slate-950" : "bg-slate-50 dark:bg-slate-950")}>
        {mobileOpen && (
          <button
            type="button"
            aria-label="Close menu"
            className="fixed inset-0 z-[15] bg-slate-900/40 backdrop-blur-[1px] lg:hidden"
            onClick={() => setMobileOpen(false)}
          />
        )}

        <aside
          aria-label="Workspace"
          className={cn(
            "fixed inset-y-0 left-0 z-20 flex w-64 flex-col border-r border-slate-200 bg-white shadow-sm transition-[width,transform] duration-200 motion-reduce:transition-none dark:border-slate-800 dark:bg-[#0c1425] lg:visible lg:translate-x-0",
            !expanded && "lg:w-[76px]",
            mobileOpen ? "translate-x-0" : "invisible -translate-x-full",
          )}
        >
          <div className={cn("flex h-[72px] shrink-0 items-center gap-3 border-b border-slate-200 px-4 dark:border-slate-800", !expanded && "lg:justify-center lg:px-0")}>
            <BrandLogo size={36} priority />
            <div className={cn("min-w-0 whitespace-nowrap", !expanded && "lg:hidden")}>
              <p className="text-[10px] font-bold uppercase tracking-[0.15em] text-slate-500 dark:text-slate-400">Trackbook CRM</p>
              <p className="text-sm font-bold text-slate-900 dark:text-white">{themeCfg.brand}</p>
            </div>
            <button type="button" aria-label="Close sidebar" className="ml-auto rounded-lg p-2 lg:hidden" onClick={() => setMobileOpen(false)}>
              <X size={18} />
            </button>
            <button type="button" onClick={toggleSidebar} aria-expanded={expanded} aria-controls="workspace-nav"
              {...iconLabel(expanded ? "Collapse sidebar" : "Expand sidebar")}
              className="absolute -right-3 top-6 hidden h-6 w-6 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-600 shadow-sm hover:text-blue-600 focus-visible:ring-2 focus-visible:ring-blue-500 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 lg:flex">
              {expanded ? <ChevronLeft size={15} /> : <ChevronRight size={15} />}
            </button>
          </div>

          {showProjectSwitcher && projects?.some(p => p.is_active) && (
            <div className={cn("px-3 pt-3", !expanded && "lg:hidden")}>
              <select aria-label="Sidebar project" value={activeProject} onChange={e => switchProject(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-transparent px-3 py-2 text-sm dark:border-slate-700">
                {projects.filter(p => p.is_active).map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
          )}

          <nav id="workspace-nav" aria-label="Main navigation" onScroll={() => setHint(null)}
            className="min-h-0 flex-1 space-y-1 overflow-y-auto overscroll-contain px-3 py-3 [scrollbar-width:thin] [scrollbar-color:#64748b55_transparent]">
            {navItems.filter(item => item.pageKey !== "profile").map(item => {
              const Icon = item.icon;
              const active = pathname === item.href || (item.href !== "/admin" && pathname.startsWith(item.href + "/"));
              return (
                <Link key={item.pageKey} href={item.href} {...iconLabel(item.label)}
                  aria-current={active ? "page" : undefined}
                  onClick={() => { setHint(null); setMobileOpen(false); }}
                  className={cn(
                    "flex h-10 items-center gap-3 rounded-xl px-3 text-[13px] font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-400",
                    !expanded && "lg:mx-auto lg:w-10 lg:justify-center lg:px-0",
                    active
                      ? "bg-blue-600 text-white shadow-md shadow-blue-600/20"
                      : "text-slate-600 hover:bg-slate-100 hover:text-blue-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-white",
                  )}>
                  <Icon size={20} strokeWidth={active ? 2.2 : 1.8} className="shrink-0" />
                  <span className={cn("whitespace-nowrap", !expanded && "lg:hidden")}>{item.label}</span>
                </Link>
              );
            })}
          </nav>

          <div className={cn("flex shrink-0 items-center gap-2 border-t border-slate-200 p-3 dark:border-slate-800", !expanded && "lg:flex-col")}>
            <Link href="/profile" {...iconLabel("Profile - " + (user?.first_name || user?.username || themeCfg.brand))}
              aria-current={pathname === "/profile" ? "page" : undefined}
              className={cn("flex min-w-0 flex-1 items-center gap-2 rounded-xl p-1 hover:bg-slate-100 dark:hover:bg-slate-800", pathname === "/profile" && "ring-2 ring-blue-500")}>
              <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-blue-100 text-xs font-bold text-blue-800 dark:bg-blue-500/20 dark:text-blue-200">
                {((user?.first_name || user?.username || "U")[0] + (user?.last_name?.[0] || "")).toUpperCase()}
              </span>
              <span className={cn("min-w-0", !expanded && "lg:hidden")}>
                <span className="block truncate text-sm font-semibold">{user?.first_name || user?.username}</span>
                <span className="block text-xs text-slate-500 dark:text-slate-400">{user?.role} profile</span>
              </span>
            </Link>
            <button type="button" {...iconLabel("Logout")} onClick={logout}
              className="grid h-10 w-10 shrink-0 place-items-center rounded-xl text-rose-500 transition-colors hover:bg-rose-50 dark:text-rose-400 dark:hover:bg-rose-950/40">
              <LogOut size={19} />
            </button>
          </div>
        </aside>
        {hint && !expanded && (
          <div role="tooltip" style={{ top: hint.top }} className="pointer-events-none fixed left-[94px] z-30 hidden -translate-y-1/2 whitespace-nowrap rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white shadow-lg ring-1 ring-white/10 dark:bg-slate-700 lg:block">
            {hint.label}
          </div>
        )}

        <main className={cn("min-w-0 flex-1 transition-[margin] duration-200 motion-reduce:transition-none", expanded ? "lg:ml-64" : "lg:ml-[76px]")}>
          <header
            className={cn(
              "sticky top-0 z-10 border-b px-4 py-3.5 shadow-sm backdrop-blur-md sm:px-5 lg:px-6",
              isAdminSurface
                ? "border-slate-800 bg-slate-950/90"
                : "border-slate-200/80 bg-white/80 dark:border-slate-800 dark:bg-slate-900/80",
            )}
          >
            <div className={cn(
              "grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 sm:grid-cols-[minmax(0,max-content)_minmax(0,1fr)_auto]",
              usersPage && "lg:grid-cols-[auto_minmax(0,1fr)_auto_auto]",
            )}>
              <div className="flex min-w-0 items-center gap-3">
                <button
                  type="button"
                  aria-label={mobileOpen ? "Close menu" : "Open menu"}
                  className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 shadow-sm transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800 lg:hidden"
                  onClick={() => setMobileOpen(!mobileOpen)}
                >
                  {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
                </button>
                <div className="min-w-0 shrink">
                  <h1
                    className={cn(
                      "truncate text-lg font-bold tracking-tight sm:text-xl",
                      isAdminSurface ? "text-white" : "text-slate-900 dark:text-slate-50",
                    )}
                  >
                    {pageTitle[titleKey] || titleKey}
                  </h1>
                </div>
              </div>
              <div className="col-span-2 row-start-2 flex min-w-0 flex-wrap items-center justify-between gap-3 sm:col-span-1 sm:col-start-2 sm:row-start-1">
                <div className="min-w-0 flex-[1_1_14rem]"><GlobalSearch /></div>
                <div id="workspace-tools" className="min-w-0 max-w-full empty:hidden" />
              </div>
              {usersPage && (
                <div id="user-directory-summary" className="col-span-full row-start-3 min-w-0 empty:hidden sm:row-start-2 lg:col-span-1 lg:col-start-3 lg:row-start-1" />
              )}
              <div className={cn("col-start-2 row-start-1 flex shrink-0 items-center gap-2 sm:col-start-3 sm:gap-3", usersPage && "lg:col-start-4")}>
                <button
                  type="button"
                  aria-label="Toggle theme"
                  onClick={toggleTheme}
                  className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-600 shadow-sm transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                >
                  {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
                </button>
                <NotificationsBell />
                {showProjectSwitcher && projects && projects.filter((p) => p.is_active).length > 0 && (
                  <label className="relative hidden shrink-0 items-center sm:flex">
                    <span className="sr-only">Switch project</span>
                    <select
                      value={activeProject}
                      onChange={(e) => switchProject(e.target.value)}
                      className="h-9 max-w-[140px] appearance-none rounded-full border-0 py-1.5 pl-3 pr-8 text-xs font-semibold text-white shadow-sm outline-none ring-0 sm:max-w-[180px]"
                      style={{ backgroundColor: current?.color || "#4f46e5" }}
                    >
                      {projects.filter((p) => p.is_active).map((p) => (
                        <option key={p.id} value={p.id} className="text-slate-900">
                          {p.name}
                        </option>
                      ))}
                    </select>
                    <FolderKanban className="pointer-events-none absolute right-2.5 h-3.5 w-3.5 text-white/90" />
                  </label>
                )}
              </div>
            </div>
          </header>
          <div className="w-full min-w-0 p-4 sm:px-5 lg:px-6">{children}</div>
        </main>
      </div>
    </LiveSyncProvider>
  );
}
