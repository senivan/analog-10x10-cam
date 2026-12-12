"""Schemdraw SVG schematics for the single pixel cell and analog front-end."""

from html import escape
from math import pi
import re

import schemdraw
import schemdraw.elements as elm

from camera.schematic.nodes import NodeSnapshot
from camera.sensor.config import Config

_ACTIVE = "#0f172a"
_ACCENT = "#1d4ed8"
_INACTIVE = "#94a3b8"
_CLIP = "#dc2626"
_VOLT = "#0369a1"


def _fmt_eng(value: float, unit: str) -> str:
    if value == 0:
        return f"0 {unit}"
    prefixes = [
        (1e12, "T"),
        (1e9, "G"),
        (1e6, "M"),
        (1e3, "k"),
        (1.0, ""),
        (1e-3, "m"),
        (1e-6, "µ"),
        (1e-9, "n"),
        (1e-12, "p"),
        (1e-15, "f"),
    ]
    abs_v = abs(value)
    for scale, prefix in prefixes:
        if abs_v >= scale * 0.999:
            scaled = value / scale
            return f"{scaled:.3g} {prefix}{unit}"
    return f"{value:.2e} {unit}"


def _svg_card(svg_bytes: bytes, title: str, subtitle: str) -> str:
    text = svg_bytes.decode("utf-8")
    match = re.search(r"<svg\b[^>]*>.*</svg>", text, re.DOTALL)
    svg = match.group(0) if match else text
    svg = re.sub(
        r"<svg\b",
        '<svg style="width:100%;max-width:960px;height:auto;display:block;" ',
        svg,
        count=1,
    )
    return (
        '<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;'
        'padding:12px 14px;overflow-x:auto;">'
        f'<div style="font:700 14px system-ui,-apple-system,sans-serif;color:#0f172a;">{escape(title)}</div>'
        f'<div style="font:400 12px system-ui,-apple-system,sans-serif;color:#475569;margin:2px 0 8px 0;">{escape(subtitle)}</div>'
        f"{svg}</div>"
    )


def _annotate_node(
    d: schemdraw.Drawing,
    pos,
    name: str,
    snapshot: NodeSnapshot | None,
    *,
    key: str | None = None,
    clipped: bool = False,
    dx: float = 0.0,
    dy: float = 0.35,
    halign: str = "center",
) -> None:
    node_key = key or name
    voltage = snapshot.voltages.get(node_key) if snapshot is not None else None
    color = _CLIP if clipped else (_VOLT if voltage is not None else _ACCENT)
    d.add(elm.Dot(radius=0.08).at(pos).color(color))
    if voltage is not None:
        tag = f"{name}\n{voltage:.3f} V"
        if clipped:
            tag += "\nCLIP/SAT"
    else:
        tag = name
    d.add(
        elm.Label()
        .at((pos[0] + dx, pos[1] + dy))
        .label(tag, halign=halign, valign="center")
        .color(color)
    )


def _draw_switch(d: schemdraw.Drawing, label: str, *, active: bool = True, loc: str = "top"):
    color = _ACCENT if active else _INACTIVE
    ls = "-" if active else "--"
    sw = elm.Switch(action="close" if active else None).color(color).linestyle(ls)
    sw = sw.label(label, loc=loc, color=color, fontsize=9)
    return d.add(sw)


def render_pixel_svg(cfg: Config, snapshot: NodeSnapshot | None = None) -> str:
    """Render the active pixel schematic (reference or discrete component)."""
    real = cfg.model == "components"
    d = schemdraw.Drawing(show=False, unit=2.6, fontsize=10)
    d.config(color=_ACTIVE, lw=1.4)

    # Reset switch -> pd node
    d.add(elm.Label().at((0, 0)).label(f"Vr\n{cfg.reset + cfg.reset_offset:g} V", halign="right").color(_ACCENT))
    d.add(elm.Line().right().length(0.5))
    sw_label = "ALD1106\n(rst)" if real else "Sreset\n(rst)"
    _draw_switch(d, sw_label, active=True)
    d.add(elm.Line().right().length(1.2))
    pd = d.here

    # Shunt branches from pd to ground: Photodiode, Iphoto/Idark, Cint, Rint
    for idx, (kind, lbl) in enumerate(
        [
            ("pd", "S5971" if real else "Dphoto"),
            ("src", f"Iphoto + Idark\n({_fmt_eng(cfg.dark, 'A')})"),
            ("cap", f"Cint\n{_fmt_eng(cfg.cint, 'F')}"),
            ("res", "Rint\n10 TΩ"),
        ]
    ):
        bx = pd[0] + idx * 1.5
        if idx > 0:
            d.add(elm.Line().at((pd[0] + (idx - 1) * 1.5, pd[1])).to((bx, pd[1])))
        d.push()
        if kind == "pd":
            # Anode at ground, cathode at pd
            d.add(
                elm.Photodiode()
                .at((bx, pd[1] - 2.6))
                .up()
                .length(2.6)
                .label(lbl, loc="bottom", fontsize=9)
            )
            d.add(elm.Ground().at((bx, pd[1] - 2.6)))
        elif kind == "src":
            d.add(elm.SourceI().at((bx, pd[1])).down().length(2.6).label(lbl, loc="bottom", fontsize=9))
            d.add(elm.Ground())
        elif kind == "cap":
            d.add(elm.Capacitor().at((bx, pd[1])).down().length(2.6).label(lbl, loc="bottom", fontsize=9))
            d.add(elm.Ground())
        else:
            d.add(elm.Resistor().at((bx, pd[1])).down().length(2.6).label(lbl, loc="bottom", fontsize=9))
            d.add(elm.Ground())
        d.pop()

    # Wait: fix photodiode connection cleanly (cathode up at pd, anode down at ground)
    # Cleanly replace branch 0 with simple vertical photodiode from GND up to pd
    last_pd_x = pd[0] + 4.5
    d.add(elm.Line().at((last_pd_x, pd[1])).right().length(0.9))

    # Pixel follower buffer -> isolation resistor -> drive
    buf = d.add(elm.Opamp(leads=True).flip().anchor("in1").at(d.here))
    # With .flip(), in1 is top (+), in2 is bottom (-)
    d.add(elm.Label().at(buf.center).label("TL081" if real else "Follower", fontsize=9, halign="center"))
    # Unity feedback from out back to in2 (-)
    d.add(elm.Line().at(buf.out).down().length(1.1))
    d.add(elm.Line().left().to((buf.in2[0], buf.out[1] - 1.1)))
    d.add(elm.Line().up().to(buf.in2))

    d.add(elm.Resistor().at(buf.out).right().length(2.2).label("100 Ω" if real else "50 Ω", fontsize=9))
    drive = d.here
    d.add(elm.Dot(radius=0.07).at(drive))
    d.add(elm.Label().at((drive[0], drive[1] + 0.3)).label("drive", fontsize=9).color(_ACCENT))

    # Split into upper (Reset hr -> br) and lower (Signal hs -> bs) hold branches
    read_lbl = "ALD1106\n(row + col)" if real else "Buf + 50 Ω\n+ Sread(sel)"
    for branch_dy, gate_lbl, node_name, bus_name in [
        (1.6, "ALD1106 (rg)" if real else "Sref (rg)", "hr", "br"),
        (-1.6, "ALD1106 (sg)" if real else "Ssig (sg)", "hs", "bs"),
    ]:
        d.add(elm.Line().at(drive).to((drive[0], drive[1] + branch_dy)))
        _draw_switch(d, gate_lbl, active=True)
        d.add(elm.Line().right().length(1.0))
        hold_pt = d.here

        # Storage capacitor and leakage resistor to ground
        d.push()
        d.add(
            elm.Capacitor()
            .at(hold_pt)
            .down()
            .length(1.3)
            .label(f"Ch {_fmt_eng(cfg.hold, 'F')}", loc="bottom", fontsize=8.5)
        )
        d.add(elm.Ground())
        d.pop()

        d.push()
        d.add(elm.Line().at(hold_pt).right().length(1.2))
        d.add(
            elm.Resistor()
            .down()
            .length(1.3)
            .label(f"Rl {_fmt_eng(cfg.leakage, 'Ω')}", loc="bottom", fontsize=8.5)
        )
        d.add(elm.Ground())
        d.pop()

        d.add(elm.Line().at((hold_pt[0] + 1.2, hold_pt[1])).right().length(0.6))
        _draw_switch(d, read_lbl, active=True)
        d.add(elm.Line().right().length(0.8))
        bus_pt = d.here
        d.add(elm.Label().at((bus_pt[0] + 0.15, bus_pt[1])).label(bus_name, halign="left").color(_ACCENT))
        _annotate_node(d, hold_pt, node_name, snapshot, dy=0.38)

    _annotate_node(
        d,
        pd,
        "pd",
        snapshot,
        clipped=bool(snapshot and snapshot.flags.get("pd_saturated")),
        dy=0.45,
    )

    subtitle = (
        f"Probed pixel ({cfg.probe_row}, {cfg.probe_col}) · "
        f"Cint={_fmt_eng(cfg.cint, 'F')}, Ch={_fmt_eng(cfg.hold, 'F')}, "
        f"Rl={_fmt_eng(cfg.leakage, 'Ω')}, Idark={_fmt_eng(cfg.dark, 'A')}"
    )
    return _svg_card(
        d.get_imagedata("svg"),
        f"Single Pixel Cell ({cfg.model.title()} Circuit)",
        subtitle,
    )


def render_afe_svg(cfg: Config, snapshot: NodeSnapshot | None = None) -> str:
    """Render the active Analog Front-End with highlighted active/bypassed paths."""
    real = cfg.model == "components"
    arm_label = "100 kΩ" if real else "10 kΩ"
    rg_label = "100 kΩ" if real else "9.95 kΩ"
    rf_ohms = (cfg.gain - 1) * 100000 if real else max(0.01, (cfg.gain - 1) * 10000 - 50)
    rf_label = "0 Ω (unity)" if cfg.gain == 1 else _fmt_eng(rf_ohms, "Ω")
    rfilt_ohms = 10000 if real else 9950
    cfilt_f = cfg.filter_tau / 10000.0
    fc_khz = 1.0 / (2.0 * pi * cfg.filter_tau) / 1e3
    amp_name = "TL081" if real else "amp"

    d = schemdraw.Drawing(show=False, unit=2.4, fontsize=9.5)
    d.config(color=_ACTIVE, lw=1.35)

    # ---- ROW 1: Buses -> CDS/Bypass -> Subtractor -> PGA ----
    y_br, y_nom, y_bs = 3.2, 1.4, -0.4
    br_pt = (0.0, y_br)
    bs_pt = (0.0, y_bs)

    # CDS path (br)
    _annotate_node(d, br_pt, "br", snapshot, dy=0.35, halign="left")
    d.add(elm.Line().at(br_pt).right().length(1.2).color(_ACCENT if cfg.cds else _INACTIVE))
    _draw_switch(d, "CDS sw", active=cfg.cds)
    d.add(elm.Line().right().length(0.8).color(_ACCENT if cfg.cds else _INACTIVE))
    ref_pt = d.here

    # Bypass path (Vnom)
    d.add(
        elm.Label()
        .at((0.0, y_nom))
        .label(f"Vnom ({cfg.reset:g} V)", halign="left")
        .color(_ACCENT if not cfg.cds else _INACTIVE)
    )
    d.add(elm.Line().at((0.9, y_nom)).right().length(0.3).color(_ACCENT if not cfg.cds else _INACTIVE))
    _draw_switch(d, "Bypass sw", active=not cfg.cds)
    d.add(elm.Line().to(ref_pt).color(_ACCENT if not cfg.cds else _INACTIVE))

    # Difference amplifier + arms
    d.add(elm.Resistor().at(ref_pt).right().length(2.2).label(f"Rp {arm_label}", fontsize=8.5))
    plus_pt = d.here
    d.push()
    d.add(elm.Resistor().at(plus_pt).down().length(1.5).label(f"Rb {arm_label}", loc="bottom", fontsize=8.5))
    d.add(elm.Label().at(d.here).label(f"Vblack ({cfg.black:g} V)", valign="top", fontsize=8.5).color(_VOLT))
    d.pop()

    # Signal bus arm
    _annotate_node(d, bs_pt, "bs", snapshot, dy=-0.42, halign="left")
    d.add(elm.Line().at(bs_pt).right().length(3.8))
    d.add(elm.Resistor().right().length(2.2).label(f"Rm {arm_label}", fontsize=8.5))
    minus_pt = d.here

    # Diff op-amp
    diff_x = max(plus_pt[0], minus_pt[0]) + 1.0
    d.add(elm.Line().at(plus_pt).to((diff_x, plus_pt[1])))
    diff_op = d.add(elm.Opamp(leads=True).flip().anchor("in1").at((diff_x, plus_pt[1])))
    d.add(elm.Label().at(diff_op.center).label(amp_name, fontsize=8.5))
    d.add(elm.Line().at(minus_pt).to((diff_x, diff_op.in2[1])))
    d.add(elm.Line().to(diff_op.in2))

    # Feedback resistor Rdiff from cds back to minus_pt
    cds_pt = diff_op.out
    d.push()
    d.add(elm.Line().at(cds_pt).down().length(2.6))
    d.add(elm.Resistor().left().to((minus_pt[0], cds_pt[1] - 2.6)).label(f"Rf {arm_label}", loc="bottom", fontsize=8.5))
    d.add(elm.Line().up().to(minus_pt))
    d.pop()
    _annotate_node(d, cds_pt, "cds", snapshot, dy=0.38)

    # PGA op-amp (non-inverting input = cds)
    d.add(elm.Line().at(cds_pt).right().length(1.3))
    pga_op = d.add(elm.Opamp(leads=True).flip().anchor("in1").at(d.here))
    d.add(elm.Label().at(pga_op.center).label(f"PGA {cfg.gain}×\n({amp_name})", fontsize=8.5))
    pga_pt = pga_op.out
    _annotate_node(
        d,
        pga_pt,
        "pga",
        snapshot,
        clipped=bool(snapshot and snapshot.flags.get("pga_clipped")),
        dy=0.4,
    )

    # PGA feedback network below pga_op
    fb_y = pga_op.in2[1] - 1.5
    d.add(elm.Line().at(pga_op.in2).down().to((pga_op.in2[0], fb_y)))
    fb_pt = d.here
    d.add(elm.Line().at(pga_pt).down().to((pga_pt[0], fb_y)))
    tap_pt = d.here
    d.add(elm.Resistor().at(tap_pt).left().to(fb_pt).label(f"Rf ({cfg.gain}×): {rf_label}", loc="bottom", fontsize=8.5).color(_ACCENT))

    # Inactive gain taps summary (dimmed)
    other_gains = ",".join(f"{g}×" for g in (1, 2, 4, 8, 16) if g != cfg.gain)
    d.add(
        elm.Label()
        .at(((fb_pt[0] + tap_pt[0]) / 2, fb_y - 0.85))
        .label(f"open taps: {other_gains}", fontsize=8)
        .color(_INACTIVE)
    )

    # Bottom gain resistor Rg -> Vblack
    d.add(
        elm.Resistor()
        .at(fb_pt)
        .left()
        .length(1.8)
        .label(f"Rg {rg_label}", loc="bottom", fontsize=8.5)
        .color(_ACCENT if cfg.gain > 1 else _INACTIVE)
        .linestyle("-" if cfg.gain > 1 else "--")
    )
    d.add(
        elm.Label()
        .at(d.here)
        .label(f"Vblack\n({'closed' if cfg.gain > 1 else 'open'})", halign="right", fontsize=8)
        .color(_VOLT if cfg.gain > 1 else _INACTIVE)
    )

    # ---- ROW 2: pga -> Linear / Diode Compressor -> RC Filter -> Driver -> ADC ----
    y_row2 = -4.8
    d.add(elm.Label().at((0.0, y_row2)).label("from pga →", halign="left", fontsize=9).color(_ACCENT))
    d.add(elm.Line().at((1.3, y_row2)).right().length(0.6))
    split_pt = d.here

    # Upper linear branch
    d.push()
    d.add(elm.Line().at(split_pt).up().length(0.9).color(_ACCENT if not cfg.compressed else _INACTIVE))
    _draw_switch(d, "Linear sw", active=not cfg.compressed)
    d.add(elm.Line().right().length(2.4).color(_ACCENT if not cfg.compressed else _INACTIVE))
    d.add(elm.Line().down().length(0.9).color(_ACCENT if not cfg.compressed else _INACTIVE))
    mode_pt = d.here
    d.pop()

    # Lower diode compression branch
    d.add(elm.Line().at(split_pt).down().length(1.0).color(_ACCENT if cfg.compressed else _INACTIVE))
    d.add(
        elm.Resistor()
        .right()
        .length(1.6)
        .label("Rcomp 10 kΩ", loc="bottom", fontsize=8)
        .color(_ACCENT if cfg.compressed else _INACTIVE)
        .linestyle("-" if cfg.compressed else "--")
    )
    knee_pt = d.here
    d.push()
    d.add(
        elm.Diode()
        .at(knee_pt)
        .down()
        .length(1.3)
        .label("1N4148" if real else "Dcomp", loc="bottom", fontsize=8)
        .color(_ACCENT if cfg.compressed else _INACTIVE)
        .linestyle("-" if cfg.compressed else "--")
    )
    d.add(
        elm.Label()
        .at(d.here)
        .label("Vblack", valign="top", fontsize=8)
        .color(_VOLT if cfg.compressed else _INACTIVE)
    )
    d.pop()
    _draw_switch(d, "Comp sw", active=cfg.compressed, loc="bottom")
    d.add(elm.Line().to(mode_pt).color(_ACCENT if cfg.compressed else _INACTIVE))

    # Active RC filter
    d.add(elm.Dot(radius=0.07).at(mode_pt))
    d.add(
        elm.Resistor()
        .at(mode_pt)
        .right()
        .length(2.0)
        .label(f"Rfilt {_fmt_eng(rfilt_ohms, 'Ω')}", fontsize=8.5)
    )
    filt_pt = d.here
    d.push()
    d.add(
        elm.Capacitor()
        .at(filt_pt)
        .down()
        .length(1.4)
        .label(f"Cfilt {_fmt_eng(cfilt_f, 'F')}\nfc={fc_khz:.1f} kHz", loc="bottom", fontsize=8)
    )
    d.add(elm.Ground())
    d.pop()

    # Filter follower + Output driver
    filt_op = d.add(elm.Opamp(leads=True).flip().anchor("in1").at(filt_pt))
    d.add(elm.Label().at(filt_op.center).label("Filter\nbuf", fontsize=8))
    d.add(elm.Line().at(filt_op.out).down().length(0.9))
    d.add(elm.Line().left().to((filt_op.in2[0], filt_op.out[1] - 0.9)))
    d.add(elm.Line().up().to(filt_op.in2))

    _annotate_node(d, filt_op.out, "filtered", snapshot, dy=0.38)
    d.add(elm.Line().at(filt_op.out).right().length(0.9))
    drv_op = d.add(elm.Opamp(leads=True).flip().anchor("in1").at(d.here))
    d.add(elm.Label().at(drv_op.center).label("ADC\ndrv", fontsize=8))
    d.add(elm.Line().at(drv_op.out).down().length(0.9))
    d.add(elm.Line().left().to((drv_op.in2[0], drv_op.out[1] - 0.9)))
    d.add(elm.Line().up().to(drv_op.in2))

    # Isolation resistor + ADC capacitive/resistive load
    d.add(elm.Resistor().at(drv_op.out).right().length(1.7).label("47 Ω", fontsize=8.5))
    adc_pt = d.here
    d.push()
    d.add(elm.Capacitor().at(adc_pt).down().length(1.4).label("20 pF ∥ 10 MΩ", loc="bottom", fontsize=8))
    d.add(elm.Ground())
    d.pop()
    _annotate_node(
        d,
        adc_pt,
        "adc",
        snapshot,
        clipped=bool(snapshot and snapshot.flags.get("adc_clipped")),
        dy=0.4,
    )
    d.add(elm.Line().at(adc_pt).right().length(0.7))
    d.add(
        elm.Label()
        .at(d.here)
        .label(f"ADC\n{cfg.bits}-bit\n0–{cfg.adc_range:g} V", halign="left", fontsize=9)
        .color(_ACCENT)
    )

    subtitle = (
        f"CDS: {'On' if cfg.cds else 'Bypass'} · PGA: {cfg.gain}× · "
        f"Mode: {'Diode compression' if cfg.compressed else 'Linear'} · "
        f"Filter fc ≈ {fc_khz:.1f} kHz · ADC: {cfg.bits}-bit (0–{cfg.adc_range:g} V)"
    )
    return _svg_card(
        d.get_imagedata("svg"),
        f"Analog Front-End ({cfg.model.title()} Circuit)",
        subtitle,
    )
