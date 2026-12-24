import Link from "next/link";
import type { ReactNode } from "react";

export function DashboardHeading({ context, actions }: { context?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 empty:hidden">
      {context && <div className="min-w-0 text-sm font-semibold text-slate-700 dark:text-teal-200">{context}</div>}
      {actions && <div className="flex max-w-full flex-wrap gap-2 empty:hidden">{actions}</div>}
    </div>
  );
}

export function DashboardAction({ href, children, primary = false }: {
  href: string;
  children: ReactNode;
  primary?: boolean;
}) {
  return (
    <Link href={href} className={
      "inline-flex min-h-10 items-center gap-2 rounded-lg px-3 text-sm font-semibold transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-300 " +
      (primary ? "bg-teal-200 text-teal-950 hover:bg-white" : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100")
    }>
      {children}
    </Link>
  );
}

export function DashboardSections({ sections, dark = false }: {
  sections: { id: string; label: string }[];
  dark?: boolean;
}) {
  return (
    <nav aria-label="Dashboard sections" className={
      "flex flex-wrap gap-1 rounded-xl border p-1.5 " +
      (dark ? "border-slate-700 bg-slate-900" : "border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900")
    }>
      {sections.map(({ id, label }) => (
        <a key={id} href={`#${id}`}
          className={
            "rounded-lg px-3 py-2 text-sm font-semibold outline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-500 " +
            (dark ? "text-slate-200 hover:bg-slate-800" : "text-slate-700 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-slate-800")
          }>
          {label}
        </a>
      ))}
    </nav>
  );
}
