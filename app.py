"""Local Streamlit instrument. Launch with streamlit run app.py."""

from datetime import datetime
from hashlib import sha256
from pathlib import Path
from queue import SimpleQueue
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Event, Thread
from time import perf_counter

import matplotlib.pyplot as plt
import numpy as np
from PIL import Image
import streamlit as st

from camera.circuits.components import columns, timing_for
from camera.cli import save_capture
from camera.controller.timing import START, Timing
from camera.optics.drawing import (
    blank_canvas,
    encode_srgb_png,
    resample_canvas,
    save_scene_png,
)
from camera.optics.scenes import PATTERNS, frames
from camera.ui import render_pixel_editor
from camera.schematic import (
    PHASES,
    export_ltspice_asc,
    extract_snapshot,
    render_afe_svg,
    render_array_svg,
    render_pixel_svg,
)
from camera.sensor.config import Config
from camera.simulation.acquire import acquire, build

_MAX_LOG_ENTRIES = 80


def pixels(levels):
    height, width = levels.shape
    scale = max(1, 300 // max(width, height))
    return Image.fromarray(np.uint8(np.clip(levels, 0, 1) * 255)).resize(
        (width * scale, height * scale), Image.Resampling.NEAREST
    )


def _init_status_state() -> None:
    if "status_log" not in st.session_state:
        st.session_state.status_log = []
    if "status_state" not in st.session_state:
        st.session_state.status_state = "idle"
    if "status_label" not in st.session_state:
        st.session_state.status_label = "Ready — configure sensor and click Acquire"


def _log_event(message: str, *, level: str = "info") -> None:
    _init_status_state()
    stamp = datetime.now().strftime("%H:%M:%S")
    entries = st.session_state.status_log
    entries.append({"time": stamp, "level": level, "message": message})
    if len(entries) > _MAX_LOG_ENTRIES:
        del entries[:-_MAX_LOG_ENTRIES]


def _format_log_markdown(entries: list[dict]) -> str:
    if not entries:
        return "_No state updates recorded yet._"
    lines = []
    for entry in entries:
        prefix = {"error": "ERROR", "success": "OK", "info": "INFO"}.get(
            entry["level"], "INFO"
        )
        lines.append(f"- `{entry['time']}` **[{prefix}]** {entry['message']}")
    return "\n".join(lines)


def _render_status_bar(slot) -> None:
    _init_status_state()
    state = st.session_state.status_state
    st_state = "error" if state == "error" else "complete"
    expanded = state == "error"
    with slot.status(st.session_state.status_label, state=st_state, expanded=expanded):
        st.markdown(_format_log_markdown(st.session_state.status_log))
        if st.session_state.status_log and st.button("Clear log", key="clear_status_log"):
            st.session_state.status_log = []
            st.session_state.status_state = "idle"
            st.session_state.status_label = "Ready — log cleared"
            st.rerun()


def stacked_number_slider(
    container,
    label: str,
    *,
    key: str,
    min_value,
    max_value,
    default,
    step,
    is_float: bool = False,
    fmt: str | None = None,
):
    """Render a label + clean number box on row 1 and a synced slider on row 2."""
    cast = float if is_float else int
    raw = st.session_state.get(key, default)
    clamped = cast(min(max_value, max(min_value, cast(raw))))
    st.session_state[key] = clamped
    num_key = f"{key}_num"
    sld_key = f"{key}_sld"
    st.session_state[num_key] = clamped
    st.session_state[sld_key] = clamped

    def _from_num():
        val = cast(min(max_value, max(min_value, cast(st.session_state[num_key]))))
        st.session_state[key] = val
        st.session_state[sld_key] = val

    def _from_sld():
        val = cast(min(max_value, max(min_value, cast(st.session_state[sld_key]))))
        st.session_state[key] = val
        st.session_state[num_key] = val

    lbl_col, num_col = container.columns([1.65, 1.0], vertical_alignment="center")
    lbl_col.markdown(
        f'<span style="font-size:0.875rem;font-weight:500;">{label}</span>',
        unsafe_allow_html=True,
    )
    num_col.number_input(
        label,
        min_value=cast(min_value),
        max_value=cast(max_value),
        step=cast(0.1 if is_float else 1),
        format=fmt,
        key=num_key,
        label_visibility="collapsed",
        on_change=_from_num,
    )
    container.slider(
        label,
        min_value=cast(min_value),
        max_value=cast(max_value),
        step=cast(step),
        key=sld_key,
        label_visibility="collapsed",
        on_change=_from_sld,
    )
    return st.session_state[key]


st.set_page_config(page_title="Global shutter camera", layout="wide")
st.markdown(
    """
    <style>
    [data-testid="stNumberInputStepDown"],
    [data-testid="stNumberInputStepUp"] {
        display: none !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stSlider"] {
        margin-top: -0.35rem;
        margin-bottom: 0.25rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
st.title("Global shutter camera")
status_slot = st.empty()
_init_status_state()

panel = st.sidebar
source = panel.selectbox("Optical input", (*PATTERNS, "Image file", "Draw"), index=1)
upload = (
    panel.file_uploader(
        "sRGB image", type=["png", "jpg", "jpeg", "bmp", "tiff", "webp"]
    )
    if source == "Image file"
    else None
)
model = panel.selectbox("Analog circuit", ("reference", "components"))
solver = (
    panel.selectbox(
        "Solver",
        ("auto", "segmented", "monolithic"),
        help="Segmented splits the readout into verified parallel time windows. "
        "Monolithic solves the whole frame as one deck.",
    )
    if model == "reference"
    else "auto"
)
rows = stacked_number_slider(
    panel,
    "Sensor height (rows)",
    key="rows",
    min_value=1,
    max_value=128,
    default=10,
    step=1,
)
cols = stacked_number_slider(
    panel,
    "Sensor width (columns)",
    key="cols",
    min_value=1,
    max_value=128,
    default=10,
    step=1,
)
channels = (
    stacked_number_slider(
        panel,
        "Parallel readout banks",
        key="channels",
        min_value=1,
        max_value=cols,
        default=1,
        step=1,
    )
    if model == "components" and cols > 1
    else 1
)
partitioned = (
    panel.checkbox("Simulate banks separately", value=False) if channels > 1 else False
)
probe_row = (
    stacked_number_slider(
        panel,
        "Probe row (zero based)",
        key="probe_row",
        min_value=0,
        max_value=rows - 1,
        default=0,
        step=1,
    )
    if rows > 1
    else 0
)
probe_col = (
    stacked_number_slider(
        panel,
        "Probe column (zero based)",
        key="probe_col",
        min_value=0,
        max_value=cols - 1,
        default=0,
        step=1,
    )
    if cols > 1
    else 0
)
exposure_ms = stacked_number_slider(
    panel,
    "Exposure (ms)",
    key="exposure_ms",
    min_value=1.0,
    max_value=1000.0,
    default=10.0,
    step=1.0,
    is_float=True,
    fmt="%.1f",
)
gain = panel.select_slider(
    "Analog gain",
    options=(1, 2, 4, 8, 16),
    value=1,
    format_func=lambda g: f"{g}×",
)
bits = panel.select_slider("ADC bits", options=(8, 10, 12), value=12)
cds = panel.checkbox("Correlated double sampling", True)
compressed = panel.checkbox("Diode compression")
slot_us = stacked_number_slider(
    panel,
    "Pixel slot (μs)",
    key="slot_us",
    min_value=1.0,
    max_value=1000.0,
    default=40.0,
    step=1.0,
    is_float=True,
    fmt="%.1f",
)

cfg = Config(
    rows=rows,
    cols=cols,
    model=model,
    solver=solver,
    channels=channels,
    partitioned=partitioned,
    probe_row=probe_row,
    probe_col=probe_col,
    exposure=exposure_ms / 1000.0,
    gain=gain,
    bits=bits,
    cds=cds,
    compressed=compressed,
    slot=slot_us * 1e-6,
)

if source == "Image file" and upload is None:
    _render_status_bar(status_slot)
    st.info("Select an image to preview or acquire.")
    st.stop()

if "directory" not in st.session_state:
    Path("results/ui").mkdir(parents=True, exist_ok=True)
    st.session_state.directory = Path(mkdtemp(prefix="capture-", dir="results/ui"))
out = st.session_state.directory

drawn_grid: np.ndarray | None = None
if source == "Draw":
    if "draw_canonical" not in st.session_state:
        initial = blank_canvas(cfg.rows, cfg.cols)
        st.session_state.draw_canonical = initial
        st.session_state.draw_grid = initial.copy()
    elif st.session_state.draw_grid.shape != (cfg.rows, cfg.cols):
        st.session_state.draw_grid = resample_canvas(
            st.session_state.draw_canonical, cfg.rows, cfg.cols
        )
    drawn_grid = st.session_state.draw_grid

    editor_hdr, editor_dl = st.columns([3.0, 1.0], vertical_alignment="center")
    editor_hdr.subheader("Pixel Grid Editor")
    dl_slot = editor_dl.empty()

    edit = render_pixel_editor(
        drawn_grid,
        probe_row=cfg.probe_row,
        probe_col=cfg.probe_col,
        key="pixel_editor",
    )
    if edit is not None:
        token, edited_grid = edit
        if (
            token != st.session_state.get("draw_last_token")
            and edited_grid.shape == (cfg.rows, cfg.cols)
        ):
            st.session_state.draw_last_token = token
            st.session_state.draw_canonical = edited_grid
            st.session_state.draw_grid = edited_grid
            drawn_grid = edited_grid

    dl_slot.download_button(
        "Download PNG",
        data=encode_srgb_png(drawn_grid),
        file_name=f"drawing_{cfg.rows}x{cfg.cols}.png",
        mime="image/png",
        key="download_drawing_png",
    )
    stimulus = [(0.0, drawn_grid.astype(float))]
    draw_hash = sha256(drawn_grid.tobytes()).hexdigest()[:12]
    scene_sig = ("Draw", draw_hash, cfg.rows, cfg.cols, len(stimulus), round(cfg.exposure, 9))
else:
    if upload:
        # Streamlit reruns this script on every widget change, and a new run can
        # start while an earlier one is still reading the image. Never rewrite the
        # file in place: store each upload once, under its content hash, and only
        # rename it into place after it is complete.
        data = upload.getvalue()
        suffix = Path(upload.name).suffix.lower()
        input_file = out / f"input-{sha256(data).hexdigest()[:16]}{suffix}"
        if not input_file.exists():
            with NamedTemporaryFile(dir=out, suffix=".part", delete=False) as part:
                part.write(data)
            try:
                Path(part.name).replace(input_file)
                _log_event(f"Staged uploaded image '{upload.name}' ({len(data):,} bytes)")
            except PermissionError:
                # Another run already placed identical bytes and has the file open.
                Path(part.name).unlink(missing_ok=True)
        source = str(input_file)

    stimulus = frames(source, cfg)
    scene_sig = (source, cfg.rows, cfg.cols, len(stimulus), round(cfg.exposure, 9))
if st.session_state.get("last_scene_sig") != scene_sig:
    st.session_state.last_scene_sig = scene_sig
    _log_event(
        f"Prepared {cfg.rows}×{cfg.cols} optical stimulus ({len(stimulus)} frame(s))"
    )

left, right = st.columns(2)
left.image(pixels(stimulus[0][1]), caption="Incident power at t = 0", width=300)

previous = st.session_state.get("capture")
estimate = previous.seconds if previous and st.session_state.settings == cfg else None
if estimate is not None:
    panel.caption(f"Previous runtime at these settings: {estimate:.2f} s")
else:
    panel.caption(
        "Runtime reference (14-core M3 Max): reference 10×10 ≈ 0.2 s, 32×32 ≈ 1 s "
        "segmented. Components 10×10 ≈ 3 min in one bank, ≈ 3 s with ten "
        "simulated-separately banks."
    )

if panel.button("Acquire"):
    _log_event(
        f"Starting {cfg.rows}×{cfg.cols} {cfg.model} acquisition "
        f"(gain {cfg.gain}×, {cfg.exposure * 1000:g} ms)"
    )
    events: SimpleQueue[str] = SimpleQueue()
    done = Event()
    outcome: dict[str, object] = {}
    run_start = perf_counter()

    def _worker() -> None:
        try:
            outcome["result"] = acquire(
                cfg, stimulus, out / "camera.cir", on_status=events.put
            )
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = exc
        finally:
            done.set()

    worker = Thread(target=_worker, daemon=True)
    worker.start()

    latest_msg = "Starting acquisition..."
    with status_slot.status(latest_msg, state="running", expanded=True) as live_box:
        log_placeholder = st.empty()
        log_placeholder.markdown(_format_log_markdown(st.session_state.status_log))
        while not done.wait(0.15):
            updated = False
            while not events.empty():
                latest_msg = events.get_nowait()
                _log_event(latest_msg)
                updated = True
            elapsed = perf_counter() - run_start
            live_box.update(
                label=f"Running ({elapsed:.1f} s) — {latest_msg}",
                state="running",
                expanded=True,
            )
            if updated:
                log_placeholder.markdown(
                    _format_log_markdown(st.session_state.status_log)
                )
        worker.join()
        while not events.empty():
            latest_msg = events.get_nowait()
            _log_event(latest_msg)
        log_placeholder.markdown(_format_log_markdown(st.session_state.status_log))

    total_elapsed = perf_counter() - run_start
    if "error" in outcome:
        err = outcome["error"]
        _log_event(f"Acquisition failed: {err}", level="error")
        st.session_state.status_state = "error"
        st.session_state.status_label = (
            f"Acquisition failed after {total_elapsed:.2f} s: {err}"
        )
        _render_status_bar(status_slot)
        st.error(f"Acquisition failed: {err}")
    else:
        result = outcome["result"]
        _log_event("Saving capture outputs...")
        save_capture(out, cfg, result)
        if drawn_grid is not None:
            save_scene_png(out / "scene.png", drawn_grid)
        st.session_state.capture = result
        st.session_state.settings = cfg
        st.session_state.capture_scene_sig = scene_sig
        solve = result.diagnostics
        _log_event(
            f"Saved capture to {out} ({result.seconds:.2f} s, "
            f"{solve.get('solver')}, {solve.get('decks_solved')} deck(s))",
            level="success",
        )
        st.session_state.status_state = "complete"
        st.session_state.status_label = (
            f"Completed in {result.seconds:.2f} s · "
            f"{solve.get('solver')}, {solve.get('decks_solved')} deck(s)"
        )
        _render_status_bar(status_slot)
else:
    _render_status_bar(status_slot)

if "capture" in st.session_state:
    r = st.session_state.capture
    used = st.session_state.settings
    right.image(
        pixels(r.codes / (2**used.bits - 1)),
        caption="Last acquisition · ADC codes",
        width=300,
    )
    clipped = np.count_nonzero((r.volts < 0) | (r.volts >= used.adc_range))
    solve = r.diagnostics
    st.caption(
        f"{used.exposure*1000:g} ms · gain {used.gain}× · {used.bits} bits · "
        f"{clipped} ADC inputs outside range · {r.seconds:.2f} s "
        f"({solve.get('solver')}, {solve.get('decks_solved')} decks) · {out}"
    )

# ---- CIRCUIT SCHEMATIC & EXPORTS ----
st.subheader("Circuit Schematic")


def _cir_for_download() -> str:
    if (
        st.session_state.get("settings") == cfg
        and st.session_state.get("capture_scene_sig") == scene_sig
        and (out / "camera.cir").exists()
    ):
        return (out / "camera.cir").read_text(encoding="utf-8")
    timing = (
        timing_for(cfg)
        if cfg.model == "components"
        else Timing(cfg.exposure, cfg.slot, cfg.rows * cfg.cols)
    )
    return build(cfg, stimulus, timing)


dl_asc, dl_cir, _ = st.columns([1.3, 1.3, 2.4])
dl_asc.download_button(
    "Download LTspice (.asc)",
    data=lambda: export_ltspice_asc(cfg, stimulus),
    file_name=f"camera_{cfg.model}_{cfg.rows}x{cfg.cols}.asc",
    mime="text/plain",
)
dl_cir.download_button(
    "Download SPICE (.cir)",
    data=_cir_for_download,
    file_name=f"camera_{cfg.model}_{cfg.rows}x{cfg.cols}.cir",
    mime="text/plain",
)

array_snap = None
circuit_snap = None
if "capture" in st.session_state:
    phase = st.radio("Annotated phase", PHASES, index=2, horizontal=True)
    used = st.session_state.settings
    stale = used != cfg or st.session_state.get("capture_scene_sig") != scene_sig
    if used.model == cfg.model:
        circuit_snap = extract_snapshot(
            used, st.session_state.capture, phase, stale=stale
        )
        array_snap = circuit_snap
    if stale:
        st.caption(
            "Voltage annotations reflect the last acquisition; click Acquire to refresh for current settings."
        )
    elif circuit_snap is not None:
        st.caption(
            f"Annotations at {circuit_snap.phase} (t = {circuit_snap.time_s * 1e3:.3f} ms) · "
            f"probed pixel ({used.probe_row}, {used.probe_col}) · code {circuit_snap.probe_code}"
        )

tab_array, tab_pixel, tab_afe = st.tabs(
    ["Array & Banks", "Pixel Cell", "Analog Front-End"]
)
with tab_array:
    st.markdown(render_array_svg(cfg, array_snap), unsafe_allow_html=True)
with tab_pixel:
    st.markdown(render_pixel_svg(cfg, circuit_snap), unsafe_allow_html=True)
with tab_afe:
    st.markdown(render_afe_svg(cfg, circuit_snap), unsafe_allow_html=True)

if "capture" in st.session_state:
    r = st.session_state.capture
    used = st.session_state.settings
    a, b = st.columns(2)
    a.write("ADC matrix")
    a.dataframe(r.codes)
    fig, ax = plt.subplots(figsize=(5, 2.6))
    ax.hist(r.codes.ravel(), bins=32, range=(0, 2**used.bits))
    ax.set(xlabel="ADC code", ylabel="Pixels")
    b.pyplot(fig)
    plt.close(fig)
    wave = st.multiselect(
        "Voltage probes",
        list(k for k in r.traces if k != "time"),
        default=[k for k in r.traces if k not in ("time", "br", "cds")],
    )
    scope = st.radio(
        "Time window", ["Frame", "Shutter closing", "Readout"], horizontal=True
    )
    t = r.traces["time"]
    close = START + used.exposure
    mask = (t >= 0) if scope == "Frame" else (t >= close - 10e-6)
    if scope == "Shutter closing":
        mask &= t <= close + 2e-6
    if wave:
        fig, ax = plt.subplots(figsize=(10, 3))
        for name in wave:
            ax.plot(t[mask] * 1e3, r.traces[name][mask], label=name)
        if "adc" in wave and scope != "Shutter closing":
            bank = next(
                columns(used, k)
                for k in range(used.channels)
                if used.probe_col in columns(used, k)
            )
            ax.scatter(
                r.samples.reshape(used.rows, used.cols)[:, bank].ravel() * 1e3,
                r.volts[:, bank].ravel(),
                s=6,
                label="Probed bank samples",
            )
        ax.set(xlabel="Time (ms)", ylabel="Voltage (V)")
        ax.legend(ncol=4)
        st.pyplot(fig)
        plt.close(fig)
