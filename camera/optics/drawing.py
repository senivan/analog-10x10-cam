"""Pure-Python helpers for the in-app pixel-grid drawing mode."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

DEFAULT_BACKGROUND = 1.0
VALUE_SCALE = 1000


def blank_canvas(
    rows: int, cols: int, *, level: float = DEFAULT_BACKGROUND
) -> np.ndarray:
    """Create a uniform (rows, cols) linear optical-power grid in [0, 1]."""
    if rows < 1 or cols < 1:
        raise ValueError(f"Canvas dimensions must be positive, got ({rows}, {cols})")
    clamped = float(np.clip(level, 0.0, 1.0))
    return np.full((rows, cols), clamped, dtype=np.float32)


def resample_canvas(grid: np.ndarray, rows: int, cols: int) -> np.ndarray:
    """Resample a linear optical-power grid to (rows, cols).

    Uses nearest-neighbor along upscaled axes so pixel art stays crisp and
    box area-averaging along downscaled axes so optical power is conserved.
    """
    if rows < 1 or cols < 1:
        raise ValueError(f"Target dimensions must be positive, got ({rows}, {cols})")
    arr = np.clip(np.asarray(grid, dtype=np.float32), 0.0, 1.0)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D grid, got shape {arr.shape}")
    src_rows, src_cols = arr.shape
    if (src_rows, src_cols) == (rows, cols):
        return arr.copy()

    im = Image.fromarray(arr, mode="F")
    if rows != src_rows:
        y_filter = (
            Image.Resampling.NEAREST if rows > src_rows else Image.Resampling.BOX
        )
        im = im.resize((src_cols, rows), y_filter)
    if cols != src_cols:
        x_filter = (
            Image.Resampling.NEAREST if cols > src_cols else Image.Resampling.BOX
        )
        im = im.resize((cols, rows), x_filter)
    return np.clip(np.asarray(im, dtype=np.float32), 0.0, 1.0)


def linear_to_srgb_uint8(levels: np.ndarray) -> np.ndarray:
    """Encode linear optical power in [0, 1] as 8-bit sRGB grayscale values.

    This is the inverse of the sRGB-to-linear luminance conversion in
    ``camera.optics.scenes.scene``, so saved PNGs round-trip faithfully when
    re-uploaded via the "Image file" optical input.
    """
    linear = np.clip(np.asarray(levels, dtype=np.float64), 0.0, 1.0)
    srgb = np.where(
        linear <= 0.0031308,
        12.92 * linear,
        1.055 * np.power(linear, 1.0 / 2.4) - 0.055,
    )
    return np.rint(np.clip(srgb, 0.0, 1.0) * 255.0).astype(np.uint8)


def encode_srgb_png(levels: np.ndarray) -> bytes:
    """Encode a 2D linear optical-power grid as a native rows x cols sRGB PNG."""
    gray = linear_to_srgb_uint8(levels)
    buf = BytesIO()
    Image.fromarray(gray, mode="L").save(buf, format="PNG")
    return buf.getvalue()


def save_scene_png(path: Path, levels: np.ndarray) -> None:
    """Write a native rows x cols sRGB-encoded PNG to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_srgb_png(levels))


def encode_grid_payload(levels: np.ndarray) -> list[int]:
    """Serialize a 2D linear power grid to flat 0..VALUE_SCALE integers for JS."""
    clamped = np.clip(np.asarray(levels, dtype=np.float64), 0.0, 1.0)
    return np.rint(clamped * VALUE_SCALE).astype(int).ravel().tolist()


def decode_grid_payload(payload: Any) -> tuple[str, np.ndarray] | None:
    """Parse a trigger payload from the pixel editor component.

    Returns ``(token, grid)`` or ``None`` if the payload is empty or malformed.
    """
    if not isinstance(payload, dict):
        return None
    try:
        token = str(payload["token"])
        rows = int(payload["rows"])
        cols = int(payload["cols"])
        raw = payload["pixels"]
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not token
        or rows < 1
        or cols < 1
        or not isinstance(raw, list)
        or len(raw) != rows * cols
    ):
        return None
    arr = np.asarray(raw, dtype=np.float32).reshape((rows, cols)) / float(VALUE_SCALE)
    return token, np.clip(arr, 0.0, 1.0)
