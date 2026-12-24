"""Compress still images after GPS extraction, before writing to local or S3 storage."""
from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from PIL import Image, ImageOps


def compact_image(upload, name):
    try:
        upload.seek(0)
        if Path(name).suffix.lower() in (".heic", ".heif"):
            from pillow_heif import register_heif_opener
            register_heif_opener()
        with Image.open(upload) as image:
            if getattr(image, "is_animated", False) or image.width * image.height > 50_000_000:
                return None
            image.draft("RGB", (1600, 1600))
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            frame = ImageOps.exif_transpose(image)
            frame = frame.convert("RGBA" if ("A" in frame.getbands() or "transparency" in frame.info) else "RGB")
            frame.info.clear()
            # Keep small text readable. Reduce quality only for larger photos.
            for edge, quality in ((1600, 76), (1440, 66), (1200, 60)):
                frame.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                data = BytesIO()
                frame.save(data, "WEBP", quality=quality, method=5)
                if data.tell() <= 180 * 1024:
                    break
            if image.format == "WEBP" and upload.size <= data.tell():
                return None
            result = ContentFile(data.getvalue(), name=Path(name).stem + ".webp")
            result.content_type = "image/webp"
            return result
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        # Preserve unsupported formats instead of losing the submitted attachment.
        return None
    finally:
        upload.seek(0)
