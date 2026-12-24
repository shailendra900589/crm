"use client";

import { Button, Card, Input } from "@/components/ui";
import { api, getProjectId, onProjectChange, type CreateSalesTargetData, type SalesTarget } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Crosshair, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

export function TargetsPage() {
  const qc = useQueryClient();
  const now = new Date();
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: api.me });
  const canManage =
    !!me && (["Admin", "Manager", "TL"].includes(me.role) || !!me.allowed_pages?.includes("team-manage"));
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [projectId, setProjectId] = useState(() => getProjectId() || "");
  const [teamFilter, setTeamFilter] = useState("");
  const [bdmFilter, setBdmFilter] = useState("");

  useEffect(() => onProjectChange((id) => {
    setProjectId(id);
    setTeamFilter("");
  }), []);

  const { data: projects } = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const { data: teams = [] } = useQuery({
    queryKey: ["teams", projectId || "all"],
    queryFn: () => api.teams(projectId ? { project: projectId } : undefined),
    enabled: canManage,
  });
  const { data: users = [] } = useQuery({
    queryKey: ["users-targets"],
    queryFn: () => api.users(),
    enabled: canManage,
  });
  const assignees = useMemo(
    () => users.filter((u) => u.is_active_user !== false && u.role !== "SuperAdmin"),
    [users],
  );

  const { data: targets = [], isLoading, isFetching, refetch } = useQuery({
    queryKey: ["sales-targets", year, month, projectId, teamFilter, bdmFilter],
    queryFn: () =>
      api.salesTargets({
        year,
        month,
        project: projectId || undefined,
        team: teamFilter || undefined,
        user: bdmFilter || undefined,
      }),
  });

  const [form, setForm] = useState({
    user: "",
    target_confirmed: "10",
    target_leads: "30",
  });

  const create = useMutation({
    mutationFn: (data: CreateSalesTargetData) => api.createSalesTarget(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sales-targets"] });
      qc.invalidateQueries({ queryKey: ["reports-performance"] });
      setForm({ user: "", target_confirmed: "10", target_leads: "30" });
    },
  });

  const update = useMutation({
    mutationFn: ({ id, data }: { id: number; data: Partial<CreateSalesTargetData> }) =>
      api.updateSalesTarget(id, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sales-targets"] });
      qc.invalidateQueries({ queryKey: ["reports-performance"] });
    },
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.deleteSalesTarget(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sales-targets"] });
      qc.invalidateQueries({ queryKey: ["reports-performance"] });
    },
  });

  const handleCreate = () => {
    if (!form.user) return;
    create.mutate({
      user: Number(form.user),
      project: projectId ? Number(projectId) : null,
      year,
      month,
      target_confirmed: Number(form.target_confirmed) || 0,
      target_leads: Number(form.target_leads) || 0,
    });
  };

  return (
    <div className="space-y-6">
      <section className="rounded-3xl border border-emerald-200 bg-gradient-to-br from-emerald-50 via-white to-teal-50 p-6 shadow-sm sm:p-8">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-start gap-4">
            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-emerald-100 text-emerald-700">
              <Crosshair className="h-7 w-7" />
            </div>
            <div>
              <h1 className="text-2xl font-semibold text-slate-900">Sales Targets</h1>
              <p className="mt-1 text-sm text-slate-600">
                Goals repeat monthly until changed. Progress resets on the first of each month — progress also shows on Reports.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => refetch()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-white px-3 py-2 text-sm text-slate-600 hover:bg-emerald-50"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", isFetching && "animate-spin")} />
            Refresh
          </button>
        </div>

        <div className="mt-6 flex flex-wrap gap-3">
          <select
            value={month}
            onChange={(e) => setMonth(Number(e.target.value))}
            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
          >
            {MONTHS.map((m, i) => (
              <option key={m} value={i + 1}>{m}</option>
            ))}
          </select>
          <select
            value={year}
            onChange={(e) => setYear(Number(e.target.value))}
            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
          >
            {[now.getFullYear() - 1, now.getFullYear(), now.getFullYear() + 1].map((y) => (
              <option key={y} value={y}>{y}</option>
            ))}
          </select>
          <select
            value={projectId}
            onChange={(e) => { setProjectId(e.target.value); setTeamFilter(""); }}
            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
          >
            <option value="">All projects (org-wide)</option>
            {(projects || []).map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </select>
          {canManage && (
            <>
              <select
                value={teamFilter}
                onChange={(e) => { setTeamFilter(e.target.value); setBdmFilter(""); }}
                className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
              >
                <option value="">All teams</option>
                {teams.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
              <select
                value={bdmFilter}
                onChange={(e) => setBdmFilter(e.target.value)}
                className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
              >
                <option value="">All BDMs</option>
                {assignees
                  .filter((u) => {
                    const t = teams.find((x) => String(x.id) === teamFilter);
                    return !t || !t.members.length || t.members.includes(u.id);
                  })
                  .map((u) => (
                    <option key={u.id} value={u.id}>{u.first_name || u.username} ({u.role})</option>
                  ))}
              </select>
            </>
          )}
        </div>
      </section>

      {canManage && (
        <Card>
          <h3 className="mb-3 flex items-center gap-2 font-semibold text-slate-900">
            <Plus className="h-4 w-4 text-emerald-600" /> Set target
          </h3>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <select
              value={form.user}
              onChange={(e) => setForm({ ...form, user: e.target.value })}
              className="rounded-xl border border-slate-200 px-3 py-2 text-sm"
            >
              <option value="">Select team member</option>
              {assignees.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.first_name || u.username} ({u.role})
                </option>
              ))}
            </select>
            <label className="text-xs">Confirmed orders<Input
              type="number"
              min={0}
              placeholder="Confirmed target"
              value={form.target_confirmed}
              onChange={(e) => setForm({ ...form, target_confirmed: e.target.value })}
            /></label>
            <label className="text-xs">Leads<Input
              type="number"
              min={0}
              placeholder="Leads target"
              value={form.target_leads}
              onChange={(e) => setForm({ ...form, target_leads: e.target.value })}
            /></label>
            <Button
              className="bg-emerald-600 hover:bg-emerald-700 sm:col-span-2 lg:col-span-1"
              disabled={!form.user || create.isPending || ![form.target_leads, form.target_confirmed].every(n => /^\d+$/.test(n))}
              onClick={handleCreate}
            >
              {create.isPending ? "Saving…" : "Save target"}
            </Button>
          </div>
          {(update.error || remove.error) && <p role="alert" className="mt-2 text-rose-600">{(update.error || remove.error)?.message}</p>}
          {create.isError && (
            <p className="mt-2 text-sm text-rose-600">{(create.error as Error).message}</p>
          )}
        </Card>
      )}

      {isLoading ? (
        <Card><p className="text-sm text-slate-400">Loading targets…</p></Card>
      ) : targets.length === 0 ? (
        <Card>
          <p className="text-sm text-slate-600">No targets for {MONTHS[month - 1]} {year}.</p>
          {!canManage && (
            <p className="mt-1 text-xs text-slate-400">Ask your manager to set a monthly goal.</p>
          )}
        </Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {targets.map((t) => (
            <TargetCard
              key={t.id + "-" + t.year + "-" + t.month}
              target={t}
              canManage={canManage}
              onUpdate={(data) => t.inherited ? create.mutate({
                user: t.user, project: t.project, month: t.month, year: t.year,
                target_confirmed: t.target_confirmed, target_leads: t.target_leads, ...data,
              }) : update.mutate({ id: t.id, data })}
              onDelete={() => confirm("Remove this monthly override? Earlier goals may apply again.") && remove.mutate(t.id)}
              saving={update.isPending || create.isPending}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function TargetCard({
  target, canManage, onUpdate, onDelete, saving,
}: {
  target: SalesTarget;
  canManage: boolean;
  onUpdate: (data: Partial<CreateSalesTargetData>) => void;
  onDelete: () => void;
  saving?: boolean;
}) {
  const [confirmed, setConfirmed] = useState(String(target.target_confirmed));
  const [leads, setLeads] = useState(String(target.target_leads));

  useEffect(() => {
    setConfirmed(String(target.target_confirmed));
    setLeads(String(target.target_leads));
  }, [target.target_confirmed, target.target_leads]);

  return (
    <Card className="flex flex-col gap-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h3 className="font-semibold text-slate-900">{target.user_name}</h3>
          <p className="text-xs text-slate-500">
            {MONTHS[target.month - 1]} {target.year}
            {target.project_name ? ` · ${target.project_name}` : " · Org-wide"}
          </p>
        </div>
        {target.inherited && <span className="text-xs font-semibold text-indigo-600">Carried forward</span>}
        {canManage && !target.inherited && (
          <button type="button" onClick={onDelete} className="rounded-lg p-1.5 text-rose-500 hover:bg-rose-50" title="Delete">
            <Trash2 className="h-4 w-4" />
          </button>
        )}
      </div>

      <ProgressBar
        label="Confirmed orders"
        actual={target.actual_confirmed ?? 0}
        target={target.target_confirmed}
        pct={target.confirmed_pct ?? 0}
        color="bg-emerald-500"
      />
      <ProgressBar
        label="Leads"
        actual={target.actual_leads ?? 0}
        target={target.target_leads}
        pct={target.leads_pct ?? 0}
        color="bg-blue-500"
      />

      {canManage && (
        <form className="mt-1 grid grid-cols-2 gap-2 border-t border-slate-100 pt-3 text-xs" onSubmit={e => {
          e.preventDefault();
          onUpdate({ target_confirmed: Number(confirmed), target_leads: Number(leads) });
        }}>
          <label>Confirmed orders<Input type="number" required min={0} value={confirmed} onChange={e => setConfirmed(e.target.value)} /></label>
          <label>Leads<Input type="number" required min={0} value={leads} onChange={e => setLeads(e.target.value)} /></label>
          <Button type="submit" className="col-span-2" disabled={saving || (Number(confirmed) === target.target_confirmed && Number(leads) === target.target_leads)}>Save monthly target</Button>
        </form>
      )}
    </Card>
  );
}

function ProgressBar({
  label, actual, target, pct, color,
}: {
  label: string;
  actual: number;
  target: number;
  pct: number;
  color: string;
}) {
  const width = Math.min(100, pct || 0);
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs">
        <span className="text-slate-600">{label}</span>
        <span className="font-medium text-slate-800">
          {actual} / {target || "—"} ({pct || 0}%)
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-100">
        <div className={cn("h-full rounded-full transition-all", color)} style={{ width: `${width}%` }} />
      </div>
    </div>
  );
}
