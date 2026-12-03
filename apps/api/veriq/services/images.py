"""Upload hardening: sniff type, decode with limits, re-encode to clean JPEG.

Re-encoding strips EXIF/GPS metadata and neutralises polyglot files.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 50_000_000
MAX_SIDE = 2400
MIN_SIDE = 320


class ImageRejected(ValueError):
    pass


def _sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def sanitize_image(data: bytes, *, max_bytes: int) -> bytes:
    if not data:
        raise ImageRejected("empty_file")
    if len(data) > max_bytes:
        raise ImageRejected("file_too_large")
    if _sniff(data) is None:
        raise ImageRejected("unsupported_type")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            if min(img.size) < MIN_SIDE:
                raise ImageRejected("image_too_small")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=92, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as e:
        raise ImageRejected("corrupt_image") from e


def to_bgr(jpeg: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(jpeg)) as img:
        rgb = np.asarray(img.convert("RGB"))
    return rgb[:, :, ::-1].copy()
