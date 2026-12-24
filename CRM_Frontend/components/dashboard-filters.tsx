"use client";

import { Button, Input } from "@/components/ui";
import { LEAD_STATUSES, type AdminFilters, type FilterSummary } from "@/lib/api";
import { useId, useState } from "react";
import { cn } from "@/lib/utils";
import { ChevronDown, Filter, X } from "lucide-react";

type Option = { id: number; name: string; extra?: string };
type TeamOption = Option & { members?: number[]; project?: number };

const DATE_PRESETS: { key: string; label: string }[] = [
  { key: "today", label: "Today" },
  { key: "7d", label: "7D" },
  { key: "30d", label: "30D" },
  { key: "this_month", label: "This Month" },
];

export function DashboardFilters({
  filters,
  onChange,
  projects,
  products,
  companies,
  managers,
  teams,
  bdms,
  showManager = true,
  showTeam = false,
  showBdm = false,
  showStatus = false,
  showDateField = true,
  allowAllProjects = false,
  className,
  compact = false,
  toolbar = false,
}: {
  filters: AdminFilters;
  onChange: (filters: AdminFilters) => void;
  projects?: Option[];
  products?: Option[];
  companies?: Option[];
  managers?: Option[];
  teams?: TeamOption[];
  bdms?: Option[];
  showManager?: boolean;
  showTeam?: boolean;
  showBdm?: boolean;
  showStatus?: boolean;
  showDateField?: boolean;
  /** Admin-only: allow clearing project to aggregate all. Hierarchy users stay project-scoped. */
  allowAllProjects?: boolean;
  className?: string;
  compact?: boolean;
  toolbar?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const filterPanelId = useId();
  const activeCount = [
    filters.project,
    filters.product,
    filters.company,
    filters.manager,
    filters.team,
    filters.bdm,
    filters.status,
    filters.from,
    filters.to,
    filters.range,
  ].filter(Boolean).length;

  const projectTeams = (teams || []).filter(
    (t) => !filters.project || !t.project || String(t.project) === String(filters.project),
  );
  const selectedTeam = projectTeams.find((t) => String(t.id) === String(filters.team || ""));
  const scopedBdms =
    selectedTeam && selectedTeam.members && selectedTeam.members.length > 0
      ? (bdms || []).filter((b) => selectedTeam.members!.includes(b.id))
      : (bdms || []);

  const set = (patch: Partial<AdminFilters>) => {
    const next = { ...filters, ...patch };
    if ("project" in patch && patch.project !== filters.project) {
      next.product = "";
      next.company = "";
      next.team = "";
      next.bdm = "";
    }
    if ("team" in patch && patch.team !== filters.team) {
      const nextTeam = projectTeams.find((t) => String(t.id) === String(patch.team || ""));
      if (nextTeam && next.bdm && nextTeam.members?.length && !nextTeam.members.includes(Number(next.bdm))) {
        next.bdm = "";
      }
    }
    if ("from" in patch || "to" in patch) {
      next.range = "";
    }
    onChange(next);
  };

  const applyPreset = (key: string) => {
    if (filters.range === key) {
      onChange({ ...filters, range: "", from: "", to: "" });
      return;
    }
    onChange({ ...filters, range: key, from: "", to: "" });
  };

  const clear = () => {
    if (allowAllProjects) {
      onChange({});
      return;
    }
    // Keep active project — only clear secondary filters
    onChange({ project: filters.project || "" });
  };

  const projectOptions = allowAllProjects
    ? [{ id: 0, name: "All Projects" }, ...(projects || [])]
    : (projects || []);

  return (
    <div className={cn(toolbar ? "flex flex-wrap items-center gap-3" : "rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-700 dark:bg-slate-900", className)}>
      <div className={toolbar ? "contents" : "mb-3 flex flex-wrap items-center justify-between gap-2"}>
        {!toolbar && <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-100 dark:bg-indigo-500/15">
            <Filter className="h-4 w-4 text-indigo-600 dark:text-indigo-300" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">
              Dashboard filters
            </h3>
            <p className="text-xs text-slate-500">
              {allowAllProjects ? "Filter by project, team, BDM, status & dates" : "Filter your workdesk by date, team, BDM & pipeline"}
            </p>
          </div>
          {activeCount > 0 && (
            <span className="rounded-full bg-indigo-600 px-2.5 py-0.5 text-xs font-bold text-white">
              {activeCount} active
            </span>
          )}
        </div>}

        <div className={cn("flex flex-wrap items-center gap-1.5", toolbar && "order-2 sm:ml-auto")}>
          {DATE_PRESETS.map((p) => (
            <button
              key={p.key}
              type="button"
              onClick={() => applyPreset(p.key)}
              className={cn(
                "rounded-lg border px-2.5 py-1 text-xs font-semibold transition",
                filters.range === p.key
                  ? "border-indigo-500 bg-indigo-600 text-white"
                  : "border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300",
              )}
            >
              {p.label}
            </button>
          ))}
          {activeCount > (allowAllProjects ? 0 : 1) && (
            <Button variant="outline" className="h-8 gap-1 text-xs" onClick={clear}>
              <X className="h-3.5 w-3.5" /> Clear all
            </Button>
          )}
        </div>
      </div>

      <div className={cn(toolbar ? "contents" : "grid gap-3", !toolbar && (compact ? "items-end sm:grid-cols-[minmax(0,20rem)_auto] sm:justify-start" : "sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-5"))}>
        <FilterSelect
          inline={toolbar}
          label="Project"
          value={filters.project || ""}
          onChange={(v) => set({ project: v })}
          options={projectOptions}
          allValue={allowAllProjects ? "" : undefined}
          placeholder={allowAllProjects ? undefined : "Select project"}
        />
        {compact && (
          <Button type="button" variant="outline" className={cn("h-11 gap-2", toolbar && "order-1 h-10 border-slate-600 bg-slate-800 text-slate-100 hover:bg-slate-700")} onClick={() => setExpanded((open) => !open)}
            aria-expanded={expanded} aria-controls={filterPanelId}>
            {expanded ? "Fewer filters" : "More filters"} <ChevronDown className={cn("h-4 w-4", expanded && "rotate-180")} />
          </Button>
        )}
        <div id={filterPanelId} hidden={compact && !expanded}
          className={cn(toolbar ? "order-3 w-full border-t border-slate-700 pt-3" : compact ? "sm:col-span-full" : "contents", compact && !expanded && "hidden")}>
          <div className={cn(compact ? "grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-5" : "contents")}>
        {showTeam && (
          <FilterSelect
            label="Team"
            value={filters.team || ""}
            onChange={(v) => set({ team: v })}
            options={[{ id: 0, name: "All Teams" }, ...projectTeams]}
            allValue=""
          />
        )}
        {showManager && (
          <FilterSelect
            label="Manager"
            value={filters.manager || ""}
            onChange={(v) => set({ manager: v })}
            options={[{ id: 0, name: "All Managers" }, ...(managers || [])]}
            allValue=""
          />
        )}
        {showBdm && (
          <FilterSelect
            label="BDM / Owner"
            value={filters.bdm || ""}
            onChange={(v) => set({ bdm: v })}
            options={[{ id: 0, name: "All BDMs" }, ...scopedBdms]}
            allValue=""
          />
        )}
        {showStatus && (
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-slate-500">Status</label>
            <select
              aria-label="Status"
              className="h-11 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-800 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:focus:ring-indigo-900/40"
              value={filters.status || ""}
              onChange={(e) => set({ status: e.target.value })}
            >
              <option value="">All Statuses</option>
              {LEAD_STATUSES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
        )}
        <FilterSelect
          label="Product"
          value={filters.product || ""}
          onChange={(v) => set({ product: v })}
          options={[{ id: 0, name: "All Products" }, ...(products || [])]}
          allValue=""
          disabled={!filters.project && !(products || []).length}
        />
        <FilterSelect
          label="Company"
          value={filters.company || ""}
          onChange={(v) => set({ company: v })}
          options={[{ id: 0, name: "All Companies" }, ...(companies || [])]}
          allValue=""
        />
        {showDateField && (
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-slate-500">Date Type</label>
            <select
              className="h-11 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-800 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:focus:ring-indigo-900/40"
              value={filters.date_field || "created"}
              onChange={(e) => set({ date_field: e.target.value as AdminFilters["date_field"] })}
            >
              <option value="created">Lead Created Date</option>
              <option value="submitted">Form Submitted Date</option>
              <option value="follow_up">Follow-up Date</option>
              <option value="updated">Last Updated Date</option>
            </select>
          </div>
        )}
        <div>
          <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-slate-500">From</label>
          <Input aria-label="From date" type="date" value={filters.from || ""} onChange={(e) => set({ from: e.target.value })} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-slate-500">To</label>
          <Input aria-label="To date" type="date" value={filters.to || ""} onChange={(e) => set({ to: e.target.value })} />
        </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function FilterSelect({
  inline = false,
  label,
  value,
  onChange,
  options,
  allValue,
  disabled,
  placeholder,
}: {
  inline?: boolean;
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: Option[];
  allValue?: string;
  disabled?: boolean;
  placeholder?: string;
}) {
  return (
    <div className={inline ? "min-w-0 w-full sm:w-60 lg:w-72" : undefined}>
      {!inline && <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</label>}
      <select
        aria-label={label}
        disabled={disabled}
        className={inline ? "h-10 w-full rounded-xl border border-slate-600 bg-slate-950 px-3 text-sm font-medium text-slate-100 focus:border-sky-400" : "h-11 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-800 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 disabled:cursor-not-allowed disabled:bg-slate-50 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:focus:ring-indigo-900/40 dark:disabled:bg-slate-800"}
        value={value}
        onChange={(e) => {
          const v = e.target.value;
          if (allValue !== undefined && v === allValue) onChange("");
          else onChange(v);
        }}
      >
        {placeholder && !options.some((o) => String(o.id) === value) ? (
          <option value="" disabled>
            {placeholder}
          </option>
        ) : null}
        {options.map((o) => (
          <option
            key={`${label}-${o.id}-${o.name}`}
            value={allValue !== undefined && o.id === 0 ? allValue : String(o.id)}
          >
            {o.extra ? `${o.name} · ${o.extra}` : o.name}
          </option>
        ))}
      </select>
    </div>
  );
}

export function FilterSummaryBanner({ summary }: { summary?: FilterSummary }) {
  if (!summary) return null;
  const parts: string[] = [];
  if (summary.project_name) parts.push(`Project: ${summary.project_name}`);
  if (summary.team_name) parts.push(`Team: ${summary.team_name}`);
  if (summary.manager_name) parts.push(`Manager: ${summary.manager_name}`);
  if (summary.bdm_name) parts.push(`BDM: ${summary.bdm_name}`);
  if (summary.status) parts.push(`Status: ${summary.status}`);
  if (summary.from || summary.to || summary.range) {
    const df = summary.date_field || "created";
    if (summary.from || summary.to) {
      parts.push(`Date (${df}): ${summary.from || "…"} → ${summary.to || "…"}`);
    } else if (summary.range) {
      parts.push(`Date (${df}): ${summary.range}`);
    }
  }
  if (!parts.length) return null;
  return (
    <div className="rounded-xl border border-indigo-100 bg-indigo-50/60 px-4 py-2.5 text-sm text-indigo-900 dark:border-indigo-500/30 dark:bg-indigo-500/10 dark:text-indigo-200">
      Showing filtered data — {parts.join(" · ")}
    </div>
  );
}
