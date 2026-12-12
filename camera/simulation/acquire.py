from dataclasses import dataclass, field
from hashlib import sha256
import json
from math import ceil, pi
from pathlib import Path
from time import perf_counter

import numpy as np
from PySpice.Spice.Netlist import Circuit

from camera.adc.ideal import quantize
from camera.circuits import components
from camera.circuits.frontend import amplifier, amplifier_noise, frontend
from camera.circuits.pixel import MODELS, noise_source, pixel, pixel_noise
from camera.controller.timing import EDGE, START, Timing, gate
from camera.optics.scenes import current_source
from camera.sensor.config import Config
from camera.simulation.backend import (
    StatusCallback,
    _invoke_simulator,
    concurrency,
    run_all,
    simulate,
)

# Shared readout nodes saved by every reference deck.
CHAIN = ("br", "bs", "cds", "pga", "filtered", "adc")
# Amplifier gain-bandwidth product in the reference front end.
GBW = 4e6
# Forced breakpoints per pixel slot when the chain does not settle in a slot.
TICKS = 20


@dataclass
class Capture:
    traces: dict[str, np.ndarray]
    samples: np.ndarray
    volts: np.ndarray
    codes: np.ndarray
    seconds: float
    # How the frame was solved: solver, deck count and segment accuracy checks.
    diagnostics: dict = field(default_factory=dict)


def optical_arrays(cfg, frames):
    times = np.asarray([t for t, _ in frames])
    images = np.asarray([f for _, f in frames], dtype=float)
    if (
        not len(times)
        or times[0] != 0
        or not np.isfinite(times).all()
        or np.any(np.diff(times) <= EDGE)
        or images.shape != (len(times), cfg.rows, cfg.cols)
        or not np.isfinite(images).all()
        or images.min() < 0
        or images.max() > 1
    ):
        raise ValueError(
            "Expected increasing frame times from zero and linear images in [0,1]"
        )
    return times, images


def build(
    cfg: Config,
    frames: list[tuple[float, np.ndarray]],
    timing: Timing,
    pixels: range | None = None,
    stop: float | None = None,
) -> str:
    """Return the deck. For the reference circuit, ``pixels`` restricts the deck
    to a contiguous run of row-major pixel indices and ``stop`` ends the
    transient early. Omitted pixels are electrically absent: every signal they
    share with the rest of the array comes from an ideal source."""
    times, images = optical_arrays(cfg, frames)
    if cfg.model == "components":
        return components.deck(cfg, images, times, range(cfg.channels))
    n = cfg.rows * cfg.cols
    pixels = range(n) if pixels is None else pixels
    probe = cfg.cols * cfg.probe_row + cfg.probe_col
    c = Circuit("Global shutter discrete camera")
    c.subcircuit(pixel())
    c.subcircuit(amplifier())
    c.V("dd", "vdd", 0, cfg.supply)
    c.V("r", "vr", 0, cfg.reset + cfg.reset_offset)
    c.V("rst", "rst", 0, gate(0, START))
    c.V("rg", "rg", 0, gate(5e-6, START - 1e-6))
    c.V("sg", "sg", 0, gate(timing.close - 8e-6, timing.close))
    # Draw every pixel's tolerance so a subset deck keeps the same components.
    factors = 1 + np.random.default_rng(cfg.seed).uniform(
        -cfg.tolerance, cfg.tolerance, (n, 2)
    )
    light = images.reshape(len(times), -1)
    if cfg.noise:
        shot, kick = pixel_noise(cfg, times, light, cfg.cint * factors[:, 0], timing.close)
    for i in pixels:
        c.I(f"photo{i}", f"pd{i}", 0, current_source(times, light[:, i], cfg))
        t = timing.read + i * cfg.slot
        c.V(f"sel{i}", f"sel{i}", 0, gate(t, t + cfg.slot - 0.1e-6))
        ci, ch = factors[i]
        c.X(
            i,
            "pixel",
            f"pd{i}",
            "vr",
            "rst",
            "rg",
            "sg",
            f"sel{i}",
            "br",
            "bs",
            ci=cfg.cint * ci,
            ch=cfg.hold * ch,
            rl=cfg.leakage,
            dark=cfg.dark,
        )
        if cfg.noise:
            c.I(f"noise{i}", f"pd{i}", 0, noise_source(shot[i], kick[i], timing.close))
    saved = [f"pd{probe}", f"x{probe}.hr", f"x{probe}.hs"] if probe in pixels else []
    saved += CHAIN
    idle = ""
    if pixels.start > 0:
        # Stand-in for the omitted earlier pixels: hold both buses at the reset
        # level until the first included pixel is selected. Without a driver
        # the 1 TΩ buses float for the whole idle scan and the Newton solve
        # needs several times more iterations. Warm-up pixels flush this state.
        until = timing.read + pixels.start * cfg.slot - 0.1e-6
        idle = f"""Vidle idle 0 {cfg.reset}
Vidlegate idlegate 0 {gate(timing.read, until)}
Sidlebr idle br idlegate 0 gate
Sidlebs idle bs idlegate 0 gate
"""
    noise = None
    if cfg.noise:
        # Only over this deck's pixel slots: past them the probe-holding
        # segment runs on for the probe nodes, whose readout is unused.
        noise = amplifier_noise(
            cfg,
            timing.read,
            timing.end,
            timing.read + pixels.start * cfg.slot,
            timing.read + pixels.stop * cfg.slot,
        )
    ticks = ""
    if not settles(cfg):
        # The chain carries part of each pixel into the next slot. The adaptive
        # step then under-resolves the settling (1.2 mV at a 40 us slot and
        # 5 us filter, 3-4 mV at 4 us), so an unloaded clock places breakpoints
        # every slot/20 over this deck's own slots, on an absolute grid that
        # every segment deck shares.
        first = timing.read + pixels.start * cfg.slot
        last = timing.read + pixels.stop * cfg.slot
        step = cfg.slot / TICKS
        grid = first + step * np.arange(round((last - first) / step) + 1)
        points = ["0 0"] + [f"{t:.12g} {k % 2}" for k, t in enumerate(grid, 1)]
        lines = (" ".join(points[i : i + 8]) for i in range(0, len(points), 8))
        ticks = "Vtick tick 0 PWL(" + "\n+ ".join(lines) + ")\nRtick tick 0 1meg\n"
    raw = (
        MODELS
        + frontend(cfg, noise)
        + idle
        + ticks
        + f"""
Rbr br 0 1T
Rbs bs 0 1T
Cbr br 0 30p
Cbs bs 0 30p
.temp {cfg.temperature}
.options gmin=1e-15 reltol=2e-5 abstol=1e-14 vntol=1e-7 method=gear
.save {" ".join(f"v({node})" for node in saved)}
.tran {cfg.slot/10} {timing.end if stop is None else stop} 0 {max(cfg.exposure/30,cfg.slot/10)}
"""
    )
    return str(c) + raw + ".end\n"


def chain_tau(cfg: Config) -> float:
    """Slowest readout-chain time constant: the filter, or the PGA at high gain."""
    return max(cfg.filter_tau, cfg.gain / (2 * pi * GBW))


def settles(cfg: Config) -> bool:
    """True if a full-scale step decays below 20 uV within one pixel slot."""
    return cfg.slot >= 12 * chain_tau(cfg)


def warmup(cfg: Config) -> int:
    """Initial count of already-owned pixels replayed ahead of a segment.

    The readout chain remembers earlier pixels through its slowest pole. After
    twelve time constants a full-scale step has decayed below 20 uV.
    """
    tau = chain_tau(cfg)
    return ceil(12 * tau / cfg.slot) + 1


def segments(cfg: Config) -> list[tuple[int, int]]:
    n = cfg.rows * cfg.cols
    if cfg.solver == "monolithic" or cfg.model != "reference":
        return [(0, n)]
    # Each deck costs roughly (size + warm-up)^2, so short segments are cheaper
    # until fixed per-deck work (process start, exposure phase) dominates.
    size = cfg.segment or max(16, 2 * warmup(cfg))
    if cfg.solver == "auto" and n < 2 * size:
        return [(0, n)]
    return [(a, min(n, a + size)) for a in range(0, n, size)]


def _sample(data, t):
    return np.interp(t, data["time"], data["adc"])


def _segmented(
    cfg, frames, path, timing, plan, simulator, requested, on_status=None
):
    """Readout split into time windows, verified against each other.

    Pixels interact only through the shared buses and readout chain, and only
    while selected. Each segment deck therefore contains the chain, its own
    pixels and a warm-up run of the preceding pixels that reproduces the
    chain's memory. The last warm-up pixel is also owned by the previous
    segment; if the two solves disagree by more than 1/16 of a 12-bit LSB (or finer), the warm-up
    doubles and the segment is solved again, ultimately back to pixel zero.
    """
    n = cfg.rows * cfg.cols
    probe = cfg.cols * cfg.probe_row + cfg.probe_col
    holder = next(k for k, (a, b) in enumerate(plan) if a <= probe < b)
    folder = path.with_name(path.stem + ".segments")
    # A standalone netlist of the whole camera, as for monolithic captures.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build(cfg, frames, timing), encoding="utf-8")
    # 1/16 of the finer of the configured and a 12-bit LSB, so the voltage
    # guarantee for adc_volts.csv does not loosen at 8 or 10 bits.
    tolerance = cfg.adc_range / 2 ** max(cfg.bits, 12) / 16
    warm = [min(a, warmup(cfg)) for a, _ in plan]
    stops = [
        timing.end if k == holder else timing.read + b * cfg.slot
        for k, (_, b) in enumerate(plan)
    ]
    data = [None] * len(plan)
    owned = np.empty(n)
    mismatch = [0.0] * len(plan)
    pending = list(range(len(plan)))
    decks = 0
    if on_status is not None:
        on_status(f"Segmented readout: {len(plan)} segments planned")
    while pending:
        jobs = [
            (
                build(cfg, frames, timing, range(plan[k][0] - warm[k], plan[k][1]), stops[k]),
                folder / f"segment{k:04d}.cir",
            )
            for k in pending
        ]
        if on_status is not None:
            on_status(f"Simulating {len(jobs)} segment deck(s)...")
        for k, result, (_, deck) in zip(
            pending, run_all(jobs, simulator, requested, on_status=on_status), jobs
        ):
            check_time(result, stops[k], deck)
            data[k] = result
            a, b = plan[k]
            owned[a:b] = _sample(result, timing.samples[a:b])
        decks += len(jobs)
        pending = []
        for k, (a, _) in enumerate(plan):
            if warm[k] == a:  # Full history: identical to a monolithic solve.
                mismatch[k] = 0.0
                continue
            mismatch[k] = float(
                abs(_sample(data[k], timing.samples[a - 1]) - owned[a - 1])
            )
            if mismatch[k] > tolerance:
                warm[k] = min(a, 2 * warm[k])
                pending.append(k)
                if on_status is not None:
                    on_status(
                        f"Refining segment {k + 1}/{len(plan)} warm-up to {warm[k]} pixels"
                    )

    # One continuous record: each slot window comes from the deck that owns it.
    # Reset and exposure come from the probe's deck, so its pixel nodes are
    # native there; elsewhere they are interpolated (they only droop slowly).
    edges = [timing.read + a * cfg.slot for a, _ in plan[1:]]
    windows = [(-np.inf, timing.read, holder)]
    for k in range(len(plan)):
        lo = timing.read if k == 0 else edges[k - 1]
        hi = edges[k] if k < len(edges) else np.inf
        windows.append((lo, hi, k))
    parts = []
    for lo, hi, k in windows:
        t = data[k]["time"]
        parts.append((k, (t >= lo) & (t < hi)))
    time = np.concatenate([data[k]["time"][m] for k, m in parts])
    if np.any(np.diff(time) <= 0):
        raise RuntimeError(f"Segment records overlap in {folder}")
    traces = {"time": time}
    for node in CHAIN:
        traces[node] = np.concatenate([data[k][node][m] for k, m in parts])
    for node in (f"pd{probe}", f"x{probe}.hr", f"x{probe}.hs"):
        traces[node] = np.interp(time, data[holder]["time"], data[holder][node])

    manifest = [
        {
            "first": a,
            "last": b - 1,
            "warmup": warm[k],
            "overlap_error_uV": round(mismatch[k] * 1e6, 4),
            "deck": f"{folder.name}/segment{k:04d}.cir",
        }
        for k, (a, b) in enumerate(plan)
    ]
    path.with_suffix(".segments.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    diagnostics = {
        "solver": "segmented",
        "segments": len(plan),
        "decks_solved": decks,
        "max_overlap_error_V": max(mismatch),
        "tolerance_V": tolerance,
    }
    return traces, diagnostics


def acquire(
    cfg: Config,
    frames: list[tuple[float, np.ndarray]],
    path: Path,
    *,
    simulator=simulate,
    workers: int | None = None,
    on_status: StatusCallback = None,
) -> Capture:
    """Simulate one exposure and readout.

    ``workers`` caps concurrent ngspice processes (default: every CPU). A custom
    ``simulator`` is called sequentially, one deck at a time.
    """
    start = perf_counter()
    if on_status is not None:
        on_status(
            f"Preparing {cfg.rows}×{cfg.cols} {cfg.model} capture "
            f"({cfg.channels} bank(s){', partitioned' if cfg.partitioned else ''})"
        )
    if cfg.model == "components":
        timing = components.timing_for(cfg)
        times, images = optical_arrays(cfg, frames)
        groups = (
            [[k] for k in range(cfg.channels)]
            if cfg.partitioned
            else [range(cfg.channels)]
        )
        volts = np.empty((cfg.rows, cfg.cols))
        samples = np.empty_like(volts)
        slots = timing.samples.reshape(cfg.rows, -1)
        traces = {}
        manifest = []
        factors = 1 + np.random.default_rng(cfg.seed).uniform(
            -cfg.tolerance, cfg.tolerance, (cfg.rows, cfg.cols, 2)
        )
        # Identical bank decks (same light, widths and saves) are solved once.
        jobs, unique, assignment = [], {}, []
        for group in groups:
            local = cfg.partitioned
            dest = (
                path
                if len(groups) == 1
                else path.with_name(f"{path.stem}.bank{group[0]}{path.suffix}")
            )
            net = components.deck(
                cfg, images, times, group, local=local, factors=factors
            )
            digest = sha256(net.encode()).digest()
            if not (local and digest in unique):
                unique[digest] = len(jobs)
                jobs.append((net, dest))
            elif on_status is not None:
                prev_dest = jobs[unique[digest]][1]
                on_status(
                    f"Reusing cached solve for bank {group[0] + 1}/{cfg.channels} "
                    f"(matches {prev_dest.name})"
                )
            assignment.append((group, unique[digest]))
        if on_status is not None:
            on_status(
                f"Simulating {len(jobs)} component deck(s)..."
                if cfg.partitioned
                else f"Simulating monolithic component deck ({len(jobs[0][0]):,} bytes)..."
            )
        results = run_all(jobs, simulator, workers, on_status=on_status)
        for data, (_, dest) in zip(results, jobs):
            check_time(data, timing.end, dest)
        if on_status is not None:
            on_status("Sampling bank ADC apertures and quantizing...")
        for group, index in assignment:
            data, dest = results[index], jobs[index][1]
            local = cfg.partitioned
            for k in group:
                label = 0 if local else k
                cols = components.columns(cfg, k)
                apertures = slots[:, : len(cols)]
                samples[:, cols] = apertures
                volts[:, cols] = np.interp(apertures, data["time"], data[f"adc{label}"])
                if local:
                    manifest.append({"bank": k, "deck": dest.name})
                if cfg.probe_col in cols:
                    probe = cfg.probe_row * cfg.cols + cfg.probe_col
                    index = cfg.probe_row * len(cols) + cfg.probe_col - cols.start
                    traces = {"time": data["time"]}
                    for node in CHAIN:
                        traces[node] = data[f"{node}{label}"]
                    for target, source in [
                        (f"pd{probe}", f"pd{index}"),
                        (f"x{probe}.hr", f"x{index}.hr"),
                        (f"x{probe}.hs", f"x{index}.hs"),
                    ]:
                        traces[target] = data[f"xb{label}.{source}"]
        if cfg.partitioned:
            path.with_suffix(".banks.json").write_text(
                json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
            )
        samples = samples.ravel()
        diagnostics = {
            "solver": "banks" if cfg.partitioned else "monolithic",
            "decks_solved": len(jobs),
        }
    else:
        timing = Timing(cfg.exposure, cfg.slot, cfg.rows * cfg.cols)
        plan = segments(cfg)
        if len(plan) > 1:
            traces, diagnostics = _segmented(
                cfg, frames, path, timing, plan, simulator, workers, on_status=on_status
            )
        else:
            if on_status is not None:
                on_status("Building reference SPICE netlist...")
            net = build(cfg, frames, timing)
            if on_status is not None:
                on_status(
                    f"Reference netlist ready ({len(net):,} bytes, {cfg.rows * cfg.cols} pixels)"
                )
            traces = _invoke_simulator(simulator, net, path, on_status)
            check_time(traces, timing.end, path)
            diagnostics = {"solver": "monolithic", "decks_solved": 1}
        if on_status is not None:
            on_status("Sampling ADC apertures and quantizing...")
        samples = timing.samples
        volts = np.interp(samples, traces["time"], traces["adc"]).reshape(
            cfg.rows, cfg.cols
        )
    diagnostics["workers"] = concurrency(
        diagnostics["decks_solved"], simulator, workers
    )
    elapsed = perf_counter() - start
    if on_status is not None:
        on_status(f"Capture finished in {elapsed:.2f} s")
    return Capture(
        traces,
        samples,
        volts,
        quantize(volts, cfg.bits, cfg.adc_range),
        elapsed,
        diagnostics,
    )


def check_time(data, end, path):
    time = data["time"]
    if time[-1] < end * (1 - 1e-9) or np.any(np.diff(time) <= 0):
        raise RuntimeError(f"Incomplete transient in {path}")
