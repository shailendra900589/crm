"use client";

import { MonthlyTarget } from "./monthly-target";
import { DashboardFilters, FilterSummaryBanner } from "@/components/dashboard-filters";
import { IndiaSubmissionMap } from "@/components/india-submission-map";
import { api, getProjectId, onProjectChange, type ReportFilters } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Button, Card, MetricCard } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { BarChart3, Download, RefreshCw, TrendingUp, Users } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";

const STATUS_LABELS: Record<string, string> = {
  order_confirmed: "Confirmed",
  interested: "Interested",
  follow_up: "Follow Up",
  not_interested: "Not Interested",
  callback: "Callback",
};

export function ReportsPage() {
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: api.me });
  const { data: projects } = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const canTeamFilter = !!me && ["Admin", "SuperAdmin", "Manager", "TL"].includes(me.role);
  const { data: teams = [] } = useQuery({
    queryKey: ["teams"],
    queryFn: () => api.teams(),
    enabled: canTeamFilter,
  });
  const { data: users = [] } = useQuery({
    queryKey: ["users", "reports-bdms"],
    queryFn: () => api.users(),
    enabled: canTeamFilter,
  });

  const [filters, setFilters] = useState<ReportFilters>(() => ({
    project: getProjectId() || undefined,
  }));
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");

  useEffect(() => onProjectChange((id) => {
    setFilters((f) => ({ ...f, project: id || undefined, team: "", bdm: "" }));
  }), []);

  const { data, isLoading, isFetching, refetch } = useQuery({
    queryKey: ["reports-performance", filters],
    queryFn: () => api.reportsPerformance(filters),
  });

  const [rankPage, setRankPage] = useState(1);
  useEffect(() => setRankPage(1), [filters]);
  const ranking = data?.bdm_stats || [];
  const pages = Math.max(1, Math.ceil(ranking.length / 10));
  const page = Math.min(rankPage, pages);
  const start = (page - 1) * 10;
  const canSetGoal = me?.role === "Admin" || me?.allowed_pages?.includes("team-manage") ||
    (me && ["Manager", "TL"].includes(me.role) && me.allowed_pages?.includes("targets"));

  const { data: products } = useQuery({
    queryKey: ["products", filters.project],
    queryFn: () => api.products(filters.project ? Number(filters.project) : undefined),
  });
  const { data: companies } = useQuery({
    queryKey: ["merchants", filters.project],
    queryFn: () => api.merchants(filters.project ? Number(filters.project) : undefined),
  });

  const teamOptions = useMemo(
    () =>
      teams.map((t) => ({
        id: t.id,
        name: t.name,
        extra: t.project_name,
        project: t.project,
        members: t.members,
      })),
    [teams],
  );
  const managerOptions = useMemo(
    () =>
      users
        .filter((u) => ["Manager", "TL"].includes(u.role))
        .map((u) => ({ id: u.id, name: u.first_name || u.username, extra: u.role })),
    [users],
  );
  const bdmOptions = useMemo(
    () =>
      users
        .filter((u) => ["BDM", "TL", "Manager"].includes(u.role))
        .map((u) => ({ id: u.id, name: u.first_name || u.username, extra: u.role })),
    [users],
  );

  const disposition = useMemo(
    () =>
      (data?.disposition || []).map((d) => ({
        name: STATUS_LABELS[d.status] || d.status,
        count: d.count,
      })),
    [data],
  );

  const trend = useMemo(
    () =>
      (data?.weekly_trend || []).map((w) => ({
        week: w.week ? w.week.slice(5) : "—",
        leads: w.leads,
        confirmed: w.confirmed,
      })),
    [data],
  );

  const handleExport = async (fmt: "xlsx" | "csv" | "pdf") => {
    setExporting(true);
    setExportError("");
    try {
      await api.exportLeads({
        project: filters.project ?? "",
        product: filters.product,
        company: filters.company,
        from: filters.from,
        to: filters.to,
        range: filters.range,
        date_field: filters.date_field,
        team: filters.team,
        bdm: filters.bdm,
        manager: filters.manager,
        status: filters.status,
        format: fmt,
      });
    } catch (e) {
      setExportError(e instanceof Error ? e.message : "Export failed");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-6">
      {exportError && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-700">
          {exportError}
        </div>
      )}
      <section className="rounded-3xl border border-slate-200 bg-gradient-to-br from-violet-50 via-white to-indigo-50 p-6 shadow-sm sm:p-8">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-start gap-4">
            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-100 text-violet-700">
              <BarChart3 className="h-7 w-7" />
            </div>
            <div>
              <h1 className="text-2xl font-semibold text-slate-900">Performance Reports</h1>
              <p className="mt-1 text-sm text-slate-600">
                BDM leaderboard, conversion trends, and product breakdown for your scope.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => refetch()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-600 hover:bg-slate-50"
            >
              <RefreshCw className={cn("h-3.5 w-3.5", isFetching && "animate-spin")} />
              Refresh
            </button>
            {(["xlsx", "csv"] as const).map((format) => (
              <Button key={format} variant="outline" className="gap-1 text-xs" disabled={exporting} onClick={() => handleExport(format)}>
                <Download className="h-3.5 w-3.5" /> {format === "csv" ? "CSV" : "Excel"}
              </Button>
            ))}
            <Button variant="outline" className="gap-1 text-xs" disabled={exporting} onClick={() => handleExport("pdf")}>
              <Download className="h-3.5 w-3.5" /> PDF
            </Button>
          </div>
        </div>
      </section>

      <DashboardFilters
        filters={filters}
        onChange={(next) => {
          const isAdminRole = me?.role === "Admin" || me?.role === "SuperAdmin";
          const pid = next.project || getProjectId() || "";
          setFilters({ ...next, project: isAdminRole ? next.project : pid });
        }}
        allowAllProjects={me?.role === "Admin" || me?.role === "SuperAdmin"}
        showManager={me?.role === "Admin" || me?.role === "SuperAdmin" || me?.role === "Manager"}
        showTeam={canTeamFilter}
        showBdm={canTeamFilter}
        showStatus
        projects={(projects || []).map((p) => ({ id: p.id, name: p.name }))}
        products={(products || []).map((p) => ({ id: p.id, name: p.name }))}
        companies={(companies || []).map((c) => ({ id: c.id, name: c.name, extra: c.city }))}
        managers={managerOptions}
        teams={teamOptions}
        bdms={bdmOptions}
      />
      <FilterSummaryBanner summary={(data as { filter_summary?: import("@/lib/api").FilterSummary } | undefined)?.filter_summary} />

      {isLoading ? (
        <Card><p className="text-sm text-slate-400">Loading reports…</p></Card>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <MetricCard label="Total Leads" value={data?.summary.total_leads ?? 0} icon={Users} />
            <MetricCard label="Confirmed" value={data?.summary.orders_confirmed ?? 0} icon={TrendingUp} variant="emerald" />
            <MetricCard label="Conversion" value={`${data?.summary.conversion_rate ?? 0}%`} icon={BarChart3} variant="violet" />
            <MetricCard label="Follow-ups Today" value={data?.summary.follow_ups_due_today ?? 0} icon={BarChart3} variant="amber" />
            <MetricCard label="Overdue" value={data?.summary.overdue_follow_ups ?? 0} icon={BarChart3} variant="blue" />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <h3 className="mb-4 font-semibold text-slate-900">Weekly Trend (8 weeks)</h3>
              <div className="h-64">
                {trend.length === 0 ? (
                  <p className="flex h-full items-center justify-center text-sm text-slate-400">No data in range</p>
                ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={trend}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="week" tick={{ fontSize: 11 }} />
                      <YAxis tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Legend />
                      <Line type="monotone" dataKey="leads" stroke="#6366f1" strokeWidth={2} name="Leads" />
                      <Line type="monotone" dataKey="confirmed" stroke="#10b981" strokeWidth={2} name="Confirmed" />
                    </LineChart>
                  </ResponsiveContainer>
                )}
              </div>
            </Card>
            <Card>
              <h3 className="mb-4 font-semibold text-slate-900">Lead Disposition</h3>
              <div className="h-64">
                {disposition.length === 0 ? (
                  <p className="flex h-full items-center justify-center text-sm text-slate-400">No data</p>
                ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={disposition} layout="vertical" margin={{ left: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis type="number" tick={{ fontSize: 11 }} />
                      <YAxis type="category" dataKey="name" width={100} tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Bar dataKey="count" fill="#6366f1" radius={[0, 6, 6, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </div>
            </Card>
          </div>

          <Card className="overflow-hidden p-0">
            <div className="border-b border-slate-100 px-4 py-3 sm:px-5">
              <h3 className="font-semibold text-slate-900">BDM Leaderboard</h3>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                  <tr>
                    <th className="px-4 py-3">BDM</th>
                    <th className="px-4 py-3">Role</th>
                    <th className="px-4 py-3 text-right">Leads</th>
                    <th className="px-4 py-3 text-right">Confirmed</th>
                    <th className="px-4 py-3 text-right">Conversion</th>
                    <th className="px-4 py-3">Month target</th>
                    <th className="px-4 py-3 text-right">Overdue</th>
                  </tr>
                </thead>
                <tbody>
                  {(data?.bdm_stats || []).length === 0 ? (
                    <tr><td colSpan={7} className="px-4 py-8 text-center text-slate-400">No BDM data</td></tr>
                  ) : (
                    ranking.slice(start, start + 10).map((row, i) => (
                      <tr key={row.id} className="border-t border-slate-100 hover:bg-slate-50/50">
                        <td className="px-4 py-3 font-medium text-slate-900">
                          <span className={cn("mr-2 inline-block min-w-6 tabular-nums", start + i < 3 ? "text-amber-500" : "text-slate-400")}>#{start + i + 1}</span>
                          {row.name}
                        </td>
                        <td className="px-4 py-3 text-slate-600">{row.role}</td>
                        <td className="px-4 py-3 text-right">{row.lead_count}</td>
                        <td className="px-4 py-3 text-right text-emerald-700">{row.confirmed}</td>
                        <td className="px-4 py-3 text-right">{row.conversion}%</td>
                        <td className="px-4 py-3">
                          {row.target_confirmed ? (
                            <div className="min-w-[120px]">
                              <div className="mb-0.5 flex justify-between text-[10px] text-slate-500">
                                <span>{row.actual_confirmed ?? 0}/{row.target_confirmed}</span>
                                <span>{row.confirmed_pct ?? 0}%</span>
                              </div>
                              <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
                                <div
                                  className="h-full rounded-full bg-emerald-500"
                                  style={{ width: `${Math.min(100, row.confirmed_pct || 0)}%` }}
                                />
                              </div>
                            </div>
                          ) : (
                            !row.target_leads && <span className="text-xs text-slate-400">No target</span>
                          )}
                          {!row.target_confirmed && !!row.target_leads && <div className="text-xs">{row.actual_leads ?? 0}/{row.target_leads} leads</div>}
                          {canSetGoal && row.id && <MonthlyTarget id={row.id} name={row.name} project={filters.project || ""} />}
                        </td>
                        <td className={cn("px-4 py-3 text-right", row.overdue > 0 && "font-medium text-rose-600")}>
                          {row.overdue}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            {pages > 1 && (
              <nav aria-label="Leaderboard pages" className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-sm dark:border-slate-700">
                <span aria-live="polite" className="tabular-nums">{start + 1} - {Math.min(start + 10, ranking.length)} of {ranking.length} users</span>
                <div className="flex items-center gap-3">
                  <Button variant="outline" disabled={page === 1} onClick={() => setRankPage(page - 1)}>Previous</Button>
                  <span>Page {page} of {pages}</span>
                  <Button variant="outline" disabled={page === pages} onClick={() => setRankPage(page + 1)}>Next</Button>
                </div>
              </nav>
            )}
          </Card>

          {(data?.top_products || []).length > 0 && (
            <Card>
              <h3 className="mb-4 font-semibold text-slate-900">Top Products</h3>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {data!.top_products.map((p) => (
                  <div key={p.id} className="rounded-xl border border-slate-100 bg-slate-50 px-4 py-3">
                    <p className="font-medium text-slate-900">{p.name}</p>
                    <p className="mt-1 text-xs text-slate-500">
                      {p.lead_count} leads · {p.confirmed_count} confirmed · {p.conversion}%
                    </p>
                  </div>
                ))}
              </div>
            </Card>
          )}

          <IndiaSubmissionMap pins={data?.submission_pins || []} />
        </>
      )}
    </div>
  );
}
