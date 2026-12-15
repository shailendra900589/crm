"use client";

import { fileUrl, type SubmissionMapPin } from "@/lib/api";
import { formatCoordPair } from "@/lib/geo";
import { cn } from "@/lib/utils";
import { ExternalLink, MapPin, Navigation, RotateCcw, Search, ZoomIn, ZoomOut } from "lucide-react";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { INDIA_MAP_VIEWBOX, INDIA_STATE_PATHS, projectIndiaPoint } from "./india-map-paths";

type ProjectedPin = {
  pin: SubmissionMapPin;
  x: number;
  y: number;
  inBounds: boolean;
};

export function IndiaSubmissionMap({
  pins,
  title = "Form Fill Locations (India Map)",
  subtitle = "Live geo-pins captured automatically whenever forms are submitted",
  dark = false,
}: {
  pins: SubmissionMapPin[];
  title?: string;
  subtitle?: string;
  dark?: boolean;
}) {
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [hoverState, setHoverState] = useState<string | null>(null);
  const [hoverPin, setHoverPin] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const dragRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(null);

  const filteredPins = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return pins;
    return pins.filter((p) =>
      [p.merchant_name, p.merchant_city, p.city, p.state, p.address, p.submitted_by_name, p.project_name]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q)),
    );
  }, [pins, search]);

  const projectedPins = useMemo<ProjectedPin[]>(() => {
    // Disperse pins sitting at identical GPS coordinates along a crisp micro-spiral so every pin stays clickable
    const seenBuckets = new Map<string, number>();
    return filteredPins.map((pin) => {
      const base = projectIndiaPoint(pin.latitude, pin.longitude);
      const key = `${Math.round(base.x * 2)}:${Math.round(base.y * 2)}`;
      const dupIdx = seenBuckets.get(key) || 0;
      seenBuckets.set(key, dupIdx + 1);
      if (dupIdx === 0) return { pin, ...base };
      const angle = dupIdx * 2.39996;
      const radius = Math.min(18, 4.5 + Math.sqrt(dupIdx) * 3.5) / Math.sqrt(zoom);
      return {
        pin,
        x: base.x + Math.cos(angle) * radius,
        y: base.y + Math.sin(angle) * radius,
        inBounds: base.inBounds,
      };
    });
  }, [filteredPins, zoom]);

  const stateCounts = useMemo(() => {
    const map = new Map<string, number>();
    for (const p of pins) {
      const st = (p.state || "").trim().toLowerCase();
      if (st) map.set(st, (map.get(st) || 0) + 1);
    }
    return map;
  }, [pins]);

  const activePin = useMemo(
    () => projectedPins.find((p) => p.pin.id === selectedId)?.pin || projectedPins[0]?.pin || null,
    [projectedPins, selectedId],
  );

  const uniquePlaces = useMemo(() => {
    const set = new Set<string>();
    for (const p of pins) {
      const place = p.state || p.city || p.merchant_city;
      if (place) set.add(place.trim());
    }
    return set.size;
  }, [pins]);

  const zoomBy = (factor: number) => {
    setZoom((z) => {
      const next = Math.max(1, Math.min(7, Number((z * factor).toFixed(2))));
      if (next === 1) setPan({ x: 0, y: 0 });
      return next;
    });
  };

  const resetView = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };

  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (zoom <= 1) return;
    if ((e.target as HTMLElement)?.closest("[data-pin]")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = { startX: e.clientX, startY: e.clientY, origX: pan.x, origY: pan.y };
  };

  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const d = dragRef.current;
    if (!d) return;
    setPan({
      x: d.origX + (e.clientX - d.startX) / zoom,
      y: d.origY + (e.clientY - d.startY) / zoom,
    });
  };

  const onPointerUp = () => {
    dragRef.current = null;
  };

  const vw = INDIA_MAP_VIEWBOX.width / zoom;
  const vh = INDIA_MAP_VIEWBOX.height / zoom;
  const vx = Math.max(-40, Math.min(INDIA_MAP_VIEWBOX.width - vw + 40, (INDIA_MAP_VIEWBOX.width - vw) / 2 - pan.x));
  const vy = Math.max(-40, Math.min(INDIA_MAP_VIEWBOX.height - vh + 40, (INDIA_MAP_VIEWBOX.height - vh) / 2 - pan.y));

  return (
    <section
      className={cn(
        "overflow-hidden rounded-2xl border shadow-sm",
        dark
          ? "border-slate-700 bg-slate-900 text-slate-100"
          : "border-slate-200 bg-white text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100",
      )}
    >
      <div
        className={cn(
          "flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3.5 sm:px-5",
          dark ? "border-slate-800" : "border-slate-100 dark:border-slate-800",
        )}
      >
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span
              className={cn(
                "flex h-7 w-7 items-center justify-center rounded-lg",
                dark ? "bg-sky-500/15 text-sky-300" : "bg-blue-50 text-blue-600 dark:bg-sky-500/15 dark:text-sky-300",
              )}
            >
              <MapPin className="h-4 w-4" />
            </span>
            <h3 className="text-sm font-bold sm:text-base">{title}</h3>
          </div>
          <p className={cn("mt-0.5 text-xs", dark ? "text-slate-400" : "text-slate-500 dark:text-slate-400")}>
            {subtitle}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-semibold",
              dark
                ? "border border-sky-500/30 bg-sky-500/10 text-sky-300"
                : "border border-blue-200 bg-blue-50 text-blue-700 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-300",
            )}
          >
            <Navigation className="h-3 w-3" />
            {pins.length} pinned
          </span>
          {uniquePlaces > 0 && (
            <span
              className={cn(
                "rounded-full px-2.5 py-1 font-medium",
                dark ? "bg-slate-800 text-slate-300" : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
              )}
            >
              {uniquePlaces} locations
            </span>
          )}
        </div>
      </div>

      <div className="grid gap-0 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        {/* Interactive India SVG Map */}
        <div
          className={cn(
            "relative flex min-h-[380px] items-center justify-center overflow-hidden p-3 sm:min-h-[450px]",
            dark ? "bg-slate-950/70" : "bg-slate-50/70 dark:bg-slate-950/70",
          )}
        >
          {/* Top-left hover state indicator */}
          <div className="pointer-events-none absolute left-3 top-3 z-10 flex flex-wrap items-center gap-2">
            {hoverState ? (
              <span
                className={cn(
                  "rounded-lg border px-2.5 py-1 text-xs font-semibold shadow-sm backdrop-blur",
                  dark
                    ? "border-slate-700 bg-slate-900/90 text-slate-100"
                    : "border-slate-200 bg-white/95 text-slate-800 dark:border-slate-700 dark:bg-slate-900/90 dark:text-slate-100",
                )}
              >
                {hoverState}
                {stateCounts.get(hoverState.toLowerCase()) ? (
                  <span className="ml-1.5 text-sky-500">· {stateCounts.get(hoverState.toLowerCase())}</span>
                ) : null}
              </span>
            ) : (
              <span
                className={cn(
                  "rounded-lg px-2 py-1 text-[11px] font-medium",
                  dark ? "bg-slate-900/60 text-slate-400" : "bg-white/80 text-slate-500 dark:bg-slate-900/60 dark:text-slate-400",
                )}
              >
                India · Click any pin to inspect
              </span>
            )}
          </div>

          {/* Top-right Zoom Controls */}
          <div className="absolute right-3 top-3 z-10 flex flex-col gap-1">
            <button
              type="button"
              onClick={() => zoomBy(1.4)}
              aria-label="Zoom in map"
              className={cn(
                "flex h-8 w-8 items-center justify-center rounded-lg border text-xs shadow-sm transition",
                dark
                  ? "border-slate-700 bg-slate-900/90 text-slate-200 hover:bg-slate-800"
                  : "border-slate-200 bg-white/95 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900/90 dark:text-slate-200",
              )}
            >
              <ZoomIn className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => zoomBy(1 / 1.4)}
              aria-label="Zoom out map"
              className={cn(
                "flex h-8 w-8 items-center justify-center rounded-lg border text-xs shadow-sm transition",
                dark
                  ? "border-slate-700 bg-slate-900/90 text-slate-200 hover:bg-slate-800"
                  : "border-slate-200 bg-white/95 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900/90 dark:text-slate-200",
              )}
            >
              <ZoomOut className="h-4 w-4" />
            </button>
            {zoom > 1 && (
              <button
                type="button"
                onClick={resetView}
                aria-label="Reset map zoom"
                className={cn(
                  "flex h-8 w-8 items-center justify-center rounded-lg border text-xs shadow-sm transition",
                  dark
                    ? "border-slate-700 bg-slate-900/90 text-slate-200 hover:bg-slate-800"
                    : "border-slate-200 bg-white/95 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900/90 dark:text-slate-200",
                )}
              >
                <RotateCcw className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <svg
            viewBox={`${vx} ${vy} ${vw} ${vh}`}
            className={cn("h-full max-h-[480px] w-full select-none", zoom > 1 && "cursor-grab active:cursor-grabbing")}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerLeave={onPointerUp}
            role="img"
            aria-label="India map showing CRM form submission pins"
          >
            {/* States & Union Territories */}
            <g>
              {INDIA_STATE_PATHS.map((st) => {
                const count = stateCounts.get(st.name.toLowerCase()) || 0;
                const isHover = hoverState === st.name;
                return (
                  <path
                    key={st.name}
                    d={st.d}
                    onMouseEnter={() => setHoverState(st.name)}
                    onMouseLeave={() => setHoverState(null)}
                    className={cn(
                      "transition-colors duration-150",
                      dark
                        ? isHover
                          ? "fill-slate-700 stroke-sky-400/70"
                          : count > 0
                            ? "fill-slate-800/95 stroke-slate-600/80"
                            : "fill-slate-900 stroke-slate-700/80"
                        : isHover
                          ? "fill-blue-100 stroke-blue-400 dark:fill-slate-700 dark:stroke-sky-400"
                          : count > 0
                            ? "fill-sky-50 stroke-slate-300 dark:fill-slate-800 dark:stroke-slate-600"
                            : "fill-white stroke-slate-300/90 dark:fill-slate-900 dark:stroke-slate-700",
                    )}
                    strokeWidth={0.9 / Math.sqrt(zoom)}
                  />
                );
              })}
            </g>

            {/* Submission GPS Pins */}
            <g>
              {projectedPins.map(({ pin, x, y, inBounds }) => {
                if (!inBounds) return null;
                const isSelected = activePin?.id === pin.id;
                const isHovered = hoverPin === pin.id;
                const inv = 1 / Math.sqrt(zoom);
                const r = (isSelected ? 7.5 : isHovered ? 6.5 : 5.2) * inv;
                const pinColor = pin.project_color || "#0284c7";
                return (
                  <g
                    key={pin.id}
                    data-pin="1"
                    transform={`translate(${x}, ${y})`}
                    className="cursor-pointer"
                    onClick={() => setSelectedId(pin.id)}
                    onMouseEnter={() => setHoverPin(pin.id)}
                    onMouseLeave={() => setHoverPin(null)}
                  >
                    <title>
                      {`${pin.merchant_name}${pin.city || pin.state ? ` · ${[pin.city, pin.state].filter(Boolean).join(", ")}` : ""} (${formatCoordPair(pin.latitude, pin.longitude)})`}
                    </title>
                    {isSelected && (
                      <circle r={r * 2.1} fill={pinColor} fillOpacity={0.22} className="animate-pulse" />
                    )}
                    <circle
                      r={r}
                      fill={pinColor}
                      stroke="#ffffff"
                      strokeWidth={(isSelected ? 2.2 : 1.4) * inv}
                    />
                  </g>
                );
              })}
            </g>
          </svg>
        </div>

        {/* Selected Pin Inspector + Pinned Submissions List */}
        <div
          className={cn(
            "flex flex-col border-t lg:border-l lg:border-t-0",
            dark ? "border-slate-800" : "border-slate-100 dark:border-slate-800",
          )}
        >
          {activePin ? (
            <div
              className={cn(
                "border-b p-4",
                dark ? "border-slate-800 bg-slate-900/90" : "border-slate-100 bg-slate-50/60 dark:border-slate-800 dark:bg-slate-900/90",
              )}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate text-sm font-bold">{activePin.merchant_name}</p>
                  <p className={cn("mt-0.5 text-xs", dark ? "text-slate-400" : "text-slate-500 dark:text-slate-400")}>
                    {activePin.submitted_by_name || activePin.bdm_name || "Field Rep"}
                    {activePin.project_name ? ` · ${activePin.project_name}` : ""}
                  </p>
                </div>
                {activePin.status_display && (
                  <span
                    className="shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold text-white"
                    style={{ backgroundColor: activePin.project_color || "#0284c7" }}
                  >
                    {activePin.status_display}
                  </span>
                )}
              </div>

              <div
                className={cn(
                  "mt-3 space-y-1 rounded-xl border p-2.5 text-xs",
                  dark ? "border-slate-700 bg-slate-950/70" : "border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-950/70",
                )}
              >
                <p className="font-mono text-[11px] font-semibold text-sky-500">
                  {formatCoordPair(activePin.latitude, activePin.longitude)}
                  {activePin.accuracy ? ` (±${Math.round(activePin.accuracy)}m)` : ""}
                </p>
                {(activePin.address || activePin.city || activePin.state) && (
                  <p className={cn(dark ? "text-slate-300" : "text-slate-700 dark:text-slate-300")}>
                    {activePin.address || [activePin.city, activePin.state].filter(Boolean).join(", ")}
                  </p>
                )}
                {activePin.submitted_at && (
                  <p className={cn("text-[11px]", dark ? "text-slate-500" : "text-slate-400")}>
                    {new Date(activePin.submitted_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}
                  </p>
                )}
              </div>

              {activePin.photo_url && (
                <a
                  href={fileUrl(activePin.photo_url) || activePin.photo_url}
                  target="_blank"
                  rel="noreferrer"
                  className="mt-2.5 block overflow-hidden rounded-xl border border-slate-700/40"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={fileUrl(activePin.photo_url) || activePin.photo_url}
                    alt={`${activePin.merchant_name} live submission photo`}
                    className="h-32 w-full object-cover"
                  />
                </a>
              )}

              <div className="mt-3 flex flex-wrap gap-2">
                <Link
                  href={`/leads?lead=${activePin.lead_id}`}
                  className={cn(
                    "inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition",
                    dark
                      ? "bg-sky-500 text-slate-950 hover:bg-sky-400"
                      : "bg-blue-600 text-white hover:bg-blue-700",
                  )}
                >
                  Open lead
                </Link>
                <a
                  href={`https://maps.google.com/?q=${activePin.latitude},${activePin.longitude}`}
                  target="_blank"
                  rel="noreferrer"
                  className={cn(
                    "inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition",
                    dark
                      ? "border-slate-700 text-slate-200 hover:bg-slate-800"
                      : "border-slate-200 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800",
                  )}
                >
                  Google Maps <ExternalLink className="h-3 w-3" />
                </a>
              </div>
            </div>
          ) : (
            <div className="border-b p-6 text-center text-xs text-slate-400">
              No GPS-pinned submissions yet in this view. Mobile &amp; Web form submissions automatically pin their fill location by default.
            </div>
          )}

          {/* Filterable Pin List */}
          <div className="flex flex-1 flex-col p-3">
            <div className="relative mb-2">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search merchant, city, state, submitter…"
                className={cn(
                  "h-8 w-full rounded-lg border pl-8 pr-2.5 text-xs outline-none",
                  dark
                    ? "border-slate-700 bg-slate-950 text-slate-100 placeholder:text-slate-500 focus:border-sky-500"
                    : "border-slate-200 bg-slate-50 text-slate-800 placeholder:text-slate-400 focus:border-blue-500 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100",
                )}
              />
            </div>

            <div className="max-h-56 flex-1 space-y-1 overflow-y-auto pr-0.5">
              {projectedPins.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-400">No matching pinned forms</p>
              ) : (
                projectedPins.map(({ pin, inBounds }) => {
                  const isSelected = activePin?.id === pin.id;
                  return (
                    <button
                      key={pin.id}
                      type="button"
                      onClick={() => setSelectedId(pin.id)}
                      className={cn(
                        "flex w-full items-center gap-2 rounded-lg border px-2.5 py-2 text-left transition",
                        isSelected
                          ? dark
                            ? "border-sky-500/60 bg-sky-500/10"
                            : "border-blue-400 bg-blue-50 dark:border-sky-500/60 dark:bg-sky-500/10"
                          : dark
                            ? "border-slate-800 bg-slate-950/50 hover:border-slate-700"
                            : "border-slate-200/80 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-950/50",
                      )}
                    >
                      <span
                        className="h-2.5 w-2.5 shrink-0 rounded-full"
                        style={{ backgroundColor: pin.project_color || "#0284c7" }}
                      />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-xs font-semibold">{pin.merchant_name}</p>
                        <p className={cn("truncate text-[11px]", dark ? "text-slate-400" : "text-slate-500")}>
                          {[pin.city || pin.merchant_city, pin.state].filter(Boolean).join(", ") || formatCoordPair(pin.latitude, pin.longitude)}
                          {!inBounds ? " · Outside India" : ""}
                        </p>
                      </div>
                      <span className="shrink-0 text-[10px] text-slate-400">
                        {pin.submitted_at ? new Date(pin.submitted_at).toLocaleDateString("en-IN", { day: "2-digit", month: "short" }) : ""}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
