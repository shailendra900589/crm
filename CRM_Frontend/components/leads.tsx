"use client";

import { Badge, Button, Card, Input } from "@/components/ui";
import { BulkUpload } from "@/components/bulk-upload";
import { DocumentsPanel } from "@/components/documents-panel";
import { DynamicForm } from "@/components/dynamic-form";
import { hasWizardSteps } from "@/lib/form-steps";
import { validateVisibleAnswers } from "@/lib/form-rules";
import { LeadActivityTimeline } from "@/components/lead-activity";
import { api, fileUrl, getProjectId, onProjectChange, LEAD_STATUSES, type CallOutcome, type CreateLeadData, type Lead, type UpdateLeadData } from "@/lib/api";
import { captureBrowserLocation, formatCoordPair } from "@/lib/geo";
import { schemaForFill, valuesForSchema } from "@/lib/form-fields";
import { LogCallForm } from "@/components/log-call";
import { cn } from "@/lib/utils";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRightLeft, Calendar, Download, ExternalLink, Eye, FileSpreadsheet, FileText, Filter, MapPin, Pencil, Phone, PhoneCall, Plus, Search, Trash2, X } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { motion } from "framer-motion";
import { useEffect, useMemo, useRef, useState, type ComponentType, type ReactNode } from "react";
import Link from "next/link";
type ModalMode = "add" | "edit" | "followup" | "reassign" | "call" | null;

const emptyForm = (): CreateLeadData => ({
  project: Number(getProjectId()) || 0,
  merchant_name: "",
  merchant_mobile: "",
  merchant_email: "",
  brand_name: "",
  city: "",
  product: null,
  status: "interested",
  follow_up_date: "",
  notes: "",
});

export function LeadsView() {
  const qc = useQueryClient();
  const params = useSearchParams();
  const [projectId, setLocalProjectId] = useState(() => getProjectId() || "");
  const [selected, setSelected] = useState<Lead | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [overdueFilter, setOverdueFilter] = useState(false);
  const [productFilter, setProductFilter] = useState("");
  const [companyFilter, setCompanyFilter] = useState("");
  const [teamFilter, setTeamFilter] = useState("");
  const [bdmFilter, setBdmFilter] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [searchQ, setSearchQ] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [rangeFilter, setRangeFilter] = useState("");
  const [dateField, setDateField] = useState<"created" | "submitted" | "updated" | "follow_up">("submitted");
  const [submittedByFilter, setSubmittedByFilter] = useState("");
  const [page, setPage] = useState(1);
  const [viewTab, setViewTab] = useState<"list" | "bulk">("list");
  const [modal, setModal] = useState<ModalMode>(null);
  const [form, setForm] = useState<CreateLeadData>(emptyForm);
  const [followNote, setFollowNote] = useState("");
  const [reassignBdm, setReassignBdm] = useState("");
  const [reassignNote, setReassignNote] = useState("");
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const [mobileCheck, setMobileCheck] = useState("");
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: api.me });
  const isOrgAdmin = me?.role === "Admin" || me?.role === "SuperAdmin";
  const canReassign = !!me && (me.role === "Admin" || me.role === "SuperAdmin" || me.role === "Manager" || me.role === "TL");
  const canDelete = !!me && (me.role === "Admin" || me.role === "SuperAdmin" || me.role === "Manager");
  const { data: assignees = [] } = useQuery({
    queryKey: ["users-reassign"],
    queryFn: () => api.users(),
    enabled: canReassign,
  });
  const { data: teams = [] } = useQuery({
    queryKey: ["teams", projectId || "all"],
    queryFn: () => api.teams(projectId ? { project: projectId } : undefined),
    enabled: canReassign,
  });
  const { data: allProjects = [] } = useQuery({
    queryKey: ["projects"],
    queryFn: api.projects,
  });

  useEffect(() => {
    if (params.get("overdue") === "1") setOverdueFilter(true);
  }, [params]);

  const meRole = me?.role;
  // Admin: default to ALL projects so list never goes blank after add on another project
  useEffect(() => {
    if (!meRole) return;
    if (meRole === "Admin" || meRole === "SuperAdmin") {
      setLocalProjectId("");
    } else {
      setLocalProjectId(getProjectId() || "");
    }
  }, [meRole]);

  useEffect(() => onProjectChange((id) => {
    if (meRole === "Admin" || meRole === "SuperAdmin") return;
    setLocalProjectId(id);
    setPage(1);
    setProductFilter("");
    setCompanyFilter("");
    setTeamFilter("");
    setBdmFilter("");
  }), [meRole]);

  useEffect(() => {
    const t = setTimeout(() => {
      setSearchQ(searchInput.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [searchInput]);

  useEffect(() => {
    if (modal !== "add") {
      setMobileCheck("");
      return;
    }
    const t = setTimeout(() => setMobileCheck(form.merchant_mobile.trim()), 400);
    return () => clearTimeout(t);
  }, [form.merchant_mobile, modal]);

  const createProjectId = Number(form.project) || Number(projectId) || Number(getProjectId()) || 0;

  const { data: duplicateCheck } = useQuery({
    queryKey: ["check-duplicate", createProjectId, mobileCheck],
    queryFn: () => api.checkDuplicate({ mobile: mobileCheck, project: createProjectId || undefined }),
    enabled: modal === "add" && mobileCheck.replace(/\D/g, "").length >= 10 && !!createProjectId,
  });

  const activeTeam = teams.find((t) => String(t.id) === teamFilter);
  const bdmFilterOptions = useMemo(() => {
    const base = assignees.filter((u) => ["BDM", "TL", "Manager"].includes(u.role));
    if (activeTeam && activeTeam.members?.length) {
      return base.filter((u) => activeTeam.members.includes(u.id));
    }
    return base;
  }, [assignees, activeTeam]);

  const { data, isLoading } = useQuery({
    queryKey: ["leads", projectId, statusFilter, overdueFilter, productFilter, companyFilter, teamFilter, bdmFilter, submittedByFilter, fromDate, toDate, rangeFilter, dateField, searchQ, page],
    queryFn: () =>
      api.leads({
        project: projectId || "",
        status: statusFilter || undefined,
        overdue: overdueFilter,
        product: productFilter || undefined,
        company: companyFilter || undefined,
        team: teamFilter || undefined,
        bdm: bdmFilter || undefined,
        submitted_by: submittedByFilter || undefined,
        from: fromDate || undefined,
        to: toDate || undefined,
        range: rangeFilter || undefined,
        date_field: (fromDate || toDate || rangeFilter) ? dateField : undefined,
        q: searchQ || undefined,
        page,
      }),
  });
  const { data: products } = useQuery({
    queryKey: ["products", projectId],
    queryFn: () => api.products(Number(projectId) || undefined),
  });
  const { data: companies } = useQuery({
    queryKey: ["merchants", projectId],
    queryFn: () => api.merchants(Number(projectId) || undefined),
  });

  const leads = data?.results || [];
  const totalPages = data ? Math.ceil(data.count / 20) : 1;
  const today = new Date().toISOString().split("T")[0];
  const activeFilters = [statusFilter, overdueFilter || "", productFilter, companyFilter, teamFilter, bdmFilter, submittedByFilter, fromDate, toDate, rangeFilter, searchQ].filter(Boolean).length;

  useEffect(() => {
    const leadId = Number(params.get("lead"));
    if (!leadId) return;
    const found = data?.results?.find((l) => l.id === leadId);
    if (found) setSelected(found);
    else api.lead(leadId).then((l) => setSelected(l)).catch(() => undefined);
  }, [params, data?.results]);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["leads"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
    qc.invalidateQueries({ queryKey: ["duplicate-groups"] });
  };

  const clearFilters = () => {
    setStatusFilter("");
    setOverdueFilter(false);
    setProductFilter("");
    setCompanyFilter("");
    setTeamFilter("");
    setBdmFilter("");
    setSubmittedByFilter("");
    setFromDate("");
    setToDate("");
    setRangeFilter("");
    setSearchInput("");
    setSearchQ("");
    setPage(1);
    if (isOrgAdmin) setLocalProjectId("");
  };

  const exportOpts = {
    project: projectId || "",
    status: statusFilter || undefined,
    overdue: overdueFilter,
    product: productFilter || undefined,
    company: companyFilter || undefined,
    team: teamFilter || undefined,
    bdm: bdmFilter || undefined,
    submitted_by: submittedByFilter || undefined,
    from: fromDate || undefined,
    to: toDate || undefined,
    range: rangeFilter || undefined,
    date_field: (fromDate || toDate || rangeFilter) ? dateField : undefined,
    q: searchQ || undefined,
  };

  const create = useMutation({
    mutationFn: (opts?: { force?: boolean }) => {
      const pid = Number(form.project) || Number(projectId) || Number(getProjectId()) || 0;
      if (!pid) throw new Error("Select a project before adding a lead");
      return api.createLead({ ...form, project: pid, force: opts?.force });
    },
    onSuccess: (lead) => {
      invalidate();
      setModal(null);
      setForm(emptyForm());
      setSelected(lead);
      setPage(1);
      // Stay on all-projects for Admin so the new lead stays visible
      if (isOrgAdmin) {
        setLocalProjectId("");
      } else if (lead.project) {
        setLocalProjectId(String(lead.project));
      }
      // Deep-link friendly
      if (typeof window !== "undefined") {
        const url = new URL(window.location.href);
        url.searchParams.set("lead", String(lead.id));
        window.history.replaceState({}, "", url.toString());
      }
    },
  });

  const handleCreateLead = () => {
    if (duplicateCheck?.duplicate) {
      const ok = confirm(
        `This mobile already has ${duplicateCheck.count} lead(s) in this project. Create another anyway?`
      );
      if (!ok) return;
      create.mutate({ force: true });
      return;
    }
    create.mutate({});
  };

  const update = useMutation({
    mutationFn: (data: UpdateLeadData) => api.updateLead(selected!.id, data),
    onSuccess: () => { invalidate(); qc.invalidateQueries({ queryKey: ["lead", selected?.id] }); setModal(null); },
  });

  const followUp = useMutation({
    mutationFn: () => api.followUpLead(selected!.id, { follow_up_date: form.follow_up_date!, notes: followNote }),
    onSuccess: () => { invalidate(); setModal(null); setFollowNote(""); },
  });

  const logCall = useMutation({
    mutationFn: (data: { outcome: CallOutcome; notes: string; follow_up_date?: string }) =>
      api.logCall(selected!.id, data),
    onSuccess: () => {
      invalidate();
      qc.invalidateQueries({ queryKey: ["lead", selected?.id] });
      qc.invalidateQueries({ queryKey: ["lead-activity", selected?.id] });
      qc.invalidateQueries({ queryKey: ["follow-ups"] });
      setModal(null);
    },
  });

  const reassign = useMutation({
    mutationFn: () => api.reassignLead(selected!.id, { bdm: Number(reassignBdm), notes: reassignNote || undefined }),
    onSuccess: () => {
      invalidate();
      qc.invalidateQueries({ queryKey: ["lead", selected?.id] });
      qc.invalidateQueries({ queryKey: ["follow-ups"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
      setModal(null);
      setReassignBdm("");
      setReassignNote("");
    },
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.deleteLead(id),
    onSuccess: () => { invalidate(); setSelected(null); },
  });

  const openAdd = () => {
    const defaultPid =
      Number(projectId) ||
      Number(getProjectId()) ||
      (allProjects.find((p) => p.is_active)?.id ?? allProjects[0]?.id) ||
      0;
    setForm({ ...emptyForm(), project: defaultPid });
    setModal("add");
  };

  const openEdit = (lead: Lead) => {
    setSelected(lead);
    setForm({
      project: lead.project || Number(getProjectId()),
      merchant_name: lead.merchant_name,
      merchant_mobile: lead.merchant_mobile || "",
      merchant_email: lead.merchant_email || "",
      brand_name: lead.brand_name || "",
      city: lead.merchant_city,
      product: lead.product ?? null,
      status: lead.status,
      follow_up_date: lead.follow_up_date || "",
      notes: lead.notes,
    });
    setModal("edit");
  };

  const openFollowUp = (lead: Lead) => {
    setSelected(lead);
    setForm({ ...emptyForm(), follow_up_date: today });
    setFollowNote("");
    setModal("followup");
  };

  const openLogCall = (lead: Lead) => {
    setSelected(lead);
    setModal("call");
  };

  const openReassign = (lead: Lead) => {
    setSelected(lead);
    setReassignBdm("");
    setReassignNote("");
    setModal("reassign");
  };

  const isOverdue = (date: string | null) => date && date < today;
  const [exportOpen, setExportOpen] = useState(false);

  const selectCls =
    "h-9 appearance-none rounded-lg border border-slate-200/80 bg-transparent pl-2.5 pr-7 text-[13px] font-medium text-slate-700 outline-none transition hover:border-blue-300 hover:bg-blue-50/50 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 dark:border-white/10 dark:text-slate-200 dark:hover:border-blue-400/40 dark:hover:bg-blue-500/10 dark:focus:border-blue-400/50";

  return (
    <>
      {/* Professional command bar */}
      <div className="mb-4 space-y-3">
        <div className="flex flex-col gap-3 rounded-2xl border border-slate-200/60 bg-white/90 p-3 shadow-sm backdrop-blur dark:border-white/[0.08] dark:bg-slate-900/90 dark:shadow-none sm:p-3.5">
          {/* Primary strip */}
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
            <div className="inline-flex shrink-0 self-start rounded-lg bg-slate-100 p-0.5 dark:bg-white/[0.06]">
              {(["list", "bulk"] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setViewTab(t)}
                  className={cn(
                    "rounded-md px-3 py-1.5 text-[13px] font-semibold transition",
                    viewTab === t
                      ? "bg-blue-600 text-white shadow-sm"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white",
                  )}
                >
                  {t === "list" ? "List" : "Bulk"}
                </button>
              ))}
            </div>

            {viewTab === "list" && (
              <>
                <div className="relative min-w-0 flex-1">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                  <input
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="Filter by merchant, mobile, city, product…"
                    className="h-9 w-full rounded-lg border border-slate-200/80 bg-slate-50/80 pl-9 pr-9 text-[13px] text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:bg-white focus:ring-2 focus:ring-blue-500/15 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-100 dark:placeholder:text-slate-500 dark:focus:border-blue-400/50 dark:focus:bg-slate-950"
                  />
                  {searchInput ? (
                    <button
                      type="button"
                      aria-label="Clear"
                      onClick={() => setSearchInput("")}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  ) : null}
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <div className="relative">
                    <button
                      type="button"
                      disabled={exporting}
                      onClick={() => setExportOpen((v) => !v)}
                      className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-200/80 px-2.5 text-[13px] font-semibold text-slate-600 transition hover:bg-slate-50 dark:border-white/10 dark:text-slate-300 dark:hover:bg-white/[0.06]"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Export
                    </button>
                    {exportOpen && (
                      <>
                        <button type="button" className="fixed inset-0 z-10 cursor-default" aria-label="Close" onClick={() => setExportOpen(false)} />
                        <div className="absolute right-0 z-20 mt-1 w-40 overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-xl dark:border-slate-700 dark:bg-slate-900">
                          {(["xlsx", "csv"] as const).map((format) => (
                            <button key={format}
                              type="button"
                              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-slate-700 hover:bg-emerald-50 dark:text-slate-200 dark:hover:bg-emerald-500/10"
                              onClick={async () => {
                                setExportOpen(false);
                                setExporting(true);
                                setExportError("");
                                try {
                                  await api.exportLeads({ ...exportOpts, format: format });
                                } catch (e) {
                                  setExportError(e instanceof Error ? e.message : "Export failed");
                                } finally {
                                  setExporting(false);
                                }
                              }}
                            >
                              <FileSpreadsheet className="h-4 w-4 text-emerald-600" /> {format === "csv" ? "CSV" : "Excel"}
                            </button>
                          ))}
                          <button
                            type="button"
                            className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-slate-700 hover:bg-rose-50 dark:text-slate-200 dark:hover:bg-rose-500/10"
                            onClick={async () => {
                              setExportOpen(false);
                              setExporting(true);
                              setExportError("");
                              try {
                                await api.exportLeads({ ...exportOpts, format: "pdf" });
                              } catch (e) {
                                setExportError(e instanceof Error ? e.message : "PDF export failed");
                              } finally {
                                setExporting(false);
                              }
                            }}
                          >
                            <FileText className="h-4 w-4 text-rose-600" /> PDF
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={openAdd}
                    className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 text-[13px] font-semibold text-white shadow-sm shadow-blue-600/25 transition hover:bg-blue-500"
                  >
                    <Plus className="h-4 w-4" /> Add Lead
                  </button>
                </div>
              </>
            )}
          </div>

          {viewTab === "list" && (
            <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3 dark:border-white/[0.06]">
              <span className="mr-1 inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                <Filter className="h-3 w-3" /> Filter
              </span>
              <select
                value={projectId}
                onChange={(e) => {
                  setLocalProjectId(e.target.value);
                  setPage(1);
                  setProductFilter("");
                  setCompanyFilter("");
                  setTeamFilter("");
                  setBdmFilter("");
                }}
                className={selectCls}
              >
                <option value="">{isOrgAdmin ? "All projects" : "Project"}</option>
                {allProjects.filter((p) => p.is_active).map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
              {canReassign && (
                <>
                  <select
                    value={teamFilter}
                    onChange={(e) => {
                      const nextTeam = e.target.value;
                      setTeamFilter(nextTeam);
                      const matched = teams.find((t) => String(t.id) === nextTeam);
                      if (matched && bdmFilter && !matched.members.includes(Number(bdmFilter))) {
                        setBdmFilter("");
                      }
                      setPage(1);
                    }}
                    className={cn(selectCls, "max-w-[155px]")}
                  >
                    <option value="">All teams</option>
                    {teams.map((t) => (
                      <option key={t.id} value={t.id}>{t.name}</option>
                    ))}
                  </select>
                  <select
                    value={bdmFilter}
                    onChange={(e) => { setBdmFilter(e.target.value); setPage(1); }}
                    className={cn(selectCls, "max-w-[155px]")}
                  >
                    <option value="">All BDMs</option>
                    {bdmFilterOptions.map((u) => (
                      <option key={u.id} value={u.id}>{u.first_name || u.username}</option>
                    ))}
                  </select>
                </>
              )}
              <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }} className={selectCls}>
                <option value="">Status</option>
                {LEAD_STATUSES.map((s) => (
                  <option key={s.value} value={s.value}>{s.label}</option>
                ))}
              </select>
              <select value={productFilter} onChange={(e) => { setProductFilter(e.target.value); setPage(1); }} className={selectCls}>
                <option value="">Product</option>
                {(products || []).map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
              <select value={companyFilter} onChange={(e) => { setCompanyFilter(e.target.value); setPage(1); }} className={cn(selectCls, "max-w-[160px]")}>
                <option value="">Company</option>
                {(companies || []).map((c) => (
                  <option key={c.id} value={c.id}>{c.name}</option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => { setOverdueFilter(!overdueFilter); setPage(1); }}
                className={cn(
                  "inline-flex h-9 items-center rounded-lg px-2.5 text-[13px] font-semibold transition",
                  overdueFilter
                    ? "bg-rose-600 text-white"
                    : "border border-slate-200/80 text-slate-600 hover:bg-rose-50 hover:text-rose-700 dark:border-white/10 dark:text-slate-300 dark:hover:bg-rose-500/10 dark:hover:text-rose-300",
                )}
              >
                Overdue
              </button>
              {canReassign && (
                <select
                  value={submittedByFilter}
                  onChange={(e) => { setSubmittedByFilter(e.target.value); setPage(1); }}
                  className={cn(selectCls, "max-w-[155px]")}
                >
                  <option value="">Submitted by</option>
                  {assignees.map((u) => (
                    <option key={u.id} value={u.id}>{u.first_name || u.username}</option>
                  ))}
                </select>
              )}
              <select
                value={dateField}
                onChange={(e) => { setDateField(e.target.value as "created" | "submitted" | "updated" | "follow_up"); setPage(1); }}
                className={selectCls}
                title="Date filter applies to"
              >
                <option value="submitted">Submitted date</option>
                <option value="created">Created date</option>
                <option value="follow_up">Follow-up date</option>
                <option value="updated">Updated date</option>
              </select>
              {(["today", "7d", "this_month"] as const).map((rk) => (
                <button
                  key={rk}
                  type="button"
                  onClick={() => {
                    setRangeFilter(rangeFilter === rk ? "" : rk);
                    setFromDate("");
                    setToDate("");
                    setPage(1);
                  }}
                  className={cn(
                    "inline-flex h-9 items-center rounded-lg px-2.5 text-[12px] font-semibold transition",
                    rangeFilter === rk
                      ? "bg-blue-600 text-white"
                      : "border border-slate-200/80 text-slate-600 hover:bg-slate-50 dark:border-white/10 dark:text-slate-300",
                  )}
                >
                  {rk === "today" ? "Today" : rk === "7d" ? "7D" : "Month"}
                </button>
              ))}
              <input
                type="date"
                value={fromDate}
                onChange={(e) => { setFromDate(e.target.value); setRangeFilter(""); setPage(1); }}
                title="From date"
                className="h-9 rounded-lg border border-slate-200/80 bg-transparent px-2 text-[12px] text-slate-700 dark:border-white/10 dark:text-slate-200"
              />
              <input
                type="date"
                value={toDate}
                onChange={(e) => { setToDate(e.target.value); setRangeFilter(""); setPage(1); }}
                title="To date"
                className="h-9 rounded-lg border border-slate-200/80 bg-transparent px-2 text-[12px] text-slate-700 dark:border-white/10 dark:text-slate-200"
              />
              {activeFilters > 0 && (
                <button
                  type="button"
                  onClick={clearFilters}
                  className="inline-flex h-9 items-center gap-1 rounded-lg px-2 text-[13px] font-medium text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
                >
                  <X className="h-3.5 w-3.5" /> Reset
                </button>
              )}
              <div className="ml-auto text-[12px] tabular-nums text-slate-400">
                {data ? (
                  <>
                    <span className="font-semibold text-slate-600 dark:text-slate-200">{data.count}</span> leads
                  </>
                ) : null}
              </div>
            </div>
          )}
        </div>
      </div>

      {exportError && (
        <div className="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-700">
          {exportError}
        </div>
      )}

      {viewTab === "bulk" ? <BulkUpload /> : (
      <>
      <div className="overflow-hidden rounded-2xl border border-slate-200/80 bg-white shadow-sm dark:border-slate-700/80 dark:bg-slate-900/80 dark:shadow-none dark:ring-1 dark:ring-white/5">
        <div className="overflow-x-auto">
        <table className="w-full min-w-[1020px] text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200/80 bg-gradient-to-r from-slate-50 to-white text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:border-slate-700/80 dark:from-slate-900 dark:to-slate-900 dark:text-slate-400">
              <th className="whitespace-nowrap px-4 py-3.5" aria-sort="descending">Submitted ↓ · IST</th>
              <th className="px-4 py-3.5">Merchant</th>
              <th className="px-4 py-3.5">Project / Product</th>
              <th className="px-4 py-3.5">Submitted by</th>
              <th className="px-4 py-3.5">Status</th>
              <th className="px-4 py-3.5">Follow-up</th>
              <th className="px-4 py-3.5 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
            {isLoading ? (
              <tr><td colSpan={7} className="px-4 py-10 text-center text-slate-400">Loading...</td></tr>
            ) : leads.length === 0 ? (
              <tr><td colSpan={7} className="px-4 py-10 text-center text-slate-400">No leads found</td></tr>
            ) : (
              leads.map((lead) => (
                <tr
                  key={lead.id}
                  className={cn(
                    "group bg-transparent transition-colors",
                    "hover:bg-blue-50/70 dark:hover:bg-blue-500/[0.07]",
                    selected?.id === lead.id && "bg-blue-50/50 dark:bg-blue-500/10",
                  )}
                >
                  <td className="whitespace-nowrap px-4 py-3.5 text-xs tabular-nums">
                    {lead.submitted_at ? <time dateTime={lead.submitted_at}>
                      <span className="block font-medium text-slate-800 dark:text-slate-100">{new Date(lead.submitted_at).toLocaleDateString("en-IN", {dateStyle:"medium", timeZone:"Asia/Kolkata"})}</span>
                      <span className="mt-1 block text-slate-500 dark:text-slate-400">{new Date(lead.submitted_at).toLocaleTimeString("en-IN", {timeStyle:"short", timeZone:"Asia/Kolkata"})}</span>
                    </time> : <span className="text-slate-400">Not submitted</span>}
                  </td>
                  <td className="px-4 py-3.5">
                    <button
                      type="button"
                      onClick={() => setSelected(lead)}
                      className="text-left font-semibold text-slate-900 transition group-hover:text-blue-700 dark:text-slate-100 dark:group-hover:text-blue-300"
                    >
                      {lead.merchant_name}
                    </button>
                    <p className="mt-0.5 text-xs text-slate-400">
                      {[lead.merchant_city, lead.brand_name].filter(Boolean).join(" · ") || `Lead #${lead.id}`}
                    </p>
                  </td>
                  <td className="max-w-[230px] px-4 py-3.5">
                    <p className="font-medium text-slate-800 dark:text-slate-100">{lead.project_name}</p>
                    <p className="mt-1 break-words text-xs text-slate-500 dark:text-slate-400">{lead.product_name || "Product not assigned"}</p>
                  </td>
                  <td className="px-4 py-3.5 text-sm text-slate-700 dark:text-slate-200">{lead.submitted_by_name || (lead.submitted_at ? lead.bdm_name : "—")}</td>
                  <td className="px-4 py-3.5"><Badge status={lead.status} label={lead.status_display} /></td>
                  <td className={cn(
                    "whitespace-nowrap px-4 py-3.5 text-xs tabular-nums",
                    isOverdue(lead.follow_up_date)
                      ? "font-semibold text-rose-600 dark:text-rose-400"
                      : "text-slate-600 dark:text-slate-300",
                  )}>
                    {lead.follow_up_date ? new Date(lead.follow_up_date + "T00:00:00").toLocaleDateString("en-IN", {dateStyle:"medium"}) : <span className="text-xs text-slate-400">Not scheduled</span>}
                    {isOverdue(lead.follow_up_date) && (
                      <span className="ml-1.5 rounded-full bg-rose-100 px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-rose-700 dark:bg-rose-500/20 dark:text-rose-300">
                        Overdue
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-3.5">
                    <div className="flex justify-end gap-0.5 opacity-80 transition group-hover:opacity-100">
                      <ActionBtn icon={Eye} title="View" onClick={() => setSelected(lead)} />
                      <ActionBtn icon={Calendar} title="Follow-up" onClick={() => openFollowUp(lead)} />
                      <ActionBtn icon={PhoneCall} title="Log call" onClick={() => openLogCall(lead)} />
                      {canReassign && (
                        <ActionBtn icon={ArrowRightLeft} title="Reassign" onClick={() => openReassign(lead)} />
                      )}
                      <ActionBtn icon={Pencil} title="Revise" onClick={() => openEdit(lead)} />
                      {canDelete && (
                        <ActionBtn icon={Trash2} title="Delete" danger onClick={() => confirm("Delete this lead?") && remove.mutate(lead.id)} />
                      )}
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
        </div>
      </div>

      {totalPages > 1 && (
        <div className="mt-4 flex items-center justify-between">
          <p className="text-sm text-slate-500">{data?.count} leads total</p>
          <div className="flex gap-2">
            <Button variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev</Button>
            <span className="flex items-center px-3 text-sm">Page {page} / {totalPages}</span>
            <Button variant="outline" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </div>
      )}
      </>
      )}
      <LeadDetailModal
        lead={selected}
        onClose={() => setSelected(null)}
        onEdit={openEdit}
        onFollowUp={openFollowUp}
        onLogCall={openLogCall}
        onReassign={canReassign ? openReassign : undefined}
      />

      {modal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 p-4 backdrop-blur-sm">
          <Card className="max-h-[90vh] w-full max-w-lg overflow-y-auto">
            <h3 className="mb-4 text-lg font-semibold text-slate-900">
              {modal === "add" && "Add New Lead"}
              {modal === "edit" && "Revise Lead"}
              {modal === "followup" && "Schedule Follow-up"}
              {modal === "reassign" && "Reassign Lead"}
              {modal === "call" && "Log Call"}
            </h3>

            {modal === "call" ? (
              <LogCallForm
                saving={logCall.isPending}
                defaultFollowUpDate={today}
                onCancel={() => setModal(null)}
                onSubmit={(data) => logCall.mutate(data)}
              />
            ) : modal === "reassign" ? (
              <div className="space-y-3">
                <p className="text-sm text-slate-600">
                  Merchant: <strong>{selected?.merchant_name}</strong>
                  <span className="ml-2 text-slate-400">· Current BDM: {selected?.bdm_name}</span>
                </p>
                <Field label="Assign to">
                  <select
                    value={reassignBdm}
                    onChange={(e) => setReassignBdm(e.target.value)}
                    className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-blue-500"
                  >
                    <option value="">Select user...</option>
                    {assignees
                      .filter((u) => u.role !== "Admin" && u.id !== selected?.bdm)
                      .map((u) => (
                        <option key={u.id} value={u.id}>
                          {u.first_name || u.username} ({u.role})
                        </option>
                      ))}
                  </select>
                </Field>
                <Field label="Note (optional)">
                  <textarea
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-blue-500"
                    rows={3}
                    placeholder="Reason for reassignment..."
                    value={reassignNote}
                    onChange={(e) => setReassignNote(e.target.value)}
                  />
                </Field>
                {reassign.isError && (
                  <p className="text-sm text-rose-600">{(reassign.error as Error)?.message || "Reassign failed"}</p>
                )}
                <ModalActions
                  onCancel={() => setModal(null)}
                  onSave={() => reassign.mutate()}
                  saving={reassign.isPending}
                  label="Reassign Lead"
                  disabled={!reassignBdm}
                />
              </div>
            ) : modal === "followup" ? (
              <div className="space-y-3">
                <p className="text-sm text-slate-600">Merchant: <strong>{selected?.merchant_name}</strong></p>
                <Field label="Follow-up Date">
                  <Input type="date" value={form.follow_up_date || ""} onChange={(e) => setForm({ ...form, follow_up_date: e.target.value })} />
                </Field>
                <Field label="Follow-up Note">
                  <textarea
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-blue-500"
                    rows={3}
                    placeholder="What to discuss on follow-up..."
                    value={followNote}
                    onChange={(e) => setFollowNote(e.target.value)}
                  />
                </Field>
                <ModalActions
                  onCancel={() => setModal(null)}
                  onSave={() => followUp.mutate()}
                  saving={followUp.isPending}
                  label="Schedule Follow-up"
                />
              </div>
            ) : (
              <div className="space-y-3">
                <div className="grid gap-3 sm:grid-cols-2">
                  {modal === "add" && (
                    <Field label="Project *">
                      <select
                        value={form.project || ""}
                        onChange={(e) => setForm({ ...form, project: Number(e.target.value) || 0 })}
                        className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-blue-500"
                      >
                        <option value="">Select project…</option>
                        {allProjects.filter((p) => p.is_active).map((p) => (
                          <option key={p.id} value={p.id}>{p.name}</option>
                        ))}
                      </select>
                    </Field>
                  )}
                  <Field label="Merchant Name *">
                    <Input value={form.merchant_name} onChange={(e) => setForm({ ...form, merchant_name: e.target.value })} />
                  </Field>
                  <Field label="Mobile *">
                    <Input value={form.merchant_mobile} onChange={(e) => setForm({ ...form, merchant_mobile: e.target.value })} placeholder={modal === "edit" ? "Leave blank to keep" : ""} />
                  </Field>
                  {modal === "add" && duplicateCheck?.duplicate && (
                    <div className="sm:col-span-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-3 text-sm text-amber-900">
                      <p className="font-medium">Possible duplicate — {duplicateCheck.count} existing lead(s) with this mobile</p>
                      <ul className="mt-2 space-y-1 text-xs">
                        {duplicateCheck.leads.map((l) => (
                          <li key={l.id}>
                            <Link href={`/leads?lead=${l.id}`} className="underline hover:text-amber-700" onClick={() => setModal(null)}>
                              {l.merchant_name} · {l.status_display} · {l.bdm_name}
                            </Link>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <Field label="Brand Name">
                    <Input value={form.brand_name} onChange={(e) => setForm({ ...form, brand_name: e.target.value })} />
                  </Field>
                  <Field label="City">
                    <Input value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} />
                  </Field>
                  <Field label="Product">
                    <select
                      value={form.product ?? ""}
                      onChange={(e) => setForm({ ...form, product: e.target.value ? Number(e.target.value) : null })}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                    >
                      <option value="">Select product</option>
                      {(products || []).map((p) => (
                        <option key={p.id} value={p.id}>{p.name}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Email">
                    <Input value={form.merchant_email} onChange={(e) => setForm({ ...form, merchant_email: e.target.value })} />
                  </Field>
                  <Field label="Status">
                    <select
                      value={form.status}
                      onChange={(e) => setForm({ ...form, status: e.target.value })}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                    >
                      {LEAD_STATUSES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                    </select>
                  </Field>
                  <Field label="Follow-up Date">
                    <Input type="date" value={form.follow_up_date || ""} onChange={(e) => setForm({ ...form, follow_up_date: e.target.value })} />
                  </Field>
                </div>
                <Field label="Notes">
                  <textarea
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-blue-500"
                    rows={3}
                    value={form.notes}
                    onChange={(e) => setForm({ ...form, notes: e.target.value })}
                  />
                </Field>
                <ModalActions
                  onCancel={() => setModal(null)}
                  onSave={() => modal === "add" ? handleCreateLead() : update.mutate({
                    merchant_name: form.merchant_name,
                    merchant_mobile: form.merchant_mobile || undefined,
                    merchant_email: form.merchant_email,
                    brand_name: form.brand_name,
                    city: form.city,
                    product: form.product ?? null,
                    status: form.status,
                    follow_up_date: form.follow_up_date || null,
                    notes: form.notes,
                  })}
                  saving={create.isPending || update.isPending}
                  label={modal === "add" ? "Add Lead" : "Save Changes"}
                  disabled={modal === "add" && (!form.merchant_name || !form.merchant_mobile || !form.project)}
                />
              </div>
            )}
          </Card>
        </div>
      )}
    </>
  );
}

function LeadDetailModal({
  lead, onClose, onEdit, onFollowUp, onLogCall, onReassign,
}: {
  lead: Lead | null;
  onClose: () => void;
  onEdit: (l: Lead) => void;
  onFollowUp: (l: Lead) => void;
  onLogCall: (l: Lead) => void;
  onReassign?: (l: Lead) => void;
}) {
  const [tab, setTab] = useState("profile");
  const [formData, setFormData] = useState<Record<string, unknown>>({});
  const qc = useQueryClient();
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: api.me });
  const { data: workspace } = useQuery({
    queryKey: ["lead-workspace", lead?.id],
    queryFn: () => api.leadWorkspace(lead!.id),
    enabled: !!lead,
  });
  const customForm = workspace?.custom_form;
  const detail = workspace?.lead;

  const verifyAct = useMutation({
    mutationFn: ({ id, action }: { id: number; action: "complete" | "reject" }) =>
      action === "complete" ? api.completeVerification(id) : api.rejectVerification(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["lead-workspace", lead?.id] });
      qc.invalidateQueries({ queryKey: ["verification-works"] });
      qc.invalidateQueries({ queryKey: ["verification-summary"] });
      qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });

  const submitForm = useMutation({
    mutationFn: async () => {
      if (!hasWizardSteps(fillSchema)) {
        const errors = validateVisibleAnswers(fillSchema, formData);
        if (errors.length) throw new Error(errors.join(", "));
      }
      const loc = await captureBrowserLocation({ forceFresh: true });
      return api.submitForm(lead!.id, formData, { location: loc });
    },
    onSuccess: (sub) => {
      qc.invalidateQueries({ queryKey: ["lead-workspace", lead?.id] });
      qc.invalidateQueries({ queryKey: ["lead", lead?.id] });
      qc.invalidateQueries({ queryKey: ["lead-activity", lead?.id] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["admin-dashboard"] });
      qc.invalidateQueries({ queryKey: ["visits"] });
      qc.invalidateQueries({ queryKey: ["verification-works"] });
      qc.invalidateQueries({ queryKey: ["verification-summary"] });
      qc.invalidateQueries({ queryKey: ["form-submissions-recent"] });
      if (sub?.answers) setFormData(valuesForSchema(fillSchema, sub.answers));
    },
  });

  const l = detail || lead;
  const fillSchema = useMemo(
    () => schemaForFill(customForm?.schema, customForm?.enable_collection),
    [customForm?.schema, customForm?.enable_collection],
  );
  const formFileUploads = useMemo(() => {
    const data = (l?.custom_data || {}) as Record<string, unknown>;
    return (customForm?.schema || [])
      .filter((f) => f.type === "file")
      .map((f) => {
        const raw = data[f.field_id];
        const url = typeof raw === "string" ? (fileUrl(raw) || raw) : "";
        return { field_id: f.field_id, label: f.label || f.field_id, url };
      })
      .filter((f) => !!f.url);
  }, [customForm?.schema, l?.custom_data]);

  const leadIdForEffect = lead?.id;
  const loadedLeadId = l?.id;
  const loadedCustomData = l?.custom_data;
  const resetModalSubmitRef = useRef<() => void>(() => undefined);
  resetModalSubmitRef.current = submitForm.reset;

  useEffect(() => {
    setFormData(valuesForSchema(fillSchema, loadedCustomData as Record<string, unknown>));
    resetModalSubmitRef.current();
  }, [loadedLeadId, loadedCustomData, fillSchema]);

  useEffect(() => {
    if (leadIdForEffect) setTab("profile");
  }, [leadIdForEffect]);

  useEffect(() => {
    if (!lead) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lead, onClose]);

  if (!lead || !l) return null;
  const doc = l.documents?.[0];

  const tabs = [
    { id: "profile", label: "Profile" },
    { id: "form", label: "Form" },
    { id: "documents", label: "Docs" },
    { id: "notes", label: "Activity" },
  ] as const;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-labelledby="lead-detail-title"
    >
      <motion.button
        type="button"
        aria-label="Close backdrop"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        className="absolute inset-0 bg-slate-900/40 backdrop-blur-sm dark:bg-slate-950/70"
        onClick={onClose}
      />
      <motion.div
        initial={{ opacity: 0, y: 16, scale: 0.97 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ type: "spring", stiffness: 380, damping: 28 }}
        className="relative z-10 flex max-h-[min(90vh,880px)] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl shadow-slate-900/20 dark:border-slate-700 dark:bg-slate-900 dark:shadow-black/50"
      >
        {/* Header */}
        <div className="shrink-0 border-b border-slate-100 bg-gradient-to-r from-blue-50 via-white to-white px-5 py-4 dark:border-slate-800 dark:from-blue-600/15 dark:via-slate-900 dark:to-slate-900 sm:px-6">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-blue-600/80 dark:text-blue-300/80">Lead detail</p>
              <h2 id="lead-detail-title" className="mt-0.5 truncate text-xl font-bold text-slate-900 dark:text-white">
                {l.merchant_name}
              </h2>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Badge status={l.status} label={l.status_display} />
                {l.product_name && (
                  <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600 ring-1 ring-slate-200/80 dark:bg-white/5 dark:text-slate-300 dark:ring-white/10">
                    {l.product_name}
                  </span>
                )}
                {l.merchant_city && (
                  <span className="text-[12px] text-slate-500 dark:text-slate-400">{l.merchant_city}</span>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-slate-200 text-slate-500 transition hover:bg-slate-50 hover:text-slate-800 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-4 flex flex-wrap gap-2">
            <QuickAction icon={Phone} label="Follow-up" onClick={() => { onClose(); onFollowUp(l); }} />
            <QuickAction icon={PhoneCall} label="Log call" onClick={() => { onClose(); onLogCall(l); }} />
            {onReassign && (
              <QuickAction icon={ArrowRightLeft} label="Reassign" onClick={() => { onClose(); onReassign(l); }} />
            )}
            <QuickAction icon={Pencil} label="Revise" onClick={() => { onClose(); onEdit(l); }} />
          </div>
        </div>

        {/* Tabs */}
        <div className="shrink-0 border-b border-slate-100 px-5 pt-3 dark:border-slate-800 sm:px-6">
          <div className="flex gap-1 overflow-x-auto pb-px">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={cn(
                  "relative shrink-0 rounded-t-lg px-3.5 py-2 text-[13px] font-semibold transition",
                  tab === t.id
                    ? "text-blue-600 dark:text-blue-300"
                    : "text-slate-400 hover:text-slate-700 dark:text-slate-500 dark:hover:text-slate-300",
                )}
              >
                {t.label}
                {tab === t.id && (
                  <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-blue-500 dark:bg-blue-400" />
                )}
              </button>
            ))}
          </div>
        </div>

        {/* Body */}
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-6">
          {tab === "profile" && (
            <dl className="grid grid-cols-1 gap-x-8 gap-y-0 sm:grid-cols-2">
              <ProfileField label="BDM" value={l.bdm_name} />
              <ProfileField label="Product" value={l.product_name || "Not assigned"} />
              <ProfileField label="City" value={l.merchant_city || "—"} />
              <ProfileField label="Status" value={l.status_display} />
              <ProfileField label="Follow-up" value={l.follow_up_date || "Not set"} />
              <ProfileField label="Mobile" value={l.merchant_mobile || "—"} />
              <ProfileField label="Submitted By" value={l.submitted_by_name || "Not submitted yet"} />
              <ProfileField
                label="Submitted On"
                value={l.submitted_at ? new Date(l.submitted_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—"}
              />
              {l.first_submitted_by_name && (
                <ProfileField
                  label="First Submitted"
                  value={`${l.first_submitted_by_name}${l.first_submitted_at ? ` (${new Date(l.first_submitted_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })})` : ""}`}
                />
              )}
              {l.last_updated_by_name && l.last_updated_by_name !== l.submitted_by_name && (
                <ProfileField label="Last Edited By" value={l.last_updated_by_name} />
              )}
              {l.brand_name ? <ProfileField label="Brand" value={l.brand_name} /> : null}
              {l.merchant_email ? <ProfileField label="Email" value={l.merchant_email} /> : null}
              {l.submission_location && (
                <div className="border-b border-slate-100 py-3 sm:col-span-2 dark:border-white/[0.06]">
                  <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 dark:text-slate-500">Form Fill Location</dt>
                  <dd className="mt-1 flex flex-wrap items-center justify-between gap-2 text-sm font-medium text-slate-900 dark:text-slate-100">
                    <span className="inline-flex items-center gap-1.5">
                      <MapPin className="h-3.5 w-3.5 text-sky-500" />
                      {l.submission_location.address ||
                        [l.submission_location.city, l.submission_location.state].filter(Boolean).join(", ") ||
                        formatCoordPair(l.submission_location.latitude, l.submission_location.longitude)}
                      <span className="text-xs font-mono text-slate-400">
                        ({formatCoordPair(l.submission_location.latitude, l.submission_location.longitude)})
                      </span>
                    </span>
                    <a
                      href={`https://maps.google.com/?q=${l.submission_location.latitude},${l.submission_location.longitude}`}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-xs font-semibold text-blue-600 hover:underline dark:text-sky-300"
                    >
                      Google Maps <ExternalLink className="h-3 w-3" />
                    </a>
                  </dd>
                </div>
              )}
            </dl>
          )}

          {tab === "form" && customForm && (
            <div className="space-y-5">
              <DynamicForm
                schema={fillSchema}
                values={formData}
                onChange={setFormData}
                leadId={l.id}
                onSubmit={() => submitForm.mutate()}
                submitLabel={submitForm.isPending ? "Saving..." : "Save Form"}
                submitting={submitForm.isPending}
              />
              {submitForm.isError && (
                <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
                  {(submitForm.error as Error)?.message || "Save failed"}
                </div>
              )}
              {submitForm.isSuccess && (
                <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700">
                  Form saved.
                </div>
              )}
              {!hasWizardSteps(fillSchema) && (
                <Button className="mt-4" onClick={() => submitForm.mutate()} disabled={submitForm.isPending}>
                  {submitForm.isPending ? "Saving..." : "Save Form"}
                </Button>
              )}

              {(workspace?.submission_history || l.submission_history || []).length > 0 && (
                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 dark:border-slate-700 dark:bg-slate-950/40">
                  <p className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-500">
                    Form Submission History
                  </p>
                  <div className="divide-y divide-slate-200/70 dark:divide-slate-800">
                    {(workspace?.submission_history || l.submission_history || []).map((h) => (
                      <div key={h.id} className="flex items-center justify-between gap-3 py-2 text-xs">
                        <div>
                          <span className="font-semibold text-slate-800 dark:text-slate-100">{h.submitted_by_name || "System"}</span>
                          <span className="text-slate-500"> · {h.action_display} ({h.answer_count} fields)</span>
                        </div>
                        <span className="shrink-0 tabular-nums text-slate-500">
                          {new Date(h.submitted_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === "form" && !customForm && (
            <p className="text-sm text-slate-500">No custom form configured for this project.</p>
          )}

          {tab === "documents" && (
            <div className="space-y-4">
              {workspace?.verification_work && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-700 dark:bg-slate-800/40">
                  <div>
                    <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Verification Work</p>
                    <p className="mt-0.5 text-sm font-semibold text-slate-900 dark:text-white">
                      {workspace.verification_work.status_display || workspace.verification_work.status}
                      {workspace.verification_work.assigned_to_name ? ` · Assigned: ${workspace.verification_work.assigned_to_name}` : " · Unassigned"}
                    </p>
                  </div>
                  {me && (["Admin", "SuperAdmin", "Manager", "TL"].includes(me.role) || workspace.verification_work.assigned_to === me.id) &&
                    !["done", "rejected"].includes(workspace.verification_work.status) && (
                    <div className="flex gap-2">
                      <Button
                        className="h-8 bg-emerald-600 px-3 text-xs hover:bg-emerald-700"
                        disabled={verifyAct.isPending}
                        onClick={() => verifyAct.mutate({ id: workspace.verification_work!.id, action: "complete" })}
                      >
                        Approve
                      </Button>
                      <Button
                        variant="danger"
                        className="h-8 px-3 text-xs"
                        disabled={verifyAct.isPending}
                        onClick={() => verifyAct.mutate({ id: workspace.verification_work!.id, action: "reject" })}
                      >
                        Reject
                      </Button>
                    </div>
                  )}
                </div>
              )}
              <DocumentsPanel
                leadId={l.id}
                doc={doc}
                formFiles={formFileUploads}
                canVerify={!!me && (me.role === "Admin" || me.role === "TL" || me.role === "Manager")}
              />
            </div>
          )}
          {tab === "notes" && <LeadActivityTimeline leadId={l.id} initialEvents={workspace?.activity} />}
        </div>
      </motion.div>
    </div>
  );
}

function QuickAction({
  icon: Icon,
  label,
  onClick,
}: {
  icon: ComponentType<{ className?: string }>;
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-[12px] font-semibold text-slate-700 shadow-sm transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-slate-600 dark:bg-slate-800/80 dark:text-slate-200 dark:hover:border-blue-400/40 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
    >
      <Icon className="h-3.5 w-3.5" />
      {label}
    </button>
  );
}

function ProfileField({ label, value }: { label: string; value: string }) {
  return (
    <div className="border-b border-slate-100 py-3 dark:border-white/[0.06]">
      <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 dark:text-slate-500">{label}</dt>
      <dd className="mt-1 text-sm font-medium text-slate-900 dark:text-slate-100">{value}</dd>
    </div>
  );
}

function ActionBtn({ icon: Icon, title, onClick, danger }: {
  icon: ComponentType<{ className?: string }>;
  title: string;
  onClick: () => void;
  danger?: boolean;
}) {
  return (
    <button
      title={title}
      onClick={(e) => { e.stopPropagation(); onClick(); }}
      className={cn(
        "rounded-lg p-1.5 transition",
        danger
          ? "text-rose-500 hover:bg-rose-50 dark:text-rose-400 dark:hover:bg-rose-500/15"
          : "text-slate-500 hover:bg-blue-50 hover:text-blue-600 dark:text-slate-400 dark:hover:bg-blue-500/15 dark:hover:text-blue-300",
      )}
    >
      <Icon className="h-4 w-4" />
    </button>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <label className="mb-1 block text-xs font-medium text-slate-600 dark:text-slate-400">{label}</label>
      {children}
    </div>
  );
}

function ModalActions({ onCancel, onSave, saving, label, disabled }: {
  onCancel: () => void; onSave: () => void; saving: boolean; label: string; disabled?: boolean;
}) {
  return (
    <div className="flex gap-2 pt-2">
      <Button onClick={onSave} disabled={saving || disabled}>{saving ? "Saving..." : label}</Button>
      <Button variant="outline" onClick={onCancel}>Cancel</Button>
    </div>
  );
}
