"""Read the coordinate line on legacy Trackbook camera uploads locally."""
import io
import logging
import os
import re
import subprocess

from PIL import Image

from .geo import extract_location_payload


def _read_line(png):
    return subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "7"],
        input=png, capture_output=True, check=True, timeout=3,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    ).stdout.decode("utf8", errors="replace")


def camera_stamp_location(upload):
    # The app flattens its overlay into JPEG pixels, discarding EXIF.
    try:
        upload.seek(0)
        with Image.open(upload) as photo:
            w, h = photo.size
            if photo.format not in ("JPEG", "WEBP") or w * h > 16000000 or min(w, h) < 340:
                return {}
            unit = min(w, h) / 34
            # Match the orange left border before running OCR on any document.
            r, g, b = photo.convert("RGB").getpixel((round(.17 * unit), round(h - 4 * unit)))
            if not (r > 185 and 55 < g < 155 and b < 95 and r - g > 85):
                return {}
            strip = photo.crop((round(.8 * unit), round(h - 4.7 * unit),
                                min(w, round(20 * unit)), round(h - 3.25 * unit)))
            line = strip.convert("L").resize((round(strip.width * 42 / unit), 61))
            buf = io.BytesIO()
            line.point(lambda x: 0 if x > 165 else 255).save(buf, "PNG")
        match = re.search(r"\bLat\s*(-?\d{1,2}\.\d{6})[°º ]*\s*Long\s*(-?\d{1,3}\.\d{6})(?!\d)",
                          _read_line(buf.getvalue()), re.I)
        if match:
            return extract_location_payload({"latitude": match[1], "longitude": match[2],
                                             "source": "photo_stamp_ocr"})
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, subprocess.SubprocessError) as exc:
        logging.getLogger(__name__).warning("Camera stamp unavailable (%s)", type(exc).__name__)
    finally:
        upload.seek(0)
    return {}
