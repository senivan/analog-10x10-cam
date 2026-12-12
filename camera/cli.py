"""Run with python -m camera.cli."""

import argparse
from dataclasses import asdict, fields
import json
from pathlib import Path

import numpy as np
from PIL import Image

from camera.optics.scenes import frames
from camera.sensor.config import Config
from camera.simulation.acquire import Capture, acquire


def save_capture(out: Path, cfg: Config, capture: Capture) -> None:
    (out / "settings.json").write_text(
        json.dumps(asdict(cfg), indent=2) + "\n", encoding="utf-8"
    )
    (out / "solve.json").write_text(
        json.dumps({"seconds": capture.seconds, **capture.diagnostics}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    np.savetxt(out / "codes.csv", capture.codes, fmt="%d", delimiter=",")
    np.savetxt(out / "adc_volts.csv", capture.volts, delimiter=",")
    np.savez_compressed(
        out / "waveforms.npz", samples=capture.samples, **capture.traces
    )
    display = np.rint(capture.codes * (255.0 / (2**cfg.bits - 1))).astype("uint8")
    Image.fromarray(display).save(out / "image.png")


def main():
    p = argparse.ArgumentParser(
        description="Simulate a monochrome global shutter camera"
    )
    p.add_argument(
        "scene", nargs="?", default="horizontal", help="pattern name or sRGB image path"
    )
    p.add_argument("--out", type=Path, default=Path("results/capture"))
    p.add_argument(
        "--workers",
        type=int,
        default=0,
        help="concurrent ngspice processes (default: every CPU)",
    )
    for field in fields(Config):
        name = field.name
        default = field.default
        flag = "--" + name.replace("_", "-")
        if isinstance(default, bool):
            p.add_argument(flag, action=argparse.BooleanOptionalAction, default=default)
        else:
            aliases = {"rows": ["--height"], "cols": ["--width"]}.get(name, [])
            choices = {"solver": ("auto", "segmented", "monolithic")}.get(name)
            p.add_argument(
                flag,
                *aliases,
                type=float if default is None else type(default),
                default=default,
                choices=choices,
            )
    args = vars(p.parse_args())
    name, out, workers = args.pop("scene"), args.pop("out"), args.pop("workers")
    cfg = Config(**args)
    capture = acquire(cfg, frames(name, cfg), out / "camera.cir", workers=workers)
    save_capture(out, cfg, capture)
    solve = capture.diagnostics
    print(
        f"{cfg.rows} x {cfg.cols} in {capture.seconds:.2f} s "
        f"({solve['solver']}, {solve['decks_solved']} decks on {solve['workers']} "
        f"workers), codes {capture.codes.min()} to {capture.codes.max()}, "
        f"files in {out}"
    )


if __name__ == "__main__":
    main()
