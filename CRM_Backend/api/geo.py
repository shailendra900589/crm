from __future__ import annotations

import io
import logging
import math
import os
from datetime import datetime
from typing import Any

import requests
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.utils import timezone

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")


def parse_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return num


def parse_lat_lng(lat_raw: Any, lng_raw: Any, accuracy_raw: Any = None) -> tuple[float | None, float | None, float | None]:
    lat = parse_float(lat_raw)
    lng = parse_float(lng_raw)
    acc = parse_float(accuracy_raw)
    if lat is None or lng is None:
        return None, None, None
    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        return None, None, None
    # Guard against Null Island default zeros
    if abs(lat) < 0.0001 and abs(lng) < 0.0001:
        return None, None, None
    if acc is not None and (acc < 0 or acc > 500000):
        acc = None
    return round(lat, 6), round(lng, 6), round(acc, 1) if acc is not None else None


def extract_location_payload(data: Any) -> dict[str, Any]:
    """Normalize nested `location` dict or flat lat/lng payload keys cleanly."""
    if not isinstance(data, dict):
        return {}
    loc = data.get("location") if isinstance(data.get("location"), dict) else data
    lat_raw = loc.get("latitude") if loc.get("latitude") is not None else loc.get("lat")
    lng_raw = (
        loc.get("longitude")
        if loc.get("longitude") is not None
        else (loc.get("lng") if loc.get("lng") is not None else loc.get("lon"))
    )
    acc_raw = loc.get("accuracy") if loc.get("accuracy") is not None else loc.get("location_accuracy")
    lat, lng, acc = parse_lat_lng(lat_raw, lng_raw, acc_raw)
    if lat is None or lng is None:
        return {}
    address = str(loc.get("address") or loc.get("location_address") or "").strip()[:300]
    city = str(loc.get("city") or loc.get("location_city") or "").strip()[:120]
    state = str(loc.get("state") or loc.get("location_state") or "").strip()[:120]
    source = str(loc.get("source") or loc.get("location_source") or "gps").strip()[:32] or "gps"
    captured_at_raw = loc.get("captured_at") or loc.get("location_captured_at")
    return {
        "latitude": lat,
        "longitude": lng,
        "accuracy": acc,
        "address": address,
        "city": city,
        "state": state,
        "source": source,
        "captured_at": captured_at_raw,
    }


def parse_captured_datetime(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        dt = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            dt = timezone.now()
    else:
        dt = timezone.now()
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def reverse_geocode(lat: float | None, lng: float | None) -> dict[str, str]:
    """Best-effort cached Nominatim lookup (never blocks or raises on failure)."""
    if lat is None or lng is None:
        return {}
    cache_key = f"geo:rev:{lat:.4f}:{lng:.4f}"
    cached = cache.get(cache_key)
    if isinstance(cached, dict):
        return cached
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={
                "format": "jsonv2",
                "lat": f"{lat:.6f}",
                "lon": f"{lng:.6f}",
                "zoom": 16,
                "addressdetails": 1,
            },
            headers={"User-Agent": "TrackbookCRM/1.0 (+https://crm.trackbook.co)"},
            timeout=2.0,
        )
        if not resp.ok:
            return {}
        body = resp.json() if resp.content else {}
        addr = body.get("address") or {}
        city = (
            addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("suburb")
            or addr.get("city_district")
            or addr.get("state_district")
            or addr.get("county")
            or ""
        )
        state = addr.get("state") or ""
        postcode = addr.get("postcode") or ""
        road = addr.get("road") or addr.get("neighbourhood") or addr.get("suburb") or ""
        parts = [p for p in [road, city if city != road else "", state, postcode] if p]
        short_addr = ", ".join(parts) or str(body.get("display_name") or "")
        result = {
            "address": short_addr[:300],
            "city": str(city)[:120],
            "state": str(state)[:120],
        }
        cache.set(cache_key, result, timeout=60 * 60 * 24 * 7)
        return result
    except Exception as exc:
        logger.debug("Reverse geocode skipped for (%s, %s): %s", lat, lng, exc)
        return {}


def resolve_location_details(loc: dict[str, Any]) -> dict[str, Any]:
    """Enrich a parsed location dict with reverse-geocoded city/state/address when blank."""
    if not loc or loc.get("latitude") is None or loc.get("longitude") is None:
        return {}
    out = dict(loc)
    if not out.get("address") or not out.get("state"):
        rev = reverse_geocode(out["latitude"], out["longitude"])
        if rev:
            out["address"] = out.get("address") or rev.get("address", "")
            out["city"] = out.get("city") or rev.get("city", "")
            out["state"] = out.get("state") or rev.get("state", "")
    return out


def _load_pil_fonts(base_px: int):
    from PIL import ImageFont

    bold_candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf",
        "C:\\Windows\\Fonts\\segoeui.ttf",
    ]
    reg_candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
        "C:\\Windows\\Fonts\\segoeui.ttf",
    ]

    def _pick(paths, sz):
        for p in paths:
            if os.path.exists(p):
                try:
                    return ImageFont.truetype(p, sz)
                except Exception:
                    continue
        return ImageFont.load_default()

    return (
        _pick(bold_candidates, max(12, base_px)),
        _pick(reg_candidates, max(11, int(base_px * 0.88))),
        _pick(reg_candidates, max(10, int(base_px * 0.78))),
    )


def _wrap_line(draw, text: str, font, max_width: int, max_lines: int = 2) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        if draw.textlength(cand, font=font) <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    remaining = words[sum(len(l.split()) for l in lines) :]
    if len(lines) < max_lines and remaining:
        tail = " ".join(remaining)
        while len(tail) > 4 and draw.textlength(tail, font=font) > max_width:
            tail = tail[:-4].rstrip() + "..."
        lines.append(tail)
    elif len(lines) < max_lines:
        lines.append(cur)
    return lines[:max_lines]


def format_coord_label(lat: float | None, lng: float | None, accuracy: float | None = None) -> str:
    if lat is None or lng is None:
        return "GPS: Location permission unavailable"
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lng >= 0 else "W"
    acc_txt = f" (±{int(round(accuracy))}m)" if accuracy is not None else ""
    return f"Lat {abs(lat):.6f}° {ns} · Lon {abs(lng):.6f}° {ew}{acc_txt}"


def stamp_gps_overlay_on_image(
    upload,
    *,
    lat: float | None = None,
    lng: float | None = None,
    accuracy: float | None = None,
    address: str = "",
    captured_by: str = "",
    merchant_name: str = "",
    project_name: str = "",
    captured_at: datetime | None = None,
) -> tuple[ContentFile | None, str]:
    """
    Burn a crisp dark translucent corner badge with coordinates, place, timestamp & user
    onto the bottom-left corner of an image. Returns (ContentFile, jpeg_filename) or (None, orig).
    """
    from PIL import Image, ImageDraw, ImageOps

    orig_name = os.path.basename(getattr(upload, "name", None) or "live_photo.jpg")
    try:
        upload.seek(0)
        img = Image.open(upload)
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        # Keep giant camera uploads compact & sharp while preserving detail
        max_dim = 1800
        if max(img.size) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        base = img.convert("RGBA")
        w, h = base.size

        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        font_size = max(13, min(32, int(min(w, h) * 0.024)))
        f_bold, f_reg, f_small = _load_pil_fonts(font_size)

        dt_local = timezone.localtime(captured_at or timezone.now())
        ts_str = dt_local.strftime("%d %b %Y, %I:%M %p IST")

        rows: list[tuple[str, Any, tuple[int, int, int, int]]] = [
            (f"LIVE PHOTO · {ts_str}", f_bold, (56, 189, 248, 255)),
            (format_coord_label(lat, lng, accuracy), f_reg, (255, 255, 255, 255)),
        ]

        max_text_w = max(180, int(w * 0.56))
        if address:
            for ln in _wrap_line(draw, address, f_small, max_text_w, max_lines=2):
                rows.append((ln, f_small, (226, 232, 240, 245)))

        ctx_parts = [p for p in [captured_by, project_name, merchant_name] if p]
        if ctx_parts:
            ctx_txt = " · ".join(ctx_parts)
            for ln in _wrap_line(draw, ctx_txt, f_small, max_text_w, max_lines=1):
                rows.append((ln, f_small, (148, 163, 184, 245)))

        pad_x = max(12, int(font_size * 0.85))
        pad_y = max(10, int(font_size * 0.65))
        line_gap = max(4, int(font_size * 0.35))
        margin = max(12, int(min(w, h) * 0.025))

        measured_w = 0
        total_h = 0
        line_heights: list[int] = []
        for text, fnt, _col in rows:
            bbox = draw.textbbox((0, 0), text, font=fnt)
            tw = bbox[2] - bbox[0]
            th = max(font_size, bbox[3] - bbox[1])
            measured_w = max(measured_w, int(math.ceil(tw)))
            line_heights.append(th)
            total_h += th
        total_h += line_gap * max(0, len(rows) - 1)

        box_w = min(w - 2 * margin, measured_w + pad_x * 2 + 8)
        box_h = min(h - 2 * margin, total_h + pad_y * 2)
        x0 = margin
        y0 = max(margin, h - margin - box_h)
        x1 = x0 + box_w
        y1 = y0 + box_h
        radius = max(8, int(font_size * 0.6))

        draw.rounded_rectangle(
            [(x0, y0), (x1, y1)],
            radius=radius,
            fill=(15, 23, 42, 208),
            outline=(56, 189, 248, 175),
            width=max(1, font_size // 12),
        )
        # Accent bar along left side of corner badge
        bar_w = max(4, font_size // 4)
        draw.rounded_rectangle(
            [(x0 + 4, y0 + 6), (x0 + 4 + bar_w, y1 - 6)],
            radius=max(2, bar_w // 2),
            fill=(56, 189, 248, 255),
        )

        cy = y0 + pad_y
        tx = x0 + pad_x + bar_w + 4
        for (text, fnt, color), lh in zip(rows, line_heights):
            draw.text((tx, cy), text, font=fnt, fill=color)
            cy += lh + line_gap

        composed = Image.alpha_composite(base, overlay).convert("RGB")
        buf = io.BytesIO()
        composed.save(buf, format="JPEG", quality=88, optimize=True)
        stem, _ext = os.path.splitext(orig_name)
        jpeg_name = f"{stem}_geo.jpg"
        return ContentFile(buf.getvalue(), name=jpeg_name), jpeg_name
    except Exception as exc:
        logger.warning("Failed to stamp GPS overlay on %s: %s", orig_name, exc)
        return None, orig_name
