"""2D sensor array, bank partition, and readout bus SVG diagram."""

from html import escape

from camera.circuits.components import columns
from camera.schematic.nodes import NodeSnapshot
from camera.sensor.config import Config

_BANK_FILLS = (
    "#e0f2fe",
    "#dcfce7",
    "#fef3c7",
    "#fae8ff",
    "#ffe4e6",
    "#e0e7ff",
)
_BANK_STROKES = (
    "#0284c7",
    "#16a34a",
    "#d97706",
    "#9333ea",
    "#e11d48",
    "#4f46e5",
)


def _probed_bank(cfg: Config) -> int:
    for k in range(cfg.channels):
        if cfg.probe_col in columns(cfg, k):
            return k
    return 0


def render_array_svg(cfg: Config, snapshot: NodeSnapshot | None = None) -> str:
    """Render a self-contained SVG showing sensor geometry, banks, and probed pixel."""
    probe_bank = _probed_bank(cfg)
    width = 860
    grid_x, grid_y = 48, 72
    max_grid_w, max_grid_h = 520, 290

    cell_aspect = min(max_grid_w / max(1, cfg.cols), max_grid_h / max(1, cfg.rows))
    grid_w = max(120.0, cfg.cols * cell_aspect)
    grid_h = max(90.0, cfg.rows * cell_aspect)
    # Center grid nicely in the left region
    gx = grid_x + (max_grid_w - grid_w) / 2
    gy = grid_y + (max_grid_h - grid_h) / 2
    cw = grid_w / cfg.cols
    ch = grid_h / cfg.rows

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 470" '
        f'style="width:100%;max-width:{width}px;height:auto;font-family:system-ui,-apple-system,sans-serif;">'
    )
    parts.append(
        '<rect x="0" y="0" width="860" height="470" rx="10" fill="#ffffff" stroke="#e2e8f0"/>'
    )

    # Top title and configuration summary pills
    exec_label = (
        "Partitioned banks"
        if cfg.model == "components" and cfg.partitioned
        else (
            f"Solver: {cfg.solver}"
            if cfg.model == "reference"
            else "Monolithic"
        )
    )
    model_label = "Components (S5971 / ALD1106 / TL081)" if cfg.model == "components" else "Reference macromodel"
    parts.append(
        f'<text x="24" y="28" font-size="15" font-weight="700" fill="#0f172a">'
        f'Sensor Array &amp; Readout Topology — {cfg.rows}×{cfg.cols} ({cfg.rows * cfg.cols:,} px)</text>'
    )
    parts.append(
        f'<text x="24" y="47" font-size="12" fill="#475569">'
        f'{escape(model_label)} · {cfg.channels} readout bank(s) · {escape(exec_label)} · '
        f'Probed pixel ({cfg.probe_row}, {cfg.probe_col}) in Bank {probe_bank}</text>'
    )

    # Draw bank column bands
    detailed = cfg.rows <= 24 and cfg.cols <= 24
    for k in range(cfg.channels):
        col_range = columns(cfg, k)
        bx = gx + col_range.start * cw
        bw = len(col_range) * cw
        fill = _BANK_FILLS[k % len(_BANK_FILLS)]
        stroke = _BANK_STROKES[k % len(_BANK_STROKES)]
        parts.append(
            f'<rect x="{bx:.2f}" y="{gy:.2f}" width="{bw:.2f}" height="{grid_h:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{1.5 if k == probe_bank else 0.8}" '
            f'stroke-dasharray="{"none" if k == probe_bank else "4,3"}"/>'
        )
        if cfg.channels <= 12 or k in (0, probe_bank, cfg.channels - 1):
            label = f"B{k}" if cfg.channels > 8 else f"Bank {k}"
            parts.append(
                f'<text x="{bx + bw / 2:.2f}" y="{gy - 7:.2f}" text-anchor="middle" '
                f'font-size="10" font-weight="{"700" if k == probe_bank else "500"}" '
                f'fill="{stroke}">{label}</text>'
            )

    if detailed:
        for r in range(1, cfg.rows):
            y = gy + r * ch
            parts.append(
                f'<line x1="{gx:.2f}" y1="{y:.2f}" x2="{gx + grid_w:.2f}" y2="{y:.2f}" '
                f'stroke="#94a3b8" stroke-width="0.6" opacity="0.55"/>'
            )
        for c in range(1, cfg.cols):
            x = gx + c * cw
            parts.append(
                f'<line x1="{x:.2f}" y1="{gy:.2f}" x2="{x:.2f}" y2="{gy + grid_h:.2f}" '
                f'stroke="#94a3b8" stroke-width="0.6" opacity="0.55"/>'
            )
    else:
        # Subtle coarse mesh for dense sensors so SVG remains lightweight and readable
        step_r = max(1, cfg.rows // 16)
        step_c = max(1, cfg.cols // 16)
        for r in range(step_r, cfg.rows, step_r):
            y = gy + r * ch
            parts.append(
                f'<line x1="{gx:.2f}" y1="{y:.2f}" x2="{gx + grid_w:.2f}" y2="{y:.2f}" '
                f'stroke="#94a3b8" stroke-width="0.4" opacity="0.4"/>'
            )
        for c in range(step_c, cfg.cols, step_c):
            x = gx + c * cw
            parts.append(
                f'<line x1="{x:.2f}" y1="{gy:.2f}" x2="{x:.2f}" y2="{gy + grid_h:.2f}" '
                f'stroke="#94a3b8" stroke-width="0.4" opacity="0.4"/>'
            )

    # Outer border
    parts.append(
        f'<rect x="{gx:.2f}" y="{gy:.2f}" width="{grid_w:.2f}" height="{grid_h:.2f}" '
        f'fill="none" stroke="#334155" stroke-width="1.4"/>'
    )

    # Probed pixel highlight + crosshair
    px = gx + cfg.probe_col * cw
    py = gy + cfg.probe_row * ch
    pcx = px + cw / 2
    pcy = py + ch / 2
    if detailed:
        parts.append(
            f'<rect x="{px + 1:.2f}" y="{py + 1:.2f}" width="{max(2.0, cw - 2):.2f}" '
            f'height="{max(2.0, ch - 2):.2f}" fill="#2563eb" stroke="#ffffff" stroke-width="1.4" rx="2"/>'
        )
    else:
        parts.append(
            f'<line x1="{gx:.2f}" y1="{pcy:.2f}" x2="{gx + grid_w:.2f}" y2="{pcy:.2f}" '
            f'stroke="#2563eb" stroke-width="0.9" stroke-dasharray="3,2" opacity="0.75"/>'
        )
        parts.append(
            f'<line x1="{pcx:.2f}" y1="{gy:.2f}" x2="{pcx:.2f}" y2="{gy + grid_h:.2f}" '
            f'stroke="#2563eb" stroke-width="0.9" stroke-dasharray="3,2" opacity="0.75"/>'
        )
        parts.append(
            f'<circle cx="{pcx:.2f}" cy="{pcy:.2f}" r="5" fill="#2563eb" stroke="#ffffff" stroke-width="1.6"/>'
        )

    # Axis annotations
    parts.append(
        f'<text x="{gx + grid_w / 2:.2f}" y="{gy + grid_h + 15:.2f}" text-anchor="middle" '
        f'font-size="11" fill="#64748b">Columns (0 .. {cfg.cols - 1})</text>'
    )
    parts.append(
        f'<text x="{gx - 14:.2f}" y="{gy + grid_h / 2:.2f}" text-anchor="middle" '
        f'font-size="11" fill="#64748b" transform="rotate(-90 {gx - 14:.2f} {gy + grid_h / 2:.2f})">'
        f'Rows (0 .. {cfg.rows - 1})</text>'
    )

    # Readout buses & bank AFE blocks below grid
    afe_y = 398
    shown_banks = (
        list(range(cfg.channels))
        if cfg.channels <= 6
        else sorted({0, probe_bank, cfg.channels - 1})
    )
    slot_w = min(115.0, (max_grid_w - 20) / max(1, len(shown_banks)))
    start_ax = gx + (grid_w - len(shown_banks) * slot_w) / 2
    for idx, k in enumerate(shown_banks):
        col_range = columns(cfg, k)
        src_x = gx + (col_range.start + len(col_range) / 2) * cw
        dst_x = start_ax + idx * slot_w + slot_w / 2
        stroke = _BANK_STROKES[k % len(_BANK_STROKES)]
        parts.append(
            f'<path d="M {src_x:.2f} {gy + grid_h:.2f} L {src_x:.2f} {afe_y - 16} '
            f'L {dst_x:.2f} {afe_y - 16} L {dst_x:.2f} {afe_y}" fill="none" '
            f'stroke="{stroke}" stroke-width="{1.8 if k == probe_bank else 1.1}"/>'
        )
        bw_box = slot_w - 10
        bx_box = dst_x - bw_box / 2
        parts.append(
            f'<rect x="{bx_box:.2f}" y="{afe_y}" width="{bw_box:.2f}" height="46" rx="6" '
            f'fill="{"#eff6ff" if k == probe_bank else "#f8fafc"}" '
            f'stroke="{stroke}" stroke-width="{2.0 if k == probe_bank else 1.0}"/>'
        )
        parts.append(
            f'<text x="{dst_x:.2f}" y="{afe_y + 19}" text-anchor="middle" font-size="11" '
            f'font-weight="700" fill="#0f172a">AFE Bank {k}</text>'
        )
        parts.append(
            f'<text x="{dst_x:.2f}" y="{afe_y + 35}" text-anchor="middle" font-size="10" '
            f'fill="#475569">cols {col_range.start}–{col_range.stop - 1}</text>'
        )

    # Right-side inspector card: probed pixel & active chain summary
    card_x, card_y, card_w, card_h = 602, 72, 234, 372
    parts.append(
        f'<rect x="{card_x}" y="{card_y}" width="{card_w}" height="{card_h}" rx="8" '
        f'fill="#f8fafc" stroke="#cbd5e1"/>'
    )
    parts.append(
        f'<text x="{card_x + 14}" y="{card_y + 24}" font-size="13" font-weight="700" fill="#0f172a">'
        f'Probed Pixel &amp; Chain</text>'
    )
    lines = [
        ("Coordinates", f"row {cfg.probe_row}, col {cfg.probe_col}"),
        ("Bank", f"Bank {probe_bank} (width {len(columns(cfg, probe_bank))})"),
        ("Exposure", f"{cfg.exposure * 1e3:g} ms"),
        ("Pixel slot", f"{cfg.slot * 1e6:g} µs"),
        ("CDS mode", "Enabled (br − bs)" if cfg.cds else "Bypassed (nominal)"),
        ("PGA gain", f"{cfg.gain}×"),
        ("Compressor", "1N4148 / Diode" if cfg.compressed else "Linear"),
        ("ADC", f"{cfg.bits}-bit · 0–{cfg.adc_range:g} V"),
    ]
    cy = card_y + 52
    for label, val in lines:
        parts.append(
            f'<text x="{card_x + 14}" y="{cy}" font-size="11" fill="#64748b">{escape(label)}</text>'
        )
        parts.append(
            f'<text x="{card_x + card_w - 14}" y="{cy}" text-anchor="end" font-size="11" '
            f'font-weight="600" fill="#0f172a">{escape(val)}</text>'
        )
        cy += 22

    # Post-acquisition probe summary box
    box_y = cy + 12
    if snapshot is not None:
        clipped = snapshot.flags.get("adc_clipped", False) or snapshot.flags.get(
            "pga_clipped", False
        )
        box_fill = "#fef2f2" if clipped else "#eff6ff"
        box_stroke = "#dc2626" if clipped else "#2563eb"
        parts.append(
            f'<rect x="{card_x + 12}" y="{box_y}" width="{card_w - 24}" height="122" rx="6" '
            f'fill="{box_fill}" stroke="{box_stroke}"/>'
        )
        stale_txt = " (stale)" if snapshot.stale else ""
        parts.append(
            f'<text x="{card_x + 22}" y="{box_y + 20}" font-size="11" font-weight="700" '
            f'fill="{box_stroke}">{escape(snapshot.phase)}{stale_txt}</text>'
        )
        parts.append(
            f'<text x="{card_x + 22}" y="{box_y + 37}" font-size="10.5" fill="#334155">'
            f't = {snapshot.time_s * 1e3:.3f} ms · code {snapshot.probe_code}</text>'
        )
        v_rows = [
            ("V(pd)", snapshot.voltages.get("pd")),
            ("V(cds)", snapshot.voltages.get("cds")),
            ("V(pga)", snapshot.voltages.get("pga")),
            ("V(adc)", snapshot.voltages.get("adc")),
        ]
        vy = box_y + 58
        for kname, vval in v_rows:
            vtxt = f"{vval:.3f} V" if vval is not None else "—"
            parts.append(
                f'<text x="{card_x + 22}" y="{vy}" font-size="10.5" fill="#475569">{kname}</text>'
            )
            parts.append(
                f'<text x="{card_x + card_w - 22}" y="{vy}" text-anchor="end" '
                f'font-size="10.5" font-weight="700" fill="#0f172a">{vtxt}</text>'
            )
            vy += 17
    else:
        parts.append(
            f'<rect x="{card_x + 12}" y="{box_y}" width="{card_w - 24}" height="80" rx="6" '
            f'fill="#ffffff" stroke="#cbd5e1" stroke-dasharray="4,3"/>'
        )
        parts.append(
            f'<text x="{card_x + card_w / 2}" y="{box_y + 36}" text-anchor="middle" '
            f'font-size="11" fill="#64748b">Run Acquire to annotate</text>'
        )
        parts.append(
            f'<text x="{card_x + card_w / 2}" y="{box_y + 53}" text-anchor="middle" '
            f'font-size="11" fill="#64748b">live node voltages</text>'
        )

    parts.append("</svg>")
    return (
        '<div style="background:#ffffff;border-radius:10px;padding:6px;overflow-x:auto;">'
        + "".join(parts)
        + "</div>"
    )
