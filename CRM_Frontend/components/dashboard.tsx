"use client";

import { DashboardAction, DashboardHeading, DashboardSections } from "@/components/dashboard-layout";
import { canAccessPage } from "@/lib/nav-catalog";
import { DashboardFilters, FilterSummaryBanner } from "@/components/dashboard-filters";
import { DynamicForm, FormLabel, formInputCls, formTextareaCls } from "@/components/dynamic-form";
import { IndiaSubmissionMap } from "@/components/india-submission-map";
import { captureBrowserLocation } from "@/lib/geo";
import { hasWizardSteps } from "@/lib/form-steps";
import { validateVisibleAnswers } from "@/lib/form-rules";
import { SearchableSelect } from "@/components/searchable-select";
import {
  api,
  getProjectId,
  onProjectChange,
  setProjectId,
  type DashboardFilters as DashboardFilterState,
  type FormField,
  type LeadVisit,
  type RevisitLead,
} from "@/lib/api";
import { useLivePulse } from "@/components/live-sync";
import { cn } from "@/lib/utils";
import { Button, Input, MetricCard, Skeleton } from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  ClipboardCheck,
  Factory,
  FileText,
  History,
  IndianRupee,
  MapPin,
  Phone,
  Send,
  Target,
  TrendingUp,
  UserPlus,
  Users,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { formatINR, schemaForFill, valuesForSchema } from "@/lib/form-fields";

const COLORS = ["#7c3aed", "#2563eb", "#10b981", "#f59e0b", "#f43f5e"];
const STATUS_LABELS: Record<string, string> = {
  order_confirmed: "Order Confirmed", interested: "Interested", follow_up: "Follow Up",
  not_interested: "Not Interested", callback: "Callback",
};

type OnboardMode = "existing" | "fresh";

const emptyFreshIdentity = () => ({
  merchant_name: "",
  merchant_mobile: "",
  city: "",
  product: "",
});

function answerByLabel(schema: FormField[], answers: Record<string, unknown>, matchers: string[]): string {
  for (const f of schema || []) {
    const label = (f.label || "").toLowerCase();
    if (matchers.some((m) => label.includes(m))) {
      const v = answers[f.field_id];
      if (typeof v === "string" && v.trim()) return v.trim();
    }
  }
  return "";
}

function resolveMerchantIdentity(
  schema: FormField[],
  answers: Record<string, unknown>,
  identity: ReturnType<typeof emptyFreshIdentity>,
) {
  const merchant_name =
    identity.merchant_name.trim() ||
    answerByLabel(schema, answers, ["merchant name"]) ||
    answerByLabel(schema, answers, ["store name", "merchant store"]);
  const merchant_mobile =
    identity.merchant_mobile.trim() ||
    answerByLabel(schema, answers, ["mobile", "phone"]);
  const city =
    identity.city.trim() ||
    answerByLabel(schema, answers, ["district", "city"]);
  return { merchant_name, merchant_mobile, city };
}

export function DashboardView() {
  const { pulse } = useLivePulse();
  const qc = useQueryClient();
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: api.me });
  const { data: projects } = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [filters, setFilters] = useState<DashboardFilterState>(() => ({
    project: getProjectId() || undefined,
  }));
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["dashboard", filters],
    queryFn: () => api.dashboard(filters),
  });
  const { data: products } = useQuery({
    queryKey: ["products", filters.project],
    queryFn: () => api.products(filters.project ? Number(filters.project) : undefined),
  });
  const { data: companies } = useQuery({
    queryKey: ["merchants", filters.project],
    queryFn: () => api.merchants(filters.project ? Number(filters.project) : undefined),
  });
  const { data: myLeads } = useQuery({
    queryKey: ["leads", "workdesk", filters.project],
    queryFn: () => api.leads({ page: 1, project: filters.project ? Number(filters.project) : undefined }),
    enabled: !!filters.project,
  });

  const [selectedLead, setSelectedLead] = useState<number | null>(null);
  const [formData, setFormData] = useState<Record<string, unknown>>({});
  const [remarks, setRemarks] = useState("");
  const [assignLead, setAssignLead] = useState<RevisitLead | null>(null);
  const [activeVisit, setActiveVisit] = useState<LeadVisit | null>(null);
  const [visitModalFormData, setVisitModalFormData] = useState<Record<string, unknown>>({});
  const [visitModalRemarks, setVisitModalRemarks] = useState("");
  const [visitDate, setVisitDate] = useState("");
  const [visitRemarks, setVisitRemarks] = useState("");
  const [assignTo, setAssignTo] = useState("");
  const [onboardMode, setOnboardMode] = useState<OnboardMode>("fresh");
  const [freshIdentity, setFreshIdentity] = useState(emptyFreshIdentity);
  const [freshLeadId, setFreshLeadId] = useState<number | null>(null);
  const [freshMobileCheck, setFreshMobileCheck] = useState("");
  const [freshSubmitBanner, setFreshSubmitBanner] = useState<string | null>(null);
  const ensuringLeadRef = useRef<Promise<number> | null>(null);

  const { data: modalLead } = useQuery({
    queryKey: ["lead", activeVisit?.lead],
    queryFn: () => api.lead(activeVisit!.lead),
    enabled: !!activeVisit,
  });

  const isSupervisor = !!me && ["Manager", "TL", "Admin", "SuperAdmin"].includes(me.role);
  const { data: assignableUsers = [] } = useQuery({
    queryKey: ["users", "assignable"],
    queryFn: () => api.users(),
    enabled: isSupervisor,
  });
  const { data: teamsList = [] } = useQuery({
    queryKey: ["teams", filters.project || "all"],
    queryFn: () => api.teams(filters.project ? { project: filters.project } : undefined),
    enabled: isSupervisor,
  });
  const teamOptions = useMemo(
    () =>
      teamsList.map((t) => ({
        id: t.id,
        name: t.name,
        extra: t.project_name,
        project: t.project,
        members: t.members,
      })),
    [teamsList],
  );
  const bdmOptions = useMemo(
    () =>
      assignableUsers
        .filter((u) => ["BDM", "TL", "Manager"].includes(u.role))
        .map((u) => ({ id: u.id, name: u.first_name || u.username, extra: u.role })),
    [assignableUsers],
  );
  const isManager = me?.role === "Manager";
  const isTL = me?.role === "TL";
  const isBdm = !me || me.role === "BDM";
  const leads = useMemo(() => myLeads?.results || [], [myLeads?.results]);
  const [activeProjectId, setActiveProjectId] = useState(() => getProjectId() || "");
  const currentProject = useMemo(
    () => projects?.find((p) => String(p.id) === (filters.project || activeProjectId)),
    [projects, filters.project, activeProjectId]
  );
  const selectedLeadInfo = useMemo(
    () => leads.find((l) => l.id === selectedLead),
    [leads, selectedLead]
  );
  const leadOptions = useMemo(
    () =>
      leads.map((l) => ({
        value: String(l.id),
        label: `${l.merchant_name} — ${l.merchant_city}`,
        description: `Lead #${l.id}`,
      })),
    [leads]
  );

  // Keep filters in sync when project is switched from header / elsewhere — do NOT
  // force-reset when the user changes the filter (that was blocking other projects).
  useEffect(() => {
    return onProjectChange((id) => {
      setActiveProjectId(id);
      setFilters((f) => (f.project === id ? f : { ...f, project: id, product: "", company: "" }));
    });
  }, []);

  const onFiltersChange = (next: DashboardFilterState) => {
    const pid = next.project || getProjectId() || "";
    // Hierarchy users always stay scoped to an active project
    const scoped = { ...next, project: pid || next.project };
    if (scoped.project && scoped.project !== filters.project) {
      setProjectId(scoped.project);
      setActiveProjectId(scoped.project);
    }
    setFilters(scoped);
  };

  useEffect(() => {
    setSelectedLead(null);
    setFreshLeadId(null);
    setFreshIdentity(emptyFreshIdentity());
    setFreshMobileCheck("");
    setFreshSubmitBanner(null);
  }, [filters.project]);

  // No leads for this project → default to Fresh Direct so BDM is never stuck
  useEffect(() => {
    if (!filters.project || myLeads === undefined) return;
    if (leads.length === 0) {
      setOnboardMode("fresh");
      setSelectedLead(null);
    }
  }, [filters.project, myLeads, leads.length]);

  useEffect(() => {
    if (onboardMode !== "existing") return;
    if (leads.length && !selectedLead) setSelectedLead(leads[0].id);
  }, [leads, selectedLead, onboardMode]);

  useEffect(() => {
    if (onboardMode !== "fresh") return;
    const t = setTimeout(() => setFreshMobileCheck(freshIdentity.merchant_mobile.trim()), 400);
    return () => clearTimeout(t);
  }, [freshIdentity.merchant_mobile, onboardMode]);

  const projectNum = filters.project ? Number(filters.project) : 0;

  const { data: freshDuplicateCheck } = useQuery({
    queryKey: ["check-duplicate", "fresh", projectNum, freshMobileCheck],
    queryFn: () => api.checkDuplicate({ mobile: freshMobileCheck, project: projectNum || undefined }),
    enabled:
      onboardMode === "fresh" &&
      !freshLeadId &&
      !!projectNum &&
      freshMobileCheck.replace(/\D/g, "").length >= 10,
  });

  const fillSchema = useMemo(
    () => schemaForFill(data?.project_form?.schema, data?.project_form?.enable_collection),
    [data?.project_form?.schema, data?.project_form?.enable_collection],
  );

  useEffect(() => {
    setVisitModalFormData(valuesForSchema(fillSchema, modalLead?.custom_data as Record<string, unknown>));
  }, [modalLead, fillSchema]);

  useEffect(() => {
    if (activeVisit) setVisitModalRemarks("");
  }, [activeVisit]);

  const ensureFreshLead = async (): Promise<number> => {
    if (selectedLead) return selectedLead;
    if (freshLeadId) return freshLeadId;
    if (ensuringLeadRef.current) return ensuringLeadRef.current;

    const run = (async () => {
      if (!projectNum) throw new Error("Select a project before Fresh Direct Onboarding");
      const resolved = resolveMerchantIdentity(fillSchema, formData, freshIdentity);
      if (!resolved.merchant_name) {
        throw new Error("Enter merchant name above (or in the form) before continuing");
      }
      if (resolved.merchant_mobile.replace(/\D/g, "").length < 10) {
        throw new Error("Enter a valid 10-digit mobile number above (or in the form)");
      }
      setFreshIdentity((f) => ({
        ...f,
        merchant_name: resolved.merchant_name,
        merchant_mobile: resolved.merchant_mobile,
        city: resolved.city || f.city,
      }));

      const check = await api.checkDuplicate({
        mobile: resolved.merchant_mobile,
        project: projectNum,
      });
      let force = false;
      if (check.duplicate) {
        const ok = confirm(
          `This mobile already has ${check.count} lead(s) in this project. Create another anyway?`,
        );
        if (!ok) throw new Error("Duplicate mobile — cancelled");
        force = true;
      }

      const lead = await api.createLead({
        project: projectNum,
        merchant_name: resolved.merchant_name,
        merchant_mobile: resolved.merchant_mobile,
        city: resolved.city || undefined,
        product: freshIdentity.product ? Number(freshIdentity.product) : null,
        notes: "Fresh direct onboarding",
        force,
      });
      setFreshLeadId(lead.id);
      setSelectedLead(lead.id);
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      return lead.id;
    })();

    ensuringLeadRef.current = run;
    try {
      return await run;
    } finally {
      ensuringLeadRef.current = null;
    }
  };

  const submitForm = useMutation({
    mutationFn: async () => {
      if (!hasWizardSteps(fillSchema)) {
        const errors = validateVisibleAnswers(fillSchema, formData);
        if (errors.length) throw new Error(errors.join(", "));
      }
      const loc = await captureBrowserLocation();
      if (onboardMode === "fresh" && !freshLeadId && !selectedLead) {
        if (!projectNum) throw new Error("Select a project before Fresh Direct Onboarding");
        const resolved = resolveMerchantIdentity(fillSchema, formData, freshIdentity);
        if (!resolved.merchant_name) {
          throw new Error("Enter merchant name above (or in the form) before continuing");
        }
        if (resolved.merchant_mobile.replace(/\D/g, "").length < 10) {
          throw new Error("Enter a valid 10-digit mobile number above (or in the form)");
        }
        const check = await api.checkDuplicate({
          mobile: resolved.merchant_mobile,
          project: projectNum,
        });
        let force = false;
        if (check.duplicate) {
          const ok = confirm(
            `This mobile already has ${check.count} lead(s) in this project. Create another anyway?`,
          );
          if (!ok) throw new Error("Duplicate mobile — cancelled");
          force = true;
        }
        const createdLead = await api.createLead({
          project: projectNum,
          merchant_name: resolved.merchant_name,
          merchant_mobile: resolved.merchant_mobile,
          city: resolved.city || undefined,
          product: freshIdentity.product ? Number(freshIdentity.product) : null,
          notes: "Fresh direct onboarding",
          fresh_direct: true,
          force,
          answers: formData,
          remarks,
          location: loc,
        });
        return {
          id: createdLead.id,
          lead: createdLead.id,
          answer_count: Object.values(formData || {}).filter((v) => v !== null && v !== "" && v !== undefined).length,
          answers: createdLead.custom_data || formData,
          verification_work_id: undefined,
        };
      }
      const leadId = selectedLead || freshLeadId;
      if (!leadId) throw new Error("Select a lead, or switch to Fresh Direct and enter merchant details");
      return api.submitForm(leadId, formData, {
        visit_id: data?.upcoming_visits?.find((v) => v.lead === leadId)?.id,
        remarks,
        location: loc,
      });
    },
    onSuccess: (sub) => {
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["visits"] });
      qc.invalidateQueries({ queryKey: ["admin-dashboard"] });
      qc.invalidateQueries({ queryKey: ["verification-works"] });
      qc.invalidateQueries({ queryKey: ["verification-summary"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
      qc.invalidateQueries({ queryKey: ["form-submissions-recent"] });
      setRemarks("");
      if (onboardMode === "fresh") {
        const count = sub?.answer_count != null ? ` (${sub.answer_count} fields)` : "";
        setFreshSubmitBanner(`Form submitted — saved to database${count}. Ready for the next merchant.`);
        setFreshIdentity(emptyFreshIdentity());
        setFreshMobileCheck("");
        setFreshLeadId(null);
        setSelectedLead(null);
        setFormData({});
      } else if (sub?.answers) {
        setFormData(valuesForSchema(fillSchema, sub.answers));
      }
    },
  });

  const resetFreshStrip = () => {
    setFreshIdentity(emptyFreshIdentity());
    setFreshMobileCheck("");
    setFreshLeadId(null);
    setSelectedLead(null);
    setFormData({});
    setRemarks("");
    setFreshSubmitBanner(null);
    submitForm.reset();
  };

  const switchOnboardMode = (mode: OnboardMode) => {
    setOnboardMode(mode);
    submitForm.reset();
    setFreshSubmitBanner(null);
    if (mode === "fresh") {
      setSelectedLead(freshLeadId);
      if (!freshLeadId) {
        setFormData({});
        setRemarks("");
      }
    } else {
      setSelectedLead(leads[0]?.id ?? null);
    }
  };

  const submitVisitModal = useMutation({
    mutationFn: async () => {
      if (!hasWizardSteps(fillSchema)) {
        const errors = validateVisibleAnswers(fillSchema, visitModalFormData);
        if (errors.length) throw new Error(errors.join(", "));
      }
      const loc = await captureBrowserLocation();
      return api.submitForm(activeVisit!.lead, visitModalFormData, {
        visit_id: activeVisit!.id,
        remarks: visitModalRemarks,
        location: loc,
      });
    },
    onSuccess: (sub) => {
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["visits"] });
      qc.invalidateQueries({ queryKey: ["admin-dashboard"] });
      qc.invalidateQueries({ queryKey: ["verification-works"] });
      qc.invalidateQueries({ queryKey: ["verification-summary"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
      qc.invalidateQueries({ queryKey: ["form-submissions-recent"] });
      if (sub?.answers) setVisitModalFormData(valuesForSchema(fillSchema, sub.answers));
      setActiveVisit(null);
      setVisitModalRemarks("");
    },
  });

  const resetDashboardSubmitRef = useRef<() => void>(() => undefined);
  resetDashboardSubmitRef.current = submitForm.reset;
  useEffect(() => {
    // Fresh Direct: never wipe in-progress answers when a lead is auto-created mid-fill
    if (onboardMode === "fresh") return;
    const lead = leads.find((l) => l.id === selectedLead);
    setFormData(valuesForSchema(fillSchema, lead?.custom_data as Record<string, unknown>));
    resetDashboardSubmitRef.current();
  }, [selectedLead, leads, fillSchema, onboardMode]);

  const assignVisit = useMutation({
    mutationFn: () =>
      api.createVisit({
        lead: assignLead!.id,
        assigned_to: Number(assignTo) || assignLead!.bdm_id,
        scheduled_date: visitDate,
        visit_type: "revisit",
        remarks: visitRemarks,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      setAssignLead(null);
      setVisitDate("");
      setVisitRemarks("");
    },
  });

  if (isError && !data) {
    return (
      <div role="alert" className="rounded-xl border border-rose-200 bg-white p-6 dark:border-rose-900 dark:bg-slate-900">
        <p className="font-semibold">Could not load dashboard</p>
        <Button className="mt-3" variant="outline" onClick={() => refetch()}>Retry</Button>
      </div>
    );
  }

  if (isLoading || !data) {
    return <DashboardSkeleton />;
  }

  const disposition = (data.disposition || []).map((d) => ({
    name: STATUS_LABELS[d.status] || d.status, value: d.count,
  }));
  const leaderboard = (data.leaderboard || []).map((l) => ({
    name: l.bdm__first_name || l.bdm__username, confirmed: l.confirmed,
  }));

  return (
    <div className="mx-auto max-w-[1200px] space-y-4">
      <DashboardHeading
        context={<>{currentProject?.name || "Project dashboard"}{pulse ? " · Live update" : ""}</>}
        title={isManager ? "Manager dashboard" : isTL ? "Team lead dashboard" : isBdm ? "My dashboard" : "Operations dashboard"}
        description={isSupervisor ? "Track team performance, review follow-ups and check upcoming visits." : "Review project performance and manage your daily merchant work."}
        actions={me && <>
          {canAccessPage(me.role, "follow-ups", me.allowed_pages) && (
            <DashboardAction href="/follow-ups" primary>Follow-ups {(data.overdue_follow_ups ?? 0) > 0 ? `(${data.overdue_follow_ups} overdue)` : ""}</DashboardAction>
          )}
          {canAccessPage(me.role, "visits", me.allowed_pages) && <DashboardAction href="/visits">Visits</DashboardAction>}
          {canAccessPage(me.role, "team", me.allowed_pages) && <DashboardAction href="/team">Team</DashboardAction>}
        </>}
      />

      <DashboardSections sections={[
        { id: "performance", label: "Performance" },
        ...(isSupervisor || isBdm ? [{ id: "analytics", label: "Analytics" }] : []),
        { id: "visit-form", label: "Visit form" },
        { id: "india-map", label: "India map" },
        { id: "activity", label: "Activity" },
      ]} />

      {/* Filters */}
      <DashboardFilters
              compact
        filters={filters}
        onChange={onFiltersChange}
        showManager={false}
        showTeam={isManager || isTL}
        showBdm={isManager || isTL}
        showStatus
        allowAllProjects={false}
        projects={(projects || []).filter((p) => p.is_active).map((p) => ({ id: p.id, name: p.name }))}
        products={(products || []).map((p) => ({ id: p.id, name: p.name, extra: p.project_name }))}
        companies={(companies || []).map((c) => ({ id: c.id, name: c.name, extra: c.city }))}
        teams={teamOptions}
        bdms={bdmOptions}
      />
      <FilterSummaryBanner summary={data?.filter_summary} />

      <section id="performance" className="scroll-mt-24">
        <SectionHeading
          title={
            isManager
              ? "Team performance"
              : isTL
                ? "Squad snapshot"
                : data?.filter_summary?.project_name
                  ? `${data.filter_summary.project_name} Performance`
                  : "My performance"
          }
          subtitle={
            isManager
              ? "Leads and conversion across your reporting hierarchy"
              : isTL
                ? "Your squad scope for this project"
                : "Your assigned project metrics"
          }
        />
        <div className="mt-3 grid gap-3 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-3">
          <MetricCard label="Total Leads" value={data.total_leads} icon={Target} variant="slate" pulse={pulse} hint="In your scope" />
          <MetricCard label="Confirmed orders" value={data.orders_confirmed} icon={CheckCircle2} variant="emerald" pulse={pulse} />
          <MetricCard label="Companies" value={data.total_companies ?? 0} icon={Factory} variant="blue" accent="text-blue-700" pulse={pulse} />
          <MetricCard label="Products" value={data.total_products ?? 0} icon={FileText} variant="violet" accent="text-violet-700" pulse={pulse} />
          <MetricCard label="Forms Today" value={data.forms_filled_today} icon={FileText} variant="violet" accent="text-violet-700" pulse={pulse} />
          <MetricCard label="Verify open" value={data.verification_summary?.open ?? 0} icon={ClipboardCheck} variant="amber" accent="text-amber-700" pulse={pulse} hint="Docs awaiting assign / complete" />
          <MetricCard label="Conversion" value={`${data.conversion_rate}%`} icon={TrendingUp} variant="emerald" accent="text-emerald-700" pulse={pulse} />
        </div>
        {data.money_metrics?.has_money && (
          <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {data.money_metrics.metrics.map((m) => (
              <MetricCard
                key={m.role}
                label={m.label}
                value={formatINR(m.total)}
                icon={IndianRupee}
                variant={m.role === "pending_amount" ? "amber" : m.role === "collection" ? "emerald" : "blue"}
                accent={m.role === "pending_amount" ? "text-amber-700" : m.role === "collection" ? "text-emerald-700" : "text-blue-700"}
                pulse={pulse}
                hint="From tagged form amount fields"
              />
            ))}
          </div>
        )}
      </section>

      {(isManager || isTL) && (data.company_stats?.length || data.product_stats?.length) ? (
        <div className="grid gap-4 lg:grid-cols-2">
          {!!data.company_stats?.length && (
            <KpiTable title="Companies" rows={data.company_stats} columns={["name", "city", "lead_count", "confirmed_count", "conversion"]} />
          )}
          {!!data.product_stats?.length && (
            <KpiTable title="Products" rows={data.product_stats} columns={["name", "lead_count", "confirmed_count", "conversion"]} />
          )}
        </div>
      ) : null}

      {/* Manager/TL: analytics before form; BDM: form first */}
      {(isManager || isTL) && (
        <section id="analytics" className="scroll-mt-24">
          <SectionHeading title="Analytics" subtitle="Disposition and BDM leaderboard in your hierarchy" />
          <div className="mt-3 grid gap-4 lg:grid-cols-2">
            <ChartCard title="Lead Disposition" subtitle="Status distribution across pipeline">
              {disposition.length ? (
                <ResponsiveContainer width="100%" height={220}>
                  <PieChart>
                    <Pie data={disposition} dataKey="value" nameKey="name" cx="50%" cy="50%" innerRadius={50} outerRadius={80} paddingAngle={3}>
                      {disposition.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
                    </Pie>
                    <Tooltip contentStyle={{ borderRadius: 12, border: "1px solid #e2e8f0" }} />
                  </PieChart>
                </ResponsiveContainer>
              ) : (
                <p className="py-12 text-center text-sm text-slate-400">No disposition data yet</p>
              )}
            </ChartCard>
            <ChartCard title="BDM Leaderboard" subtitle="Orders confirmed by team member">
              {leaderboard.length ? (
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={leaderboard} barSize={28}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                    <XAxis dataKey="name" tick={{ fontSize: 11, fill: "#64748b" }} axisLine={false} tickLine={false} />
                    <YAxis tick={{ fontSize: 11, fill: "#64748b" }} axisLine={false} tickLine={false} />
                    <Tooltip contentStyle={{ borderRadius: 12, border: "1px solid #e2e8f0" }} />
                    <Bar dataKey="confirmed" fill={isManager ? "#059669" : "#d97706"} radius={[8, 8, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <p className="py-12 text-center text-sm text-slate-400">No leaderboard data yet</p>
              )}
            </ChartCard>
          </div>
        </section>
      )}

      <div className="mx-auto grid max-w-none items-start gap-4 lg:grid-cols-[minmax(0,1fr)_280px]">
        {/* Main workdesk */}
        <div id="visit-form" className="min-w-0 space-y-4 scroll-mt-24">
          <SectionHeading
            title={isManager ? "Optional visit form" : isTL ? "Visit / onboarding form" : "Onboarding Form"}
            subtitle={
              isManager
                ? "Managers usually coach the team — fill a form only when needed"
                : isTL
                  ? "Complete forms for your squad visits — existing lead or Fresh Direct"
                  : "Pick an existing lead, or use Fresh Direct when no lead is assigned yet"
            }
          />

          {data.project_form ? (
            <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
              {/* Form header */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3.5 dark:border-slate-700 sm:px-5">
                <div className="flex min-w-0 items-center gap-3">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-50 dark:bg-blue-500/15">
                    <FileText className="h-4 w-4 text-blue-600 dark:text-blue-300" />
                  </div>
                  <div className="min-w-0">
                    <h2 className="truncate text-[15px] font-bold text-slate-900 dark:text-slate-50">{data.project_form.title}</h2>
                    <p className="truncate text-[12px] text-slate-500 dark:text-slate-400">{data.project_form.project_name}</p>
                  </div>
                </div>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200/80 bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                  Live
                </span>
              </div>

              {/* Onboarding mode: Fresh Direct (default) or existing lead */}
              <div className="border-b border-slate-200 px-4 py-4 dark:border-slate-700 sm:px-5">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <FormLabel>How are you onboarding?</FormLabel>
                  <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 dark:border-slate-600 dark:bg-slate-950/60">
                    <button
                      type="button"
                      onClick={() => switchOnboardMode("fresh")}
                      className={cn(
                        "rounded-md px-3 py-1.5 text-[12px] font-semibold transition",
                        onboardMode === "fresh"
                          ? "bg-white text-slate-900 shadow-sm dark:bg-slate-800 dark:text-slate-50"
                          : "text-slate-500 hover:text-slate-700 dark:text-slate-400",
                      )}
                    >
                      Fresh Direct
                    </button>
                    <button
                      type="button"
                      onClick={() => switchOnboardMode("existing")}
                      className={cn(
                        "rounded-md px-3 py-1.5 text-[12px] font-semibold transition",
                        onboardMode === "existing"
                          ? "bg-white text-slate-900 shadow-sm dark:bg-slate-800 dark:text-slate-50"
                          : "text-slate-500 hover:text-slate-700 dark:text-slate-400",
                      )}
                    >
                      Existing lead
                    </button>
                  </div>
                </div>

                {onboardMode === "existing" ? (
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
                    <div className="min-w-0 flex-1">
                      <FormLabel>Select Lead / Merchant</FormLabel>
                      <SearchableSelect
                        value={selectedLead ? String(selectedLead) : ""}
                        onChange={(val) => setSelectedLead(val ? Number(val) : null)}
                        options={leadOptions}
                        placeholder={leads.length ? "Search merchant name or city..." : "No leads yet — use Fresh Direct"}
                        searchPlaceholder="Type merchant name, city or lead #..."
                        emptyText="No matching leads found"
                      />
                    </div>
                    {selectedLeadInfo && (
                      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[12px] dark:border-slate-600 dark:bg-slate-950/60 sm:mb-0.5">
                        <span className="inline-flex items-center gap-1 font-medium text-slate-700 dark:text-slate-200">
                          <MapPin className="h-3 w-3 text-slate-400" />
                          {selectedLeadInfo.merchant_city || "—"}
                        </span>
                        <span className="text-slate-400">·</span>
                        <span className="tabular-nums text-slate-500 dark:text-slate-400">#{selectedLeadInfo.id}</span>
                        {selectedLeadInfo.status_display && (
                          <>
                            <span className="text-slate-400">·</span>
                            <span className="text-slate-500 dark:text-slate-400">{selectedLeadInfo.status_display}</span>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="space-y-3">
                    {freshSubmitBanner && (
                      <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200">
                        {freshSubmitBanner}
                        {" "}
                        <Link href="/verification" className="font-semibold underline">
                          Open verification desk
                        </Link>
                      </div>
                    )}
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-[12px] text-slate-500 dark:text-slate-400">
                        No lead select needed — fill merchant contact + form, then Submit. Lead is created automatically.
                      </p>
                      {freshLeadId ? (
                        <div className="flex items-center gap-2">
                          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-600 px-2 py-0.5 text-[11px] font-bold text-white">
                            Fresh · #{freshLeadId}
                          </span>
                          <button
                            type="button"
                            onClick={resetFreshStrip}
                            className="text-[12px] font-semibold text-blue-600 hover:underline dark:text-blue-300"
                          >
                            New merchant
                          </button>
                        </div>
                      ) : null}
                    </div>
                    {!projectNum ? (
                      <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
                        Select a project first to use Fresh Direct Onboarding.
                      </p>
                    ) : (
                      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                        <div className="sm:col-span-2 lg:col-span-1">
                          <FormLabel required>Merchant name</FormLabel>
                          <Input
                            className={formInputCls}
                            placeholder="Store / merchant name"
                            value={freshIdentity.merchant_name}
                            onChange={(e) => {
                              setFreshSubmitBanner(null);
                              setFreshIdentity((f) => ({ ...f, merchant_name: e.target.value }));
                            }}
                          />
                        </div>
                        <div>
                          <FormLabel required>Mobile</FormLabel>
                          <Input
                            className={formInputCls}
                            placeholder="+91 98765 43210"
                            value={freshIdentity.merchant_mobile}
                            onChange={(e) => {
                              setFreshSubmitBanner(null);
                              setFreshIdentity((f) => ({ ...f, merchant_mobile: e.target.value }));
                            }}
                          />
                          {freshDuplicateCheck?.duplicate && (
                            <p className="mt-1 text-[11px] text-amber-600 dark:text-amber-300">
                              Mobile already has {freshDuplicateCheck.count} lead(s) — submit will confirm.
                            </p>
                          )}
                        </div>
                        <div>
                          <FormLabel>City</FormLabel>
                          <Input
                            className={formInputCls}
                            placeholder="City / district"
                            value={freshIdentity.city}
                            onChange={(e) => setFreshIdentity((f) => ({ ...f, city: e.target.value }))}
                          />
                        </div>
                        <div>
                          <FormLabel>Product</FormLabel>
                          <select
                            className={formInputCls}
                            value={freshIdentity.product}
                            onChange={(e) => setFreshIdentity((f) => ({ ...f, product: e.target.value }))}
                          >
                            <option value="">Optional</option>
                            {(products || []).map((p) => (
                              <option key={p.id} value={p.id}>{p.name}</option>
                            ))}
                          </select>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Fields + submit — Fresh mode opens form without selecting a lead */}
              {onboardMode === "fresh" || selectedLead ? (
                <div className="px-4 py-4 sm:px-5 sm:py-5">
                  <SectionDivider label="Form Details" />
                  <DynamicForm
                    schema={fillSchema}
                    values={formData}
                    onChange={setFormData}
                    leadId={selectedLead ?? undefined}
                    projectId={projectNum || undefined}
                    ensureLeadId={onboardMode === "fresh" ? () => ensureFreshLead() : undefined}
                    onSubmit={() => submitForm.mutate()}
                    submitLabel={submitForm.isPending ? "Submitting…" : "Submit & Complete"}
                    submitting={submitForm.isPending}
                  />

                  {(submitForm.isError || submitVisitModal.isError) && (
                    <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200">
                      {(submitForm.error as Error)?.message || (submitVisitModal.error as Error)?.message || "Submit failed"}
                    </div>
                  )}
                  {submitForm.isSuccess && onboardMode === "existing" && (
                    <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200">
                      Form submitted — saved to database
                      {submitForm.data?.answer_count != null ? ` (${submitForm.data.answer_count} fields)` : ""}.
                      {submitForm.data?.verification_work_id ? (
                        <>
                          {" "}
                          <Link href="/verification" className="font-semibold underline">
                            Open verification desk
                          </Link>
                        </>
                      ) : null}
                    </div>
                  )}

                  <div className="mt-5 space-y-3 border-t border-slate-200 pt-4 dark:border-slate-700">
                    <FormLabel>Visit Remarks</FormLabel>
                    <textarea
                      className={formTextareaCls}
                      rows={3}
                      placeholder="Notes from this visit — follow-ups, feedback, next steps…"
                      value={remarks}
                      onChange={(e) => setRemarks(e.target.value)}
                    />
                    {!hasWizardSteps(fillSchema) && (
                    <div className="flex flex-wrap items-center justify-end gap-2">
                      <Button
                        onClick={() => submitForm.mutate()}
                        disabled={submitForm.isPending || (onboardMode === "fresh" && !projectNum)}
                        className="h-10 gap-2 rounded-lg bg-blue-600 px-5 text-sm font-semibold hover:bg-blue-700"
                      >
                        <Send className="h-3.5 w-3.5" />
                        {submitForm.isPending ? "Submitting…" : "Submit & Complete"}
                      </Button>
                    </div>
                    )}
                  </div>
                </div>
              ) : (
                <p className="px-5 py-10 text-center text-sm text-slate-400">
                  Select a lead, or switch to Fresh Direct Onboarding.
                </p>
              )}
            </div>
          ) : (
            <EmptyState
              icon={FileText}
              title="No form published yet"
              description="Your admin hasn't published a form for this project."
              action={isSupervisor ? <Link href="/admin/forms" className="text-sm font-medium text-blue-600 hover:underline dark:text-blue-300">Build form in Admin →</Link> : undefined}
            />
          )}

          {isSupervisor && data.revisit_leads.length > 0 && (
            <Panel title="Assign Next Visit" icon={UserPlus} subtitle="Previously visited leads — schedule re-visit">
              <div className="space-y-2">
                {data.revisit_leads.slice(0, 6).map((l) => (
                  <div key={l.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 px-3.5 py-2.5 transition hover:border-blue-300 dark:border-slate-700 dark:hover:border-blue-500/40">
                    <div>
                      <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">{l.merchant_name}</p>
                      <p className="text-xs text-slate-500">{l.merchant_city} · BDM: {l.bdm_name} · Last: {l.last_visit || "—"}</p>
                    </div>
                    <Button variant="outline" className="text-xs" onClick={() => { setAssignLead(l); setAssignTo(String(l.bdm_id)); }}>
                      Assign Visit
                    </Button>
                  </div>
                ))}
              </div>
            </Panel>
          )}

          {isSupervisor && data.team_form_activity.length > 0 && (
            <Panel title="Team Form Activity Today" icon={Users}>
              <div className="divide-y divide-slate-100 dark:divide-slate-800">
                {data.team_form_activity.map((s) => (
                  <div key={s.id} className="flex items-center justify-between py-2.5 text-sm">
                    <div>
                      <p className="font-medium text-slate-900 dark:text-slate-100">{s.lead_name}</p>
                      <p className="text-xs text-slate-500">by {s.submitted_by_name}</p>
                    </div>
                    <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs text-slate-500 dark:bg-slate-800 dark:text-slate-400">
                      {new Date(s.submitted_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}
                    </span>
                  </div>
                ))}
              </div>
            </Panel>
          )}

          {isBdm && (
            <section id="analytics" className="scroll-mt-24">
              <SectionHeading title="Analytics" subtitle="Your disposition and confirmation trend" />
              <div className="mt-3 grid gap-4 lg:grid-cols-2">
                <ChartCard title="Lead Disposition" subtitle="Status distribution across pipeline">
                  {disposition.length ? (
                    <ResponsiveContainer width="100%" height={220}>
                      <PieChart>
                        <Pie data={disposition} dataKey="value" nameKey="name" cx="50%" cy="50%" innerRadius={50} outerRadius={80} paddingAngle={3}>
                          {disposition.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
                        </Pie>
                        <Tooltip contentStyle={{ borderRadius: 12, border: "1px solid #e2e8f0" }} />
                      </PieChart>
                    </ResponsiveContainer>
                  ) : (
                    <p className="py-12 text-center text-sm text-slate-400">No disposition data yet</p>
                  )}
                </ChartCard>
                <ChartCard title="My confirmations" subtitle="Orders confirmed in your scope">
                  {leaderboard.length ? (
                    <ResponsiveContainer width="100%" height={220}>
                      <BarChart data={leaderboard} barSize={28}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                        <XAxis dataKey="name" tick={{ fontSize: 11, fill: "#64748b" }} axisLine={false} tickLine={false} />
                        <YAxis tick={{ fontSize: 11, fill: "#64748b" }} axisLine={false} tickLine={false} />
                        <Tooltip contentStyle={{ borderRadius: 12, border: "1px solid #e2e8f0" }} />
                        <Bar dataKey="confirmed" fill="#2563eb" radius={[8, 8, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  ) : (
                    <p className="py-12 text-center text-sm text-slate-400">No leaderboard data yet</p>
                  )}
                </ChartCard>
              </div>
            </section>
          )}

          <div id="india-map" className="scroll-mt-24">
            <IndiaSubmissionMap pins={data.submission_pins || []} />
          </div>
        </div>

        {/* Right sidebar — fixed width rail */}
        <aside id="activity" className="space-y-3 scroll-mt-24 lg:sticky lg:top-24" aria-label="Dashboard activity">
          <Panel title="Next Visit" icon={CalendarClock} featured>
            {data.next_visit ? (
              <button
                type="button"
                onClick={() => setActiveVisit(data.next_visit)}
                className="group w-full text-left"
              >
                <div className="rounded-lg border border-slate-200 p-3 transition group-hover:border-blue-400 dark:border-slate-700 dark:group-hover:border-blue-500/50">
                  <p className="truncate text-sm font-bold text-slate-900 dark:text-slate-50">{data.next_visit.lead_name}</p>
                  <p className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                    <MapPin className="h-3 w-3" />
                    {data.next_visit.merchant_city}
                  </p>
                  <p className="mt-1.5 inline-flex rounded-md bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                    {data.next_visit.scheduled_date}
                  </p>
                  <span className="mt-2.5 inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-[12px] font-semibold text-white transition group-hover:bg-blue-700">
                    Open Visit Form
                    <ArrowRight className="h-3.5 w-3.5" />
                  </span>
                </div>
              </button>
            ) : (
              <EmptyMini icon={CalendarClock} text="No upcoming visits scheduled" />
            )}
          </Panel>

          <Panel title="Upcoming Visits" icon={ClipboardCheck} badge={data.upcoming_visits.length}>
            <div className="max-h-52 space-y-1 overflow-y-auto pr-0.5">
              {data.upcoming_visits.length ? data.upcoming_visits.map((v) => (
                <VisitRow key={v.id} visit={v} onSelect={() => setActiveVisit(v)} />
              )) : <EmptyMini icon={ClipboardCheck} text="No visits in queue" />}
            </div>
          </Panel>

          {data.recent_submissions.length > 0 && (
            <Panel title="Form History" icon={History} badge={data.recent_submissions.length}>
              <div className="max-h-52 space-y-1 overflow-y-auto pr-0.5">
                {data.recent_submissions.map((s) => (
                  <Link
                    key={s.id}
                    href={`/leads?lead=${s.lead}`}
                    className="group flex items-start gap-2 rounded-lg border border-slate-200 px-2.5 py-2 transition hover:border-blue-300 dark:border-slate-700 dark:hover:border-blue-500/40"
                  >
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[13px] font-semibold text-slate-900 group-hover:text-blue-700 dark:text-slate-100 dark:group-hover:text-blue-300">{s.lead_name}</p>
                      <p className="text-[11px] text-slate-500">{s.submitted_by_name}{s.answer_count ? ` · ${s.answer_count} fields` : ""}</p>
                      {(s.answer_preview || []).length > 0 && (
                        <div className="mt-1 space-y-0.5">
                          {s.answer_preview!.slice(0, 3).map((a) => (
                            <p key={a.field_id} className="truncate text-[10px] text-slate-500">
                              <span className="font-medium text-slate-600 dark:text-slate-400">{a.label}:</span> {a.value}
                            </p>
                          ))}
                        </div>
                      )}
                      <p className="mt-0.5 text-[10px] text-slate-400">{new Date(s.submitted_at).toLocaleString()}</p>
                    </div>
                    <ArrowRight className="mt-1 h-3.5 w-3.5 shrink-0 text-slate-300 opacity-0 transition group-hover:opacity-100" />
                  </Link>
                ))}
              </div>
            </Panel>
          )}

          <div className="grid grid-cols-2 gap-2">
            <Link href="/leads" className="flex items-center justify-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-center text-[12px] font-semibold text-white transition hover:bg-blue-700">
              <Target className="h-3.5 w-3.5" />
              All Leads
            </Link>
            <Link href="/leads?overdue=1" className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-center text-[12px] font-semibold text-slate-700 transition hover:border-amber-300 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:border-amber-500/40">
              <Phone className="h-3.5 w-3.5 text-amber-600" />
              Overdue
            </Link>
          </div>
        </aside>
      </div>

      {/* Visit form modal */}
      {activeVisit && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm">
          <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-2xl">
            <div className="border-b border-slate-200 px-6 py-5 dark:border-slate-700 dark:bg-slate-900">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h3 className="truncate text-lg font-bold text-slate-900 dark:text-slate-50">{activeVisit.lead_name}</h3>
                  <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-500">
                    <span className="flex items-center gap-1"><MapPin className="h-3.5 w-3.5" />{activeVisit.merchant_city}</span>
                    <span className="font-medium text-blue-600 dark:text-blue-300">{activeVisit.scheduled_date}</span>
                    <span className="rounded-full bg-blue-100 px-2 py-0.5 text-xs font-medium capitalize text-blue-700 dark:bg-blue-500/20 dark:text-blue-300">
                      {activeVisit.visit_type.replace("_", " ")}
                    </span>
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setActiveVisit(null)}
                  className="rounded-xl p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
                  aria-label="Close"
                >
                  <span className="text-xl leading-none">&times;</span>
                </button>
              </div>
              {activeVisit.remarks && (
                <p className="mt-3 rounded-xl border border-slate-100 bg-white p-3 text-xs text-slate-600">{activeVisit.remarks}</p>
              )}
            </div>
            <div className="flex-1 overflow-y-auto">
              {data.project_form ? (
                <div className="divide-y divide-slate-100">
                  <div className="px-6 py-6">
                    <SectionDivider label="Form Details" />
                    <DynamicForm
                      schema={fillSchema}
                      values={visitModalFormData}
                      onChange={setVisitModalFormData}
                      leadId={activeVisit?.lead}
                      onSubmit={() => submitVisitModal.mutate()}
                      submitLabel={submitVisitModal.isPending ? "Submitting..." : "Submit & Complete"}
                      submitting={submitVisitModal.isPending}
                    />
                    {submitVisitModal.isError && (
                      <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
                        {(submitVisitModal.error as Error)?.message || "Submit failed"}
                      </div>
                    )}
                  </div>
                  <div className="bg-slate-50/60 px-6 py-5">
                    <FormLabel>Visit Remarks</FormLabel>
                    <textarea
                      className={formTextareaCls}
                      rows={3}
                      placeholder="Add notes from this visit..."
                      value={visitModalRemarks}
                      onChange={(e) => setVisitModalRemarks(e.target.value)}
                    />
                  </div>
                </div>
              ) : (
                <p className="p-6 text-sm text-slate-500">No form published for this project yet.</p>
              )}
            </div>
            <div className="flex flex-wrap gap-2 border-t border-slate-100 bg-white px-6 py-4">
              {data.project_form && !hasWizardSteps(fillSchema) && (
                <Button
                  onClick={() => submitVisitModal.mutate()}
                  disabled={submitVisitModal.isPending}
                  className="h-11 gap-2 bg-blue-600 hover:bg-blue-700"
                >
                  <Send className="h-4 w-4" />
                  {submitVisitModal.isPending ? "Submitting..." : "Submit & Complete"}
                </Button>
              )}
              <Button variant="outline" className="h-11" onClick={() => setActiveVisit(null)}>Close</Button>
            </div>
          </div>
        </div>
      )}

      {assignLead && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm">
          <div className="w-full max-w-md rounded-3xl border border-slate-200 bg-white p-6 shadow-2xl">
            <h3 className="text-lg font-bold text-slate-900">Assign Next Visit</h3>
            <p className="mt-1 text-sm text-slate-500">{assignLead.merchant_name} — {assignLead.merchant_city}</p>
            <div className="mt-4 space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">Assign to</label>
                {assignableUsers.length > 0 ? (
                  <select
                    value={assignTo}
                    onChange={(e) => setAssignTo(e.target.value)}
                    className="h-10 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm outline-none focus:border-blue-500"
                  >
                    <option value="">Select team member...</option>
                    {assignableUsers.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.first_name || u.username} ({u.role})
                      </option>
                    ))}
                  </select>
                ) : (
                  <Input value={assignTo} onChange={(e) => setAssignTo(e.target.value)} placeholder="BDM user id" />
                )}
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">Visit Date</label>
                <Input type="date" value={visitDate} onChange={(e) => setVisitDate(e.target.value)} />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-600">Remarks</label>
                <textarea
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-violet-400"
                  rows={2}
                  value={visitRemarks}
                  onChange={(e) => setVisitRemarks(e.target.value)}
                  placeholder="Reason for re-visit..."
                />
              </div>
            </div>
            <div className="mt-5 flex gap-2">
              <Button onClick={() => assignVisit.mutate()} disabled={!visitDate || assignVisit.isPending} className="bg-blue-600 hover:bg-blue-700">
                {assignVisit.isPending ? "Assigning..." : "Assign Visit"}
              </Button>
              <Button variant="outline" onClick={() => setAssignLead(null)}>Cancel</Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function SectionHeading({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div>
      <h3 className="text-base font-bold text-slate-900">{title}</h3>
      {subtitle && <p className="mt-0.5 text-sm text-slate-500">{subtitle}</p>}
    </div>
  );
}

function SectionDivider({ label }: { label: string }) {
  return (
    <div className="mb-4 flex items-center gap-3">
      <span className="text-[11px] font-bold uppercase tracking-widest text-slate-400 dark:text-slate-500">{label}</span>
      <div className="h-px flex-1 bg-slate-200 dark:bg-slate-700" />
    </div>
  );
}

function Panel({
  title, icon: Icon, subtitle, badge, featured, children,
}: {
  title: string;
  icon: React.ComponentType<{ className?: string }>;
  subtitle?: string;
  badge?: number;
  featured?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className={cn(
      "overflow-hidden rounded-2xl border bg-white dark:bg-slate-900",
      featured
        ? "border-blue-200/80 dark:border-blue-500/25"
        : "border-slate-200 dark:border-slate-700",
    )}>
      <div className={cn(
        "flex items-center gap-2 border-b px-3.5 py-3",
        featured
          ? "border-blue-200/80 dark:border-blue-500/20"
          : "border-slate-200 dark:border-slate-700",
      )}>
        <div className={cn(
          "flex h-7 w-7 items-center justify-center rounded-md",
          featured
            ? "bg-blue-50 dark:bg-blue-500/15"
            : "bg-slate-100 dark:bg-slate-800",
        )}>
          <Icon className={cn("h-3.5 w-3.5", featured ? "text-blue-600 dark:text-blue-300" : "text-slate-600 dark:text-slate-300")} />
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="text-[13px] font-bold text-slate-800 dark:text-slate-100">{title}</h3>
          {subtitle && <p className="truncate text-[10px] text-slate-400">{subtitle}</p>}
        </div>
        {badge !== undefined && (
          <span className="rounded-full bg-blue-600 px-2 py-0.5 text-[11px] font-bold text-white">{badge}</span>
        )}
      </div>
      <div className="p-3.5">{children}</div>
    </div>
  );
}

function VisitRow({ visit, onSelect }: { visit: LeadVisit; onSelect: () => void }) {
  const isToday = visit.scheduled_date === new Date().toISOString().split("T")[0];
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        "group w-full rounded-lg border px-3 py-2.5 text-left transition",
        isToday
          ? "border-blue-300/70 bg-blue-50/40 hover:border-blue-400 dark:border-blue-500/35 dark:bg-blue-500/10 dark:hover:border-blue-400/50"
          : "border-slate-200 bg-white hover:border-blue-300 dark:border-slate-700 dark:bg-slate-950/50 dark:hover:border-blue-500/30",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <p className="truncate text-[13px] font-semibold text-slate-900 dark:text-slate-100">{visit.lead_name}</p>
        {isToday && (
          <span className="shrink-0 rounded border border-blue-300/60 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-blue-700 dark:border-blue-400/40 dark:text-blue-300">
            Today
          </span>
        )}
      </div>
      <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">{visit.scheduled_date} · {visit.visit_type.replace("_", " ")}</p>
      {visit.remarks && <p className="mt-1 truncate text-[10px] text-slate-400">{visit.remarks}</p>}
    </button>
  );
}

function KpiTable({
  title,
  rows,
  columns,
}: {
  title: string;
  rows: { name: string; city?: string; lead_count: number; confirmed_count: number; conversion: number }[];
  columns: string[];
}) {
  return (
    <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      <div className="border-b border-slate-200 px-5 py-4">
        <h3 className="font-bold text-slate-900">{title}</h3>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase text-slate-500">
            <tr>
              <th className="px-5 py-3">Name</th>
              {columns.includes("city") && <th className="px-5 py-3">City</th>}
              <th className="px-5 py-3">Leads</th>
              <th className="px-5 py-3">Confirmed</th>
              <th className="px-5 py-3">Conv.</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name} className="border-t border-slate-100">
                <td className="px-5 py-3 font-medium">{r.name}</td>
                {columns.includes("city") && <td className="px-5 py-3 text-slate-600">{r.city || "—"}</td>}
                <td className="px-5 py-3">{r.lead_count}</td>
                <td className="px-5 py-3 text-emerald-600">{r.confirmed_count}</td>
                <td className="px-5 py-3">{r.conversion}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ChartCard({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h3 className="text-sm font-bold text-slate-800">{title}</h3>
      {subtitle && <p className="mt-0.5 text-xs text-slate-400">{subtitle}</p>}
      <div className="mt-4">{children}</div>
    </div>
  );
}

function EmptyMini({ icon: Icon, text }: { icon: React.ComponentType<{ className?: string }>; text: string }) {
  return (
    <div className="flex flex-col items-center py-3 text-center">
      <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-100 dark:bg-slate-800">
        <Icon className="h-4 w-4 text-slate-300" />
      </div>
      <p className="mt-1.5 text-xs text-slate-400">{text}</p>
    </div>
  );
}

function EmptyState({
  icon: Icon, title, description, action,
}: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="rounded-3xl border border-dashed border-slate-300 bg-white py-16 text-center">
      <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-slate-100">
        <Icon className="h-7 w-7 text-slate-300" />
      </div>
      <p className="mt-4 text-base font-semibold text-slate-700">{title}</p>
      <p className="mt-1 text-sm text-slate-500">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

function DashboardSkeleton() {
  return (
    <div className="space-y-8">
      <Skeleton className="h-36 rounded-3xl" />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-28 rounded-2xl" />)}
      </div>
      <div className="grid gap-8 xl:grid-cols-3">
        <Skeleton className="h-[500px] rounded-3xl xl:col-span-2" />
        <div className="space-y-5">
          <Skeleton className="h-48 rounded-2xl" />
          <Skeleton className="h-40 rounded-2xl" />
          <Skeleton className="h-40 rounded-2xl" />
        </div>
      </div>
    </div>
  );
}
