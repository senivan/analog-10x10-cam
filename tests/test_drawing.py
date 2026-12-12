"""Tests for in-app pixel-grid drawing helpers, sRGB round-trip, and Streamlit Draw mode."""

from io import BytesIO
from pathlib import Path
import shutil

import numpy as np
from PIL import Image
import pytest
from streamlit.testing.v1 import AppTest

from camera.optics.drawing import (
    VALUE_SCALE,
    blank_canvas,
    decode_grid_payload,
    encode_grid_payload,
    encode_srgb_png,
    linear_to_srgb_uint8,
    resample_canvas,
    save_scene_png,
)
from camera.optics.scenes import scene


def test_blank_canvas_defaults_and_validation():
    grid = blank_canvas(6, 10)
    assert grid.shape == (6, 10)
    assert grid.dtype == np.float32
    assert np.all(grid == 1.0)

    clamped = blank_canvas(2, 2, level=-0.5)
    assert np.all(clamped == 0.0)

    with pytest.raises(ValueError):
        blank_canvas(0, 5)
    with pytest.raises(ValueError):
        blank_canvas(5, -1)


def test_resample_canvas_upscale_downscale_and_mixed():
    checker = np.array([[0.0, 1.0], [1.0, 0.0]], dtype=np.float32)

    # Upscale uses nearest-neighbor so binary pixels remain crisp.
    up = resample_canvas(checker, 4, 4)
    assert up.shape == (4, 4)
    assert set(np.unique(up).tolist()) == {0.0, 1.0}
    assert up[0, 0] == 0.0 and up[0, 1] == 0.0
    assert up[0, 2] == 1.0 and up[0, 3] == 1.0

    # Downscale uses box area-averaging so optical power is conserved.
    down = resample_canvas(up, 2, 2)
    assert np.allclose(down, checker)
    avg = resample_canvas(checker, 1, 1)
    assert np.allclose(avg, [[0.5]])

    # Mixed non-square resize (downscale rows, upscale cols).
    rect = np.array(
        [[0.0, 1.0], [1.0, 0.0], [0.5, 0.5], [0.5, 0.5]], dtype=np.float32
    )
    mixed = resample_canvas(rect, 2, 6)
    assert mixed.shape == (2, 6)
    assert np.allclose(mixed[0, :3], 0.5)
    assert np.allclose(mixed[0, 3:], 0.5)
    assert np.allclose(mixed[1, :], 0.5)

    # Same-shape resize returns a copy.
    same = resample_canvas(checker, 2, 2)
    same[0, 0] = 0.25
    assert checker[0, 0] == 0.0


def test_srgb_png_exact_round_trip_with_scenes_loader(tmp_path):
    levels = np.array(
        [
            [0.0, 0.01, 0.1, 0.25, 0.5, 0.75, 1.0],
            [1.0, 0.8, 0.6, 0.4, 0.2, 0.05, 0.0],
        ],
        dtype=np.float32,
    )
    png_bytes = encode_srgb_png(levels)
    with Image.open(BytesIO(png_bytes)) as im:
        assert im.size == (7, 2)  # native (cols, rows)
        assert im.mode == "L"

    # Midtone 0.5 linear encodes near sRGB 188, not raw 128.
    encoded = linear_to_srgb_uint8(np.array([[0.0, 0.5, 1.0]]))
    assert encoded[0, 0] == 0
    assert 186 <= encoded[0, 1] <= 190
    assert encoded[0, 2] == 255

    path = tmp_path / "scene.png"
    save_scene_png(path, levels)
    reloaded = scene(str(path), levels.shape)
    assert reloaded.shape == levels.shape
    assert np.allclose(reloaded, levels, atol=0.005)


def test_grid_payload_round_trip_and_malformed():
    grid = np.array([[0.0, 0.333, 1.0], [0.5, 0.75, 0.125]], dtype=np.float32)
    raw = encode_grid_payload(grid)
    assert len(raw) == 6
    assert raw[0] == 0 and raw[2] == VALUE_SCALE

    decoded = decode_grid_payload(
        {"token": "abc:1", "rows": 2, "cols": 3, "pixels": raw}
    )
    assert decoded is not None
    token, arr = decoded
    assert token == "abc:1"
    assert arr.shape == (2, 3)
    assert np.allclose(arr, grid, atol=0.001)

    assert decode_grid_payload(None) is None
    assert decode_grid_payload({}) is None
    assert decode_grid_payload({"token": "", "rows": 2, "cols": 2, "pixels": [0] * 4}) is None
    assert decode_grid_payload({"token": "x:1", "rows": 2, "cols": 2, "pixels": [0] * 3}) is None
    assert decode_grid_payload({"token": "x:1", "rows": 0, "cols": 2, "pixels": []}) is None


def test_streamlit_draw_mode_smoke_resize_and_persistence():
    app_path = Path(__file__).resolve().parent.parent / "app.py"
    at = AppTest.from_file(app_path, default_timeout=20).run()
    try:
        assert not at.exception
        assert "Draw" in at.sidebar.selectbox[0].options

        # Switch to Draw mode: initializes a 10x10 bright (1.0) canvas.
        at.sidebar.selectbox[0].set_value("Draw").run()
        assert not at.exception
        assert at.session_state["draw_grid"].shape == (10, 10)
        assert np.all(at.session_state["draw_grid"] == 1.0)

        # Simulate a user drawing a specific pattern into the canonical grid.
        custom = blank_canvas(10, 10)
        custom[2:6, 3:7] = 0.0
        custom[0, 0] = 0.5
        at.session_state["draw_canonical"] = custom.copy()
        at.session_state["draw_grid"] = custom.copy()

        # Resize rows 10 -> 4: resamples cleanly to (4, 10).
        at.sidebar.slider[0].set_value(4).run()
        assert not at.exception
        assert at.session_state["draw_grid"].shape == (4, 10)
        assert at.session_state["draw_canonical"].shape == (10, 10)

        # Resize rows back 4 -> 10: restores original 10x10 canonical drawing losslessly.
        at.sidebar.slider[0].set_value(10).run()
        assert not at.exception
        assert at.session_state["draw_grid"].shape == (10, 10)
        assert np.allclose(at.session_state["draw_grid"], custom)

        # Switch away to another optical input and back: drawing persists.
        at.sidebar.selectbox[0].set_value("checkerboard").run()
        assert not at.exception
        at.sidebar.selectbox[0].set_value("Draw").run()
        assert not at.exception
        assert np.allclose(at.session_state["draw_grid"], custom)
    finally:
        if "directory" in at.session_state:
            shutil.rmtree(at.session_state["directory"], ignore_errors=True)


def test_streamlit_draw_mode_acquire_saves_scene_png():
    app_path = Path(__file__).resolve().parent.parent / "app.py"
    at = AppTest.from_file(app_path, default_timeout=30).run()
    try:
        assert not at.exception
        at.sidebar.selectbox[0].set_value("Draw").run()
        at.sidebar.slider[0].set_value(2).run()  # rows = 2
        at.sidebar.slider[1].set_value(2).run()  # cols = 2
        assert not at.exception

        pattern = np.array([[0.0, 0.5], [0.75, 1.0]], dtype=np.float32)
        at.session_state["draw_canonical"] = pattern.copy()
        at.session_state["draw_grid"] = pattern.copy()

        acquire_btns = [b for b in at.sidebar.button if b.label == "Acquire"]
        assert acquire_btns
        acquire_btns[0].click().run()
        assert not at.exception
        assert "capture" in at.session_state
        assert at.session_state["capture"].codes.shape == (2, 2)

        scene_path = at.session_state["directory"] / "scene.png"
        assert scene_path.exists()
        reloaded = scene(str(scene_path), (2, 2))
        assert np.allclose(reloaded, pattern, atol=0.005)
    finally:
        if "directory" in at.session_state:
            shutil.rmtree(at.session_state["directory"], ignore_errors=True)
