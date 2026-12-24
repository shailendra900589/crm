import type { GeoLocationPayload } from "@/lib/api";

let lastKnownLocation: GeoLocationPayload | null = null;
let lastCapturedMs = 0;

/**
 * Capture current browser GPS coordinates cleanly (silent fail when denied/unsupported).
 * Keeps a short 2-minute cache so form submit is instant if GPS was already warmed up.
 */
export function getCachedBrowserLocation(): GeoLocationPayload | null {
  if (lastKnownLocation && Date.now() - lastCapturedMs < 120_000) {
    return lastKnownLocation;
  }
  return null;
}

export async function captureBrowserLocation(options?: {
  timeoutMs?: number;
  forceFresh?: boolean;
}): Promise<GeoLocationPayload | null> {
  if (typeof window === "undefined" || !("geolocation" in navigator)) {
    return getCachedBrowserLocation();
  }
  const cached = !options?.forceFresh ? getCachedBrowserLocation() : null;
  if (cached) return cached;

  const timeoutMs = options?.timeoutMs ?? 6000;
  try {
    const pos = await new Promise<GeolocationPosition>((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, reject, {
        enableHighAccuracy: true,
        timeout: timeoutMs,
        maximumAge: options?.forceFresh ? 0 : 60_000,
      });
    });
    const loc: GeoLocationPayload = {
      latitude: Number(pos.coords.latitude.toFixed(6)),
      longitude: Number(pos.coords.longitude.toFixed(6)),
      accuracy: Number.isFinite(pos.coords.accuracy) ? Math.round(pos.coords.accuracy) : null,
      source: "browser_gps",
      captured_at: new Date().toISOString(),
    };
    lastKnownLocation = loc;
    lastCapturedMs = Date.now();
    return loc;
  } catch {
    return options?.forceFresh ? null : getCachedBrowserLocation();
  }
}

export function rememberGeoLocation(loc?: GeoLocationPayload | null) {
  if (!loc || typeof loc.latitude !== "number" || typeof loc.longitude !== "number") return;
  lastKnownLocation = loc;
  lastCapturedMs = Date.now();
}

export function formatCoordPair(lat?: number | null, lng?: number | null): string {
  if (typeof lat !== "number" || typeof lng !== "number") return "";
  const ns = lat >= 0 ? "N" : "S";
  const ew = lng >= 0 ? "E" : "W";
  return `${Math.abs(lat).toFixed(5)}° ${ns}, ${Math.abs(lng).toFixed(5)}° ${ew}`;
}
