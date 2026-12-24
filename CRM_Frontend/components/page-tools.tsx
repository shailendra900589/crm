"use client";

import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

// Keep controls in the page on compact displays and in embedded views without a shell.
export function PageTools({ children }: { children: ReactNode }) {
  const [host, setHost] = useState<HTMLElement | null>(null);
  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 1280px)");
    const sync = () => setHost(desktop.matches ? document.getElementById("workspace-tools") : null);
    sync();
    desktop.addEventListener("change", sync);
    return () => desktop.removeEventListener("change", sync);
  }, []);
  const tools = <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">{children}</div>;
  return host ? createPortal(tools, host) : tools;
}

export function SummaryStat({ label, value, accent }: { label: string; value: number; accent?: string }) {
  return (
    <div className="flex min-w-0 flex-1 flex-col-reverse items-center px-2 sm:min-w-[78px]">
      <span className="text-center text-[10px] font-medium leading-3 text-slate-300">{label}</span>
      <span className={`text-base font-bold leading-5 tabular-nums ${accent || "text-white"}`}>{value}</span>
    </div>
  );
}

export function SummaryGroup({ children }: { children: ReactNode }) {
  return <div className="flex max-w-full divide-x divide-slate-700 rounded-xl border border-slate-700 bg-slate-900 py-1.5">{children}</div>;
}
