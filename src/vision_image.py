"""Prepare single-image requests without modifying the stored census scan."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
from io import BytesIO
from math import sqrt

from PIL import Image, ImageOps

# The gateway checks the Base64 field, including padding, not the JPEG file size.
MAX_BASE64_BYTES = 10 * 1024 * 1024
MAX_EDGE = 8000
MIN_QUALITY = 85
MAX_QUALITY = 95
ASTRA_PATCH_LIMIT = 30_000


def astra_size(size):
    """Largest aspect-preserving image within Astra's rounded 32px patch budget."""
    width, height = size
    low, high = 1, min(max(size), MAX_EDGE)
    def scaled(edge):
        return tuple(max(1, round(d * edge / max(size))) for d in size)
    while low < high:
        mid = (low + high + 1) // 2
        w, h = scaled(mid)
        if ((w + 31) // 32) * ((h + 31) // 32) <= ASTRA_PATCH_LIMIT:
            low = mid
        else:
            high = mid - 1
    return scaled(low)


def encoded_size(data: bytes) -> int:
    return 4 * ((len(data) + 2) // 3)


@dataclass(frozen=True)
class PreparedImage:
    data: bytes
    mime: str
    size: tuple[int, int]
    quality: int | None = None

    def picture(self) -> dict:
        encoded = base64.b64encode(self.data).decode("ascii")
        if len(encoded) > MAX_BASE64_BYTES:
            raise ValueError("Image exceeds the encoded image budget")
        return {"type": "image_url", "image_url": {"url": f"data:{self.mime};base64,{encoded}"}}

    def diagnostics(self) -> dict:
        return {"size": list(self.size), "mime": self.mime, "jpeg_quality": self.quality,
                "base64_bytes": encoded_size(self.data), "sha256": hashlib.sha256(self.data).hexdigest()}


def _jpeg(image: Image.Image, quality: int) -> bytes:
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=quality, optimize=True, subsampling=0)
    return buffer.getvalue()


def adaptive_jpeg(source: Image.Image) -> PreparedImage:
    """Prefer resolution, then the highest fitting quality. Never recompress a trial JPEG."""
    edge = min(MAX_EDGE, max(source.size))
    while edge >= 1:
        scale = edge / max(source.size)
        size = tuple(max(1, round(d * scale)) for d in source.size)
        image = source if size == source.size else source.resize(size, Image.Resampling.LANCZOS)
        data = _jpeg(image, MAX_QUALITY)
        if encoded_size(data) <= MAX_BASE64_BYTES:
            return PreparedImage(data, "image/jpeg", image.size, MAX_QUALITY)

        best = _jpeg(image, MIN_QUALITY)
        required = encoded_size(best)
        if required <= MAX_BASE64_BYTES:
            low, high = MIN_QUALITY, MAX_QUALITY
            while high - low > 1:
                mid = (low + high) // 2
                data = _jpeg(image, mid)
                if encoded_size(data) <= MAX_BASE64_BYTES:
                    low, best = mid, data
                else:
                    high = mid
            return PreparedImage(best, "image/jpeg", image.size, low)

        # File size is approximately proportional to area. Always shrink on a miss.
        edge = min(edge - 1, int(edge * sqrt(MAX_BASE64_BYTES / required)))
    raise ValueError("Cannot fit scan within the encoded image budget")


def prepare_scan(original: bytes, model: str = "") -> PreparedImage:
    with Image.open(BytesIO(original)) as scan:
        astra = model.split("/")[-1] == "gpt-6.3-astra"
        resize = astra and astra_size(scan.size) != scan.size
        if (scan.format in ("JPEG", "PNG") and scan.mode in ("RGB", "L", "RGBA")
                and not resize
                and not getattr(scan, "is_animated", False) and max(scan.size) <= MAX_EDGE
                and encoded_size(original) <= MAX_BASE64_BYTES):
            scan.verify()
            return PreparedImage(original, Image.MIME[scan.format], scan.size)
        image = ImageOps.exif_transpose(scan) if scan.getexif().get(274, 1) != 1 else scan
        if image.mode not in ("RGB", "L"):
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        if resize:
            image = image.resize(astra_size(image.size), Image.Resampling.LANCZOS)
        # Retain strokes losslessly on compact TIFFs and other non-native inputs.
        if max(image.size) <= MAX_EDGE and scan.format not in ("JPEG", "PNG"):
            buffer = BytesIO()
            image.save(buffer, "PNG")
            if encoded_size(buffer.getvalue()) <= MAX_BASE64_BYTES:
                return PreparedImage(buffer.getvalue(), "image/png", image.size)
        return adaptive_jpeg(image)
