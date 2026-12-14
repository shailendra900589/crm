import Link from "next/link";
import type { ReactNode } from "react";

export function DashboardHeading({
  title,
  description,
  context,
  actions,
}: {
  title: string;
  description: string;
  context?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-5 rounded-2xl border border-slate-700 bg-gradient-to-br from-slate-950 via-slate-900 to-teal-950 px-5 py-6 text-white sm:px-7 sm:py-8">
      <div className="min-w-0">
        {context && <div className="mb-2 text-sm font-medium text-teal-200">{context}</div>}
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">{title}</h1>
        <p className="mt-2 max-w-xl text-sm leading-relaxed text-slate-300">{description}</p>
      </div>
      {actions && <div className="flex max-w-full flex-wrap gap-2">{actions}</div>}
    </header>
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
      (primary ? "bg-teal-200 text-teal-950 hover:bg-white" : "border border-white/25 text-white hover:bg-white/10")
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
