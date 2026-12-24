"use client";

import { api, type SalesTarget } from "@/lib/api";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Crosshair } from "lucide-react";
import { useState } from "react";
import { Button, Input } from "./ui";

export function MonthlyTarget({ id, name, project = "" }: { id: number; name: string; project?: string }) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" onClick={() => setOpen(true)} aria-label={`Set monthly target for ${name}`}
      className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1 text-xs font-semibold text-indigo-700 hover:bg-indigo-50 dark:text-indigo-300 dark:hover:bg-indigo-950">
      <Crosshair className="h-4 w-4" />Target
    </button>
    {open && <TargetDialog id={id} name={name} project={project} close={() => setOpen(false)} />}
  </>;
}

function TargetDialog({ id, name, project, close }: { id: number; name: string; project: string; close: () => void }) {
  const [period, setPeriod] = useState(() => new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit",
  }).format(new Date()));
  const [scope, setScope] = useState(project);
  const [year, month] = period.split("-").map(Number);
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const query = useQuery({
    queryKey: ["sales-targets", "person", id, period, scope],
    queryFn: () => api.salesTargets({year, month, user: id, project: scope || "null"}),
    enabled: !!year && !!month,
  });
  const current = query.data?.find(t => t.project === (scope ? Number(scope) : null));
  const qc = useQueryClient();
  const save = useMutation({
    mutationFn: api.createSalesTarget,
    onSuccess: () => {
      for (const key of ["sales-targets", "reports-performance", "alerts"]) qc.invalidateQueries({queryKey:[key]});
      close();
    },
  });
  return (
    <dialog ref={el => { if (el && !el.open) el.showModal(); }} onCancel={close} aria-label="Monthly target"
      className="m-auto w-[94vw] max-w-lg rounded-2xl bg-white p-6 text-slate-900 shadow-xl backdrop:bg-slate-950/60 dark:bg-slate-900 dark:text-white">
      <button type="button" onClick={close} className="float-right rounded-lg border px-3 py-1 text-sm">Close</button>
      <h2 className="text-xl font-bold">Monthly target</h2>
      <p className="mb-5 mt-1 font-medium text-indigo-600 dark:text-indigo-300">{name}</p>
      <fieldset disabled={save.isPending} className="grid gap-4 text-sm">
        <label>Effective month<Input type="month" value={period} onChange={e => setPeriod(e.target.value)} /></label>
        <label>Project
          <select className="mt-1 w-full rounded-xl border bg-transparent p-2 dark:border-slate-600" value={scope} onChange={e => setScope(e.target.value)}>
            <option value="">All projects</option>
            {projects.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        {query.isError ? <p role="alert">Could not load this target. <button onClick={() => query.refetch()}>Retry</button></p>
          : !year || !month ? <p>Select a month.</p> : query.isLoading ? <p>Loading target...</p>
          : <GoalForm key={period + scope} target={current} close={close} save={(confirmed, leads) =>
            save.mutate({user:id, project:scope ? Number(scope) : null, year, month, target_confirmed:confirmed, target_leads:leads})} />}
        {save.error && <p role="alert" className="text-rose-500">{save.error.message}</p>}
      </fieldset>
    </dialog>
  );
}

function GoalForm({target, save, close}: {target?: SalesTarget; save: (orders:number, leads:number) => void; close: () => void}) {
  return <form className="space-y-4" onSubmit={event => {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    save(Number(values.get("orders")), Number(values.get("leads")));
  }}>
    <div className="grid grid-cols-2 gap-3">
      <label>Confirmed orders<Input name="orders" type="number" min="0" step="1" required defaultValue={target?.target_confirmed ?? 0} /></label>
      <label>Leads<Input name="leads" type="number" min="0" step="1" required defaultValue={target?.target_leads ?? 0} /></label>
    </div>
    <p className="rounded-xl bg-indigo-50 p-3 text-sm text-indigo-900 dark:bg-indigo-950 dark:text-indigo-200">
      {target?.inherited && "Carried forward from a previous month. "}Goals repeat every month until changed. Progress resets each month. Set both to zero to pause.
    </p>
    <div className="flex justify-end gap-2"><Button type="button" variant="outline" onClick={close}>Cancel</Button><Button type="submit">Save target</Button></div>
  </form>;
}
