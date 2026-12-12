"""Generate a single-file runnable LTspice (.asc) schematic for the probed pixel + AFE."""

from dataclasses import dataclass, field
from math import isfinite

import numpy as np

from camera.circuits.models import library
from camera.controller.timing import EDGE, START, Timing
from camera.optics.scenes import current_source
from camera.sensor.config import Config
from camera.simulation.acquire import optical_arrays

# Pin offsets in LTspice symbol local coordinates (R0 orientation, y grows downward).
_PINS: dict[str, dict[str, tuple[int, int]]] = {
    "res": {"p1": (16, 16), "p2": (16, 96)},
    "cap": {"p1": (16, 0), "p2": (16, 64)},
    "diode": {"anode": (16, 0), "cathode": (16, 64)},
    "voltage": {"pos": (0, 16), "neg": (0, 96)},
    "bv": {"pos": (0, 16), "neg": (0, 96)},
    "current": {"in": (0, 0), "out": (0, 80)},
    "sw": {"a": (0, 0), "b": (0, 96), "cp": (-48, 32), "cm": (-48, 64)},
    "nmos4": {"d": (48, 0), "g": (0, 80), "s": (48, 96), "b": (48, 48)},
    "OpAmps\\opamp2": {
        "in+": (-32, 80),
        "in-": (-32, 48),
        "v+": (0, 32),
        "v-": (0, 96),
        "out": (32, 64),
    },
    "e": {"out+": (0, 16), "out-": (0, 96), "in+": (-48, 32), "in-": (-48, 80)},
}


def _rotate(dx: int, dy: int, rot: str) -> tuple[int, int]:
    if rot == "R0":
        return dx, dy
    if rot == "R90":
        return -dy, dx
    if rot == "R180":
        return -dx, -dy
    if rot == "R270":
        return dy, -dx
    if rot == "M0":
        return -dx, dy
    raise ValueError(f"Unsupported rotation: {rot}")


@dataclass
class AscBuilder:
    """Builds an LTspice Version 4 .asc schematic on a 16-unit grid."""

    width: int = 3200
    height: int = 1800
    lines: list[str] = field(default_factory=list)
    _counts: dict[str, int] = field(default_factory=dict)

    def _next_name(self, prefix: str) -> str:
        n = self._counts.get(prefix, 0) + 1
        self._counts[prefix] = n
        return f"{prefix}{n}"

    def wire(self, x1: int, y1: int, x2: int, y2: int) -> None:
        if (x1, y1) != (x2, y2):
            self.lines.append(f"WIRE {x1} {y1} {x2} {y2}")

    def wire_poly(self, *points: tuple[int, int]) -> None:
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            self.wire(x1, y1, x2, y2)

    def flag(self, x: int, y: int, net: str) -> None:
        self.lines.append(f"FLAG {x} {y} {net}")

    def symbol(
        self,
        sym: str,
        x: int,
        y: int,
        rot: str,
        *,
        prefix: str,
        value: str,
        inst_name: str | None = None,
        value2: str | None = None,
        nets: dict[str, str] | None = None,
    ) -> dict[str, tuple[int, int]]:
        inst = inst_name or self._next_name(prefix)
        self.lines.append(f"SYMBOL {sym} {x} {y} {rot}")
        self.lines.append(f"SYMATTR InstName {inst}")
        self.lines.append(f"SYMATTR Value {value}")
        if prefix in ("X", "D", "M", "S") and sym in ("diode",):
            self.lines.append(f"SYMATTR Prefix {prefix}")
        if value2:
            self.lines.append(f"SYMATTR Value2 {value2}")
        pin_coords = {}
        for pname, (dx, dy) in _PINS[sym].items():
            rx, ry = _rotate(dx, dy, rot)
            px, py = x + rx, y + ry
            pin_coords[pname] = (px, py)
            if nets and pname in nets:
                self.flag(px, py, nets[pname])
        return pin_coords

    def directive(self, x: int, y: int, text: str) -> None:
        cleaned = (
            text.replace("\r\n", "\n")
            .replace("\r", "\n")
            .replace("\x1a", "")
            .strip()
        )
        encoded = "\\n".join(line for line in cleaned.splitlines() if line.strip())
        if encoded:
            self.lines.append(f"TEXT {x} {y} Left 2 !{encoded}")

    def comment(self, x: int, y: int, text: str) -> None:
        cleaned = text.replace("\r", "").replace("\n", "\\n")
        self.lines.append(f"TEXT {x} {y} Left 2 ;{cleaned}")

    def build(self) -> str:
        header = [f"Version 4", f"SHEET 1 {self.width} {self.height}"]
        return "\n".join(header + self.lines) + "\n"


def _fmt_num(v: float) -> str:
    if not isfinite(v):
        raise ValueError("Nonfinite component value")
    return f"{v:.6g}"


def _pwl_gate(start: float, end: float, vhigh: float) -> str:
    pts = [(0.0, vhigh)] if start == 0 else [(0.0, 0.0), (start, 0.0), (start + EDGE, vhigh)]
    pts.extend([(end, vhigh), (end + EDGE, 0.0)])
    return "PWL(" + " ".join(f"{t:.13g} {v:.13g}" for t, v in pts) + ")"


def _place_switch(
    b: AscBuilder,
    x: int,
    y: int,
    *,
    real: bool,
    gate_net: str,
    left_net: str,
    right_net: str,
    inst_prefix: str = "S",
):
    if real:
        # nmos4 R270: d at (x, y-48), s at (x+96, y-48), g at (x+80, y), b at (x+48, y-48)
        b.symbol(
            "nmos4",
            x,
            y + 48,
            "R270",
            prefix="M",
            value="ald_n",
            value2="w=20u l=10u",
            nets={"d": left_net, "s": right_net, "g": gate_net, "b": "0"},
        )
    else:
        b.symbol(
            "sw",
            x,
            y,
            "R270",
            prefix="S",
            value="gate",
            inst_name=b._next_name(inst_prefix),
            nets={"a": left_net, "b": right_net, "cp": gate_net, "cm": "0"},
        )


def _place_unity_opamp(
    b: AscBuilder,
    x: int,
    y: int,
    *,
    in_net: str,
    out_net: str,
    vp_net: str,
    vn_net: str,
    model_name: str,
):
    pins = b.symbol(
        "OpAmps\\opamp2",
        x,
        y,
        "R0",
        prefix="X",
        value=model_name,
        nets={"in+": in_net, "v+": vp_net, "v-": vn_net, "out": out_net},
    )
    # Unity feedback from out to in-
    ix, iy = pins["in-"]
    ox, oy = pins["out"]
    b.wire_poly((ix, iy), (ix - 16, iy), (ix - 16, iy - 48), (ox + 16, iy - 48), (ox + 16, oy), (ox, oy))


def export_ltspice_asc(cfg: Config, frames: list[tuple[float, np.ndarray]]) -> str:
    """Generate a single-file runnable LTspice .asc for the probed pixel and active AFE."""
    times, images = optical_arrays(cfg, frames)
    real = cfg.model == "components"
    timing = Timing(cfg.exposure, cfg.slot, 1)

    b = AscBuilder()
    b.comment(
        32,
        16,
        f"Global shutter camera ({cfg.model}) - probed pixel ({cfg.probe_row}, {cfg.probe_col}) + active AFE",
    )

    # Supplies & References (top-left rail strip)
    vp_net, vn_net = ("vp", "vn") if real else ("vdd", "0")
    v_plus = 7.5 if real else cfg.supply
    b.symbol("voltage", 64, 96, "R0", prefix="V", value=f"{v_plus:g}", inst_name="Vplus", nets={"pos": vp_net, "neg": "0"})
    if real:
        b.symbol("voltage", 192, 96, "R0", prefix="V", value="-7.5", inst_name="Vminus", nets={"pos": vn_net, "neg": "0"})
    b.symbol("voltage", 320, 96, "R0", prefix="V", value=f"{cfg.reset + cfg.reset_offset:g}", inst_name="Vr", nets={"pos": "vr", "neg": "0"})
    b.symbol("voltage", 448, 96, "R0", prefix="V", value=f"{cfg.reset:g}", inst_name="Vnom", nets={"pos": "nominal", "neg": "0"})
    b.symbol("voltage", 576, 96, "R0", prefix="V", value=f"{cfg.black:g}", inst_name="Vblack", nets={"pos": "black", "neg": "0"})

    # Control Clocks
    vhi = 9.0 if real else 3.3
    rst_pwl = _pwl_gate(0.0, START - 5e-6 if real else START, vhi)
    rg_pwl = _pwl_gate(1e-6 if real else 5e-6, START if real else START - 1e-6, vhi)
    sg_pwl = _pwl_gate(timing.close - 8e-6, timing.close, vhi)
    sel_pwl = _pwl_gate(timing.read, timing.read + cfg.slot - 0.1e-6, vhi)
    b.symbol("voltage", 736, 96, "R0", prefix="V", value=rst_pwl, inst_name="Vrst", nets={"pos": "rst", "neg": "0"})
    b.symbol("voltage", 864, 96, "R0", prefix="V", value=rg_pwl, inst_name="Vrg", nets={"pos": "rg", "neg": "0"})
    b.symbol("voltage", 992, 96, "R0", prefix="V", value=sg_pwl, inst_name="Vsg", nets={"pos": "sg", "neg": "0"})
    b.symbol("voltage", 1120, 96, "R0", prefix="V", value=sel_pwl, inst_name="Vsel", nets={"pos": "sel", "neg": "0"})

    # ---- PIXEL CELL ----
    y_px = 384
    b.flag(64, y_px, "vr")
    _place_switch(b, 96, y_px, real=real, gate_net="rst", left_net="vr", right_net="pd")
    b.wire(64, y_px, 96, y_px)
    b.wire(192, y_px, 576, y_px)
    b.flag(224, y_px, "pd")

    # Photodiode (cathode up at pd, anode at 0)
    b.symbol(
        "diode",
        272,
        y_px + 128,
        "R180",
        prefix="D",
        value="s5971" if real else "silicon",
        inst_name="Dphoto",
        nets={"cathode": "pd", "anode": "0"},
    )
    b.wire(256, y_px, 256, y_px + 64)

    # Photocurrent & dark current sources
    pixel_levels = images[:, cfg.probe_row, cfg.probe_col]
    iphoto_val = current_source(times, pixel_levels, cfg)
    b.symbol("current", 352, y_px + 32, "R0", prefix="I", value=str(iphoto_val), inst_name="Iphoto", nets={"in": "pd", "out": "0"})
    b.wire(352, y_px, 352, y_px + 32)
    b.symbol("current", 432, y_px + 32, "R0", prefix="I", value=_fmt_num(cfg.dark), inst_name="Idark", nets={"in": "pd", "out": "0"})
    b.wire(432, y_px, 432, y_px + 32)

    # Integration capacitor & leakage
    cint_val = cfg.cint if real else cfg.cint + 4e-12
    b.symbol("cap", 496, y_px + 32, "R0", prefix="C", value=_fmt_num(cint_val), inst_name="Cint", nets={"p1": "pd", "p2": "0"})
    b.wire(512, y_px, 512, y_px + 32)
    b.symbol("res", 560, y_px + 16, "R0", prefix="R", value="10T", inst_name="Rint", nets={"p1": "pd", "p2": "0"})
    b.wire(576, y_px, 576, y_px + 32)

    # Pixel Follower Buffer
    if real:
        _place_unity_opamp(b, 704, y_px - 80, in_net="pd", out_net="pixbuf", vp_net=vp_net, vn_net=vn_net, model_name="TL081")
        b.wire(576, y_px, 672, y_px)
    else:
        b.symbol(
            "bv",
            672,
            y_px,
            "R0",
            prefix="B",
            value=f"V=max(0.02,min({cfg.supply:g}-0.02,v(pd)+100u))",
            inst_name="Bfollower",
            nets={"pos": "pixbuf", "neg": "0"},
        )
    b.symbol(
        "res",
        752,
        y_px + 16,
        "R270",
        prefix="R",
        value="100" if real else "50",
        inst_name="Riso_px",
        nets={"p1": "pixbuf", "p2": "drive"},
    )
    b.flag(864, y_px, "drive")
    b.wire(848, y_px, 864, y_px)

    # Track & Hold Memories (hr -> br, hs -> bs)
    for branch_idx, (y_b, gate_n, hold_n, bus_n) in enumerate(
        [(y_px - 112, "rg", "hr", "br"), (y_px + 112, "sg", "hs", "bs")]
    ):
        b.wire(864, y_px, 864, y_b)
        b.wire(864, y_b, 896, y_b)
        _place_switch(b, 896, y_b, real=real, gate_net=gate_n, left_net="drive", right_net=hold_n)
        b.wire(992, y_b, 1152, y_b)
        b.flag(1024, y_b, hold_n)
        b.symbol("cap", 1040, y_b + 32, "R0", prefix="C", value=_fmt_num(cfg.hold), inst_name=f"C{hold_n}", nets={"p1": hold_n, "p2": "0"})
        b.wire(1056, y_b, 1056, y_b + 32)
        b.symbol("res", 1104, y_b + 16, "R0", prefix="R", value=_fmt_num(cfg.leakage), inst_name=f"R{hold_n}", nets={"p1": hold_n, "p2": "0"})
        b.wire(1120, y_b, 1120, y_b + 32)

        if real:
            _place_switch(b, 1152, y_b, real=True, gate_net="sel", left_net=hold_n, right_net=bus_n)
            b.wire(1248, y_b, 1280, y_b)
        else:
            b.symbol("e", 1200, y_b - 32, "R0", prefix="E", value="1", inst_name=f"E{hold_n}", nets={"in+": hold_n, "in-": "0", "out+": f"src{hold_n}", "out-": "0"})
            b.symbol("res", 1216, y_b, "R270", prefix="R", value="50", inst_name=f"Rout{hold_n}", nets={"p1": f"src{hold_n}", "p2": f"pin{hold_n}"})
            _place_switch(b, 1328, y_b - 16, real=False, gate_net="sel", left_net=f"pin{hold_n}", right_net=bus_n)
        b.flag(1456, y_b - (16 if not real else 0), bus_n)

    # Bus leakage & capacitance
    bus_r = "1G" if real else "1T"
    bus_c = f"{(6e-12 if real else 30e-12):g}"
    for idx_b, (bus_n, bx) in enumerate([("br", 1488), ("bs", 1584)]):
        b.symbol("cap", bx, y_px - 32, "R0", prefix="C", value=bus_c, inst_name=f"C{bus_n}", nets={"p1": bus_n, "p2": "0"})
        b.symbol("res", bx + 48, y_px - 32, "R0", prefix="R", value=bus_r, inst_name=f"R{bus_n}", nets={"p1": bus_n, "p2": "vr" if real else "0"})

    # ---- ANALOG FRONT-END (ACTIVE CONFIGURATION) ----
    y_afe = 768
    amp_model = "TL081" if real else "amp5"
    arm_val = "100k" if real else "10k"

    # Reference selection (CDS vs Bypass) + Unity input buffers
    ref_src = "br" if cfg.cds else "nominal"
    _place_unity_opamp(b, 160, y_afe - 144, in_net=ref_src, out_net="rb", vp_net=vp_net, vn_net=vn_net, model_name=amp_model)
    _place_unity_opamp(b, 160, y_afe + 32, in_net="bs", out_net="sb", vp_net=vp_net, vn_net=vn_net, model_name=amp_model)

    # Subtractor arms & Diff Op-Amp
    b.symbol("res", 272, y_afe - 64, "R270", prefix="R", value=arm_val, inst_name="Rp", nets={"p1": "rb", "p2": "plus"})
    b.symbol("res", 368, y_afe - 64, "R0", prefix="R", value=arm_val, inst_name="Rb", nets={"p1": "plus", "p2": "black"})
    b.symbol("res", 272, y_afe + 112, "R270", prefix="R", value=arm_val, inst_name="Rm", nets={"p1": "sb", "p2": "minus"})
    b.symbol("res", 432, y_afe + 112, "R270", prefix="R", value=arm_val, inst_name="Rdiff", nets={"p1": "minus", "p2": "cds"})
    b.symbol(
        "OpAmps\\opamp2",
        480,
        y_afe - 160,
        "R0",
        prefix="X",
        value=amp_model,
        inst_name="Xdiff",
        nets={"in+": "plus", "in-": "minus", "v+": vp_net, "v-": vn_net, "out": "cds"},
    )

    # PGA stage (active gain tap)
    rf_val = (cfg.gain - 1) * 100000 if real else max(0.01, (cfg.gain - 1) * 10000 - 50)
    rg_val = 100000 if real else 9950
    b.symbol(
        "OpAmps\\opamp2",
        704,
        y_afe - 160,
        "R0",
        prefix="X",
        value=amp_model,
        inst_name="Xgain",
        nets={"in+": "cds", "in-": "fb", "v+": vp_net, "v-": vn_net, "out": "pga"},
    )
    if cfg.gain == 1:
        b.wire(672, y_afe - 112, 672, y_afe - 16)
        b.wire(672, y_afe - 16, 736, y_afe - 16)
        b.wire(736, y_afe - 16, 736, y_afe - 96)
        b.flag(736, y_afe - 96, "pga")
        b.flag(672, y_afe - 112, "fb")
    else:
        b.symbol("res", 688, y_afe + 16, "R270", prefix="R", value=_fmt_num(rf_val), inst_name=f"Rf_{cfg.gain}x", nets={"p1": "fb", "p2": "pga"})
        b.symbol("res", 592, y_afe + 16, "R270", prefix="R", value=_fmt_num(rg_val), inst_name="Rg", nets={"p1": "black", "p2": "fb"})

    # Compressor stage (Linear bypass or Diode compression)
    if cfg.compressed:
        b.symbol("res", 848, y_afe - 80, "R270", prefix="R", value="10k", inst_name="Rcomp", nets={"p1": "pga", "p2": "knee"})
        b.symbol(
            "diode",
            944,
            y_afe - 64,
            "R0",
            prefix="X" if real else "D",
            value="1N4148" if real else "comp",
            inst_name="Dcomp",
            nets={"anode": "knee", "cathode": "black"},
        )
        _place_unity_opamp(b, 1056, y_afe - 160, in_net="knee", out_net="mode", vp_net=vp_net, vn_net=vn_net, model_name=amp_model)
    else:
        b.symbol("res", 848, y_afe - 80, "R270", prefix="R", value="0.01", inst_name="Rlin", nets={"p1": "pga", "p2": "mode"})

    # Active RC filter + ADC Driver + ADC load
    rfilt_val = 10000 if real else 9950
    cfilt_val = cfg.filter_tau / 10000.0
    b.symbol("res", 1152, y_afe - 80, "R270", prefix="R", value=_fmt_num(rfilt_val), inst_name="Rfilter", nets={"p1": "mode", "p2": "filt"})
    b.symbol("cap", 1248, y_afe - 64, "R0", prefix="C", value=_fmt_num(cfilt_val), inst_name="Cfilter", nets={"p1": "filt", "p2": "0"})
    _place_unity_opamp(b, 1344, y_afe - 160, in_net="filt", out_net="filtered", vp_net=vp_net, vn_net=vn_net, model_name=amp_model)
    _place_unity_opamp(b, 1488, y_afe - 160, in_net="filtered", out_net="driven", vp_net=vp_net, vn_net=vn_net, model_name=amp_model)
    b.symbol("res", 1568, y_afe - 80, "R270", prefix="R", value="47", inst_name="Riso_adc", nets={"p1": "driven", "p2": "adc"})
    b.symbol("cap", 1664, y_afe - 64, "R0", prefix="C", value="20p", inst_name="Cadc", nets={"p1": "adc", "p2": "0"})
    b.symbol("res", 1728, y_afe - 64, "R0", prefix="R", value="10meg", inst_name="Radc", nets={"p1": "adc", "p2": "0"})
    b.wire_poly((1664, y_afe - 96), (1744, y_afe - 96), (1744, y_afe - 48))
    b.wire(1680, y_afe - 96, 1680, y_afe - 64)
    b.flag(1680, y_afe - 96, "adc")

    # ---- EMBEDDED SPICE DIRECTIVES ----
    b.directive(
        32,
        992,
        f".tran {cfg.slot/10:g} {timing.end:g} 0 {max(cfg.exposure/30, cfg.slot/10):g}\n"
        f".temp {cfg.temperature:g}\n"
        ".options gmin=1e-15 reltol=2e-5 abstol=1e-14 vntol=1e-7 method=gear",
    )
    if real:
        is_s5971 = cfg.dark + 1e-18
        b.directive(
            32,
            1088,
            f".model s5971 D(Is={is_s5971:.6g} N=1.2 Cjo=11.73p Vj=0.7 M=0.5 Rs=5 Tnom=25)",
        )
        # Embed TL081, ALD1106 (devices.lib), and 1N4148 subcircuits cleanly
        b.directive(32, 1152, library())
    else:
        b.directive(
            32,
            1088,
            ".model gate SW(Ron=50 Roff=1e14 Vt=1.65 Vh=0.05)\n"
            ".model silicon D(Is=1e-14 N=1.2)\n"
            ".model comp D(Is=1n N=1.5)\n"
            ".subckt amp5 in+ in- vp vn out\n"
            "Bgm 0 pole I=max(-400u,min(400u,2.513m*(v(in+,in-)+20u)))\n"
            "Rp pole 0 39.79meg\n"
            "Cp pole 0 100p\n"
            "Brails pole 0 I=(min(0,v(pole)-0.02)+max(0,v(pole)-v(vp)+0.02))/2\n"
            "Ebuf drive 0 pole 0 1\n"
            "Rout drive out 10\n"
            ".ends amp5",
        )

    return b.build()
