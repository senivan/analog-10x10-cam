"""Tests for frontend status callbacks, schematic SVG renderers, LTspice export, and UI."""

from dataclasses import replace
from pathlib import Path
import shutil

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from camera.circuits.components import timing_for
from camera.controller.timing import START, Timing
from camera.optics.scenes import frames
from camera.schematic import (
    PHASES,
    export_ltspice_asc,
    extract_snapshot,
    render_afe_svg,
    render_array_svg,
    render_pixel_svg,
)
from camera.schematic.ltspice import _PINS, _rotate
from camera.sensor.config import Config
from camera.simulation.acquire import Capture, acquire, build
from camera.simulation.backend import _NgspiceProgress


def _fake_traces(cfg: Config, *, pd_v=2.0, pga_v=1.5, adc_v=1.5):
    t = np.linspace(0.0, START + cfg.exposure + 0.002, 200)
    probe = cfg.probe_row * cfg.cols + cfg.probe_col
    base = {
        "time": t,
        "br": np.full_like(t, 3.0),
        "bs": np.full_like(t, pd_v),
        "cds": np.full_like(t, 1.1),
        "pga": np.full_like(t, pga_v),
        "filtered": np.full_like(t, adc_v),
        "adc": np.full_like(t, adc_v),
        f"pd{probe}": np.full_like(t, pd_v),
        f"x{probe}.hr": np.full_like(t, 3.0),
        f"x{probe}.hs": np.full_like(t, pd_v),
    }
    return base


def test_acquire_status_callback_with_2arg_and_3arg_simulators(tmp_path):
    cfg = Config(rows=2, cols=2)
    seq = frames("checkerboard", cfg)
    end = START + cfg.exposure + cfg.rows * cfg.cols * cfg.slot + 10e-6

    def two_arg_sim(deck, path):
        t = np.linspace(0.0, end, 50)
        return {
            "time": t,
            "br": np.full_like(t, 3.0),
            "bs": np.full_like(t, 2.0),
            "cds": np.full_like(t, 1.1),
            "pga": np.full_like(t, 1.1),
            "filtered": np.full_like(t, 1.1),
            "adc": np.full_like(t, 1.1),
            "pd0": np.full_like(t, 2.0),
            "x0.hr": np.full_like(t, 3.0),
            "x0.hs": np.full_like(t, 2.0),
        }

    events = []
    cap = acquire(cfg, seq, tmp_path / "ref.cir", simulator=two_arg_sim, on_status=events.append)
    assert cap.codes.shape == (2, 2)
    assert any("Preparing 2×2 reference" in e for e in events)
    assert any("Capture finished" in e for e in events)

    comp_cfg = Config(
        model="components",
        rows=2,
        cols=4,
        channels=4,
        partitioned=True,
        probe_row=1,
        probe_col=2,
    )
    comp_seq = frames("checkerboard", comp_cfg)
    seen_callbacks = []

    def three_arg_sim(deck, path, *, on_status=None):
        seen_callbacks.append(on_status is not None)
        if on_status:
            on_status(f"mock solved {path.name}")
        t = np.linspace(0.0, end, 50)
        return {
            "time": t,
            "br0": np.full_like(t, 3.0),
            "bs0": np.full_like(t, 2.0),
            "cds0": np.full_like(t, 1.0),
            "pga0": np.full_like(t, 1.0),
            "filtered0": np.full_like(t, 1.0),
            "adc0": np.full_like(t, 1.0),
            "xb0.pd1": np.full_like(t, 2.0),
            "xb0.x1.hr": np.full_like(t, 3.0),
            "xb0.x1.hs": np.full_like(t, 2.0),
        }

    comp_events = []
    acquire(
        comp_cfg,
        comp_seq,
        tmp_path / "comp.cir",
        simulator=three_arg_sim,
        on_status=comp_events.append,
    )
    assert seen_callbacks and all(seen_callbacks)
    assert any("Reusing cached solve" in e for e in comp_events)
    assert any("mock solved" in e for e in comp_events)


def test_ngspice_progress_filtering_and_throttling():
    messages = []
    prog = _NgspiceProgress(messages.append, "shared", min_interval=10.0)
    prog.handle("stdout   ")
    prog.handle("stderr Note: Starting dynamic gmin stepping")
    prog.handle("stderr Note: Starting dynamic gmin stepping")  # duplicate suppressed
    prog.handle("stdout Reference value :  1.00000e-03")
    prog.handle("stdout Reference value :  2.00000e-03")  # throttled non-important
    prog.handle("stderr Note: Dynamic gmin stepping completed")
    assert len(messages) == 3
    assert messages[0] == "ngspice (shared): Note: Starting dynamic gmin stepping"
    assert messages[1].startswith("ngspice (shared): Reference value")
    assert messages[2] == "ngspice (shared): Note: Dynamic gmin stepping completed"


def test_extract_snapshot_phases_and_clipping_flags():
    cfg = Config(rows=2, cols=2, probe_row=1, probe_col=1)
    samples = np.array([0.01005, 0.01009, 0.01013, 0.01017])
    traces = _fake_traces(cfg, pd_v=0.01, pga_v=4.98, adc_v=3.5)
    codes = np.full((2, 2), 4095, dtype=np.uint16)
    cap = Capture(traces=traces, samples=samples, volts=np.full((2, 2), 3.5), codes=codes, seconds=0.5)

    for phase in PHASES:
        snap = extract_snapshot(cfg, cap, phase)
        assert snap.phase == phase
        assert snap.flags["pd_saturated"] is True
        assert snap.flags["pga_clipped"] is True
        assert snap.flags["adc_clipped"] is True
        assert snap.probe_code == 4095


@pytest.mark.parametrize(
    "cfg",
    [
        Config(rows=1, cols=1),
        Config(rows=10, cols=10, cds=False, compressed=True, gain=8),
        Config(model="components", rows=4, cols=8, channels=2, partitioned=True, probe_row=3, probe_col=7),
        Config(model="components", rows=128, cols=128, channels=16, partitioned=True, probe_row=64, probe_col=100),
    ],
)
def test_svg_renderers_produce_valid_compact_output(cfg):
    arr_svg = render_array_svg(cfg)
    assert "<svg" in arr_svg and "</svg>" in arr_svg
    assert f"{cfg.rows}×{cfg.cols}" in arr_svg
    assert len(arr_svg.encode()) < 50_000

    snap = extract_snapshot(
        cfg,
        Capture(
            traces=_fake_traces(cfg),
            samples=np.linspace(0.01, 0.02, cfg.rows * cfg.cols),
            volts=np.full((cfg.rows, cfg.cols), 1.5),
            codes=np.full((cfg.rows, cfg.cols), 1861, dtype=np.uint16),
            seconds=0.1,
        ),
        "Probed Readout",
    )
    px_svg = render_pixel_svg(cfg, snap)
    afe_svg = render_afe_svg(cfg, snap)
    assert "<svg" in px_svg and "</svg>" in px_svg
    assert "<svg" in afe_svg and "</svg>" in afe_svg
    assert "1.500 V" in afe_svg


@pytest.mark.parametrize("model", ["reference", "components"])
@pytest.mark.parametrize("cds", [True, False])
@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("gain", [1, 8])
def test_ltspice_asc_export_connectivity_and_directives(model, cds, compressed, gain):
    cfg = Config(model=model, rows=2, cols=3, probe_row=1, probe_col=2, cds=cds, compressed=compressed, gain=gain)
    asc = export_ltspice_asc(cfg, frames("checkerboard", cfg))
    lines = asc.splitlines()
    assert lines[0] == "Version 4"
    assert lines[1].startswith("SHEET 1 ")
    assert "\x1a" not in asc

    wire_endpoints = set()
    flags = set()
    symbols = []
    directives = []
    current_sym = None
    for line in lines[2:]:
        parts = line.split()
        if not parts:
            continue
        tag = parts[0]
        if tag == "WIRE":
            x1, y1, x2, y2 = map(int, parts[1:5])
            assert all(c % 16 == 0 for c in (x1, y1, x2, y2))
            wire_endpoints.add((x1, y1))
            wire_endpoints.add((x2, y2))
        elif tag == "FLAG":
            x, y = int(parts[1]), int(parts[2])
            assert x % 16 == 0 and y % 16 == 0
            flags.add((x, y))
        elif tag == "SYMBOL":
            current_sym = {"sym": parts[1], "x": int(parts[2]), "y": int(parts[3]), "rot": parts[4]}
            symbols.append(current_sym)
        elif tag == "TEXT":
            directives.append(line)

    # Every symbol pin must connect to a wire endpoint or a net flag (zero dangling pins).
    connected = wire_endpoints | flags
    for s in symbols:
        for pname, (dx, dy) in _PINS[s["sym"]].items():
            rx, ry = _rotate(dx, dy, s["rot"])
            pt = (s["x"] + rx, s["y"] + ry)
            assert pt in connected, f"Dangling pin {pname} on {s} at {pt}"

    directive_blob = "\n".join(directives)
    assert "!.tran " in directive_blob
    assert ".temp " in directive_blob
    if model == "components":
        assert ".SUBCKT TL081" in directive_blob
        assert ".model s5971" in directive_blob
        assert ".model ald_n" in directive_blob
        if compressed:
            assert ".SUBCKT 1N4148" in directive_blob
    else:
        assert ".model gate SW" in directive_blob
        assert ".subckt amp5" in directive_blob
    assert asc.isascii()


@pytest.mark.parametrize("model", ["reference", "components"])
def test_generated_spice_decks_are_ascii(model):
    cfg = Config(model=model, rows=2, cols=2, noise=(model == "reference"))
    timing = timing_for(cfg) if model == "components" else Timing(cfg.exposure, cfg.slot, 4)
    deck = build(cfg, frames("checkerboard", cfg), timing)
    assert deck.isascii()


def test_streamlit_app_ui_smoke():
    app_path = Path(__file__).resolve().parent.parent / "app.py"
    at = AppTest.from_file(app_path, default_timeout=20).run()
    try:
        assert not at.exception
        # Reference mode: 6 stacked sliders (rows, cols, probe_row, probe_col, exposure, slot)
        assert len(at.sidebar.slider) == 6
        assert len(at.sidebar.number_input) == 6
        assert len(at.sidebar.select_slider) == 2

        # Shrink rows below previous probe_row: must clamp safely with no exception.
        at.sidebar.slider[2].set_value(5).run()  # probe_row = 5
        assert not at.exception
        at.sidebar.slider[0].set_value(3).run()  # rows = 3 -> probe_row clamps to 2
        assert not at.exception
        assert at.session_state["probe_row"] == 2

        # Switch to components mode and verify bank slider appears.
        at.sidebar.selectbox[1].set_value("components").run()
        assert not at.exception
        assert len(at.sidebar.slider) == 7

        # Clear log resets rolling log cleanly.
        assert len(at.session_state["status_log"]) >= 1
        clear_btns = [b for b in at.button if b.label == "Clear log"]
        assert clear_btns
        clear_btns[0].click().run()
        assert not at.exception
        assert at.session_state["status_log"] == []
    finally:
        if "directory" in at.session_state:
            shutil.rmtree(at.session_state["directory"], ignore_errors=True)
