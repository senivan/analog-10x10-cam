"""Node voltage snapshot extraction for post-acquisition schematic annotations."""

from dataclasses import dataclass

import numpy as np

from camera.controller.timing import START
from camera.sensor.config import Config
from camera.simulation.acquire import Capture

PHASES = ("Reset", "Shutter Close", "Probed Readout")


@dataclass(frozen=True)
class NodeSnapshot:
    phase: str
    time_s: float
    voltages: dict[str, float]
    flags: dict[str, bool]
    probe_code: int
    stale: bool = False


def extract_snapshot(
    cfg: Config,
    capture: Capture,
    phase: str = "Probed Readout",
    *,
    stale: bool = False,
) -> NodeSnapshot:
    """Interpolate probed pixel and front-end node voltages at a frame phase."""
    if phase not in PHASES:
        raise ValueError(f"phase must be one of {PHASES}")
    t = np.asarray(capture.traces["time"], dtype=float)
    if phase == "Reset":
        target = START - (1e-6 if cfg.model == "components" else 2e-6)
    elif phase == "Shutter Close":
        target = START + cfg.exposure
    else:
        target = float(
            capture.samples.reshape(cfg.rows, cfg.cols)[cfg.probe_row, cfg.probe_col]
        )
    time_s = float(np.clip(target, t[0], t[-1]))
    probe = cfg.probe_row * cfg.cols + cfg.probe_col
    node_map = {
        "pd": f"pd{probe}",
        "hr": f"x{probe}.hr",
        "hs": f"x{probe}.hs",
        "br": "br",
        "bs": "bs",
        "cds": "cds",
        "pga": "pga",
        "filtered": "filtered",
        "adc": "adc",
    }
    voltages: dict[str, float] = {}
    for key, trace_name in node_map.items():
        if trace_name in capture.traces:
            voltages[key] = float(np.interp(time_s, t, capture.traces[trace_name]))

    pd_v = voltages.get("pd")
    pga_v = voltages.get("pga")
    adc_v = voltages.get("adc")
    if cfg.model == "reference":
        pga_clipped = pga_v is not None and (
            pga_v >= cfg.supply - 0.05 or pga_v <= 0.05
        )
    else:
        pga_clipped = pga_v is not None and abs(pga_v) >= 6.0
    flags = {
        "pd_saturated": pd_v is not None and pd_v <= 0.05,
        "pga_clipped": pga_clipped,
        "adc_clipped": adc_v is not None and (adc_v < 0.0 or adc_v >= cfg.adc_range),
    }
    probe_code = int(capture.codes[cfg.probe_row, cfg.probe_col])
    return NodeSnapshot(
        phase=phase,
        time_s=time_s,
        voltages=voltages,
        flags=flags,
        probe_code=probe_code,
        stale=stale,
    )
