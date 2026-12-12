"""Native Streamlit v2 HTML5 Canvas pixel-grid editor (zero external deps)."""

from __future__ import annotations

import numpy as np
import streamlit as st

from camera.optics.drawing import (
    VALUE_SCALE,
    decode_grid_payload,
    encode_grid_payload,
)

_HTML = """
<div class="pe-wrap">
  <div class="pe-toolbar">
    <div class="pe-group" role="group" aria-label="Tools">
      <button type="button" class="pe-btn" data-tool="paint" title="Paint (left-drag)">Paint</button>
      <button type="button" class="pe-btn" data-tool="eraser" title="Eraser (100% white, or right-drag)">Eraser</button>
      <button type="button" class="pe-btn" data-tool="line" title="Straight line">Line</button>
      <button type="button" class="pe-btn" data-tool="rect" title="Rectangle">Rect</button>
      <button type="button" class="pe-btn" data-tool="circle" title="Circle / Ellipse">Circle</button>
      <button type="button" class="pe-btn" data-tool="eyedropper" title="Pick brightness from a pixel">Pick</button>
    </div>

    <label class="pe-toggle" title="Toggle outline vs filled for Rect and Circle">
      <input type="checkbox" class="pe-filled" />
      <span>Filled</span>
    </label>

    <div class="pe-group pe-brightness" aria-label="Optical brightness">
      <span class="pe-label">Light</span>
      <span class="pe-swatch" title="Current brush brightness"></span>
      <input type="range" class="pe-range" min="0" max="100" step="1" value="0" />
      <span class="pe-pct">0%</span>
    </div>

    <div class="pe-group" role="group" aria-label="Brush size">
      <span class="pe-label">Size</span>
      <button type="button" class="pe-btn pe-size" data-size="1">1×</button>
      <button type="button" class="pe-btn pe-size" data-size="2">2×</button>
      <button type="button" class="pe-btn pe-size" data-size="3">3×</button>
      <button type="button" class="pe-btn pe-size" data-size="5">5×</button>
    </div>

    <div class="pe-group" role="group" aria-label="Actions">
      <button type="button" class="pe-btn" data-action="undo" title="Undo (Ctrl+Z)">Undo</button>
      <button type="button" class="pe-btn" data-action="redo" title="Redo (Ctrl+Y)">Redo</button>
      <button type="button" class="pe-btn" data-action="invert" title="Invert all pixel intensities">Invert</button>
      <button type="button" class="pe-btn" data-action="fill" title="Fill entire grid with current brightness">Fill</button>
      <button type="button" class="pe-btn" data-action="clear" title="Clear grid to 100% white">Clear</button>
    </div>
  </div>

  <div class="pe-stage">
    <canvas class="pe-canvas"></canvas>
  </div>

  <div class="pe-status"></div>
</div>
"""

_CSS = """
.pe-wrap {
  font-family: var(--st-font, system-ui, -apple-system, sans-serif);
  color: var(--st-text-color, #262730);
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
  user-select: none;
  -webkit-user-select: none;
}

.pe-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem 0.75rem;
  padding: 0.45rem 0.6rem;
  border-radius: 0.5rem;
  background: var(--st-secondary-background-color, #f0f2f6);
  border: 1px solid rgba(128, 128, 128, 0.22);
}

.pe-group {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
}

.pe-label {
  font-size: 0.78rem;
  font-weight: 600;
  opacity: 0.8;
  margin-right: 0.15rem;
}

.pe-btn {
  appearance: none;
  border: 1px solid rgba(128, 128, 128, 0.35);
  background: var(--st-background-color, #ffffff);
  color: var(--st-text-color, #262730);
  border-radius: 0.35rem;
  padding: 0.24rem 0.52rem;
  font-size: 0.78rem;
  font-weight: 500;
  cursor: pointer;
  line-height: 1.25;
  transition: background-color 0.1s ease, border-color 0.1s ease, color 0.1s ease;
}

.pe-btn:hover:not(:disabled) {
  border-color: var(--st-primary-color, #ff4b4b);
}

.pe-btn.active {
  background: var(--st-primary-color, #ff4b4b);
  border-color: var(--st-primary-color, #ff4b4b);
  color: #ffffff;
}

.pe-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.pe-toggle {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.78rem;
  font-weight: 500;
  cursor: pointer;
  padding: 0.2rem 0.4rem;
  border-radius: 0.35rem;
}

.pe-toggle.dimmed {
  opacity: 0.48;
}

.pe-toggle input {
  accent-color: var(--st-primary-color, #ff4b4b);
  margin: 0;
  cursor: pointer;
}

.pe-brightness {
  gap: 0.35rem;
}

.pe-swatch {
  display: inline-block;
  width: 1.1rem;
  height: 1.1rem;
  border-radius: 0.25rem;
  border: 1px solid rgba(128, 128, 128, 0.55);
  background: rgb(0, 0, 0);
  flex-shrink: 0;
}

.pe-range {
  width: 6.2rem;
  accent-color: var(--st-primary-color, #ff4b4b);
  cursor: pointer;
}

.pe-pct {
  font-size: 0.78rem;
  font-variant-numeric: tabular-nums;
  min-width: 2.5rem;
  text-align: right;
  font-weight: 600;
}

.pe-stage {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  padding: 0.25rem 0;
}

.pe-canvas {
  display: block;
  border: 1px solid rgba(128, 128, 128, 0.55);
  border-radius: 0.25rem;
  cursor: crosshair;
  touch-action: none;
  image-rendering: pixelated;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
}

.pe-status {
  font-size: 0.8rem;
  font-variant-numeric: tabular-nums;
  opacity: 0.82;
  min-height: 1.2rem;
}
"""

_JS = f"""
const VALUE_SCALE = {VALUE_SCALE};
const MAX_BOX = 400;
const MAX_HISTORY = 50;

function stampBrush(grid, rows, cols, r, c, size, value) {{
  const off = -Math.floor((size - 1) / 2);
  let changed = false;
  for (let dr = 0; dr < size; dr++) {{
    const rr = r + off + dr;
    if (rr < 0 || rr >= rows) continue;
    const rowOff = rr * cols;
    for (let dc = 0; dc < size; dc++) {{
      const cc = c + off + dc;
      if (cc < 0 || cc >= cols) continue;
      if (grid[rowOff + cc] !== value) {{
        grid[rowOff + cc] = value;
        changed = true;
      }}
    }}
  }}
  return changed;
}}

function bresenham(r0, c0, r1, c1, visit) {{
  let dr = Math.abs(r1 - r0);
  let dc = Math.abs(c1 - c0);
  const sr = r0 < r1 ? 1 : -1;
  const sc = c0 < c1 ? 1 : -1;
  let err = dr - dc;
  let r = r0;
  let c = c0;
  while (true) {{
    visit(r, c);
    if (r === r1 && c === c1) break;
    const e2 = 2 * err;
    if (e2 > -dc) {{
      err -= dc;
      r += sr;
    }}
    if (e2 < dr) {{
      err += dr;
      c += sc;
    }}
  }}
}}

function shapeCells(tool, r0, c0, r1, c1, size, filled, rows, cols) {{
  const cells = new Map();
  const addCell = (r, c) => {{
    if (r >= 0 && r < rows && c >= 0 && c < cols) {{
      cells.set(r * cols + c, [r, c]);
    }}
  }};

  if (tool === "line") {{
    const off = -Math.floor((size - 1) / 2);
    bresenham(r0, c0, r1, c1, (r, c) => {{
      for (let dr = 0; dr < size; dr++) {{
        for (let dc = 0; dc < size; dc++) {{
          addCell(r + off + dr, c + off + dc);
        }}
      }}
    }});
    return Array.from(cells.values());
  }}

  const minR = Math.min(r0, r1);
  const maxR = Math.max(r0, r1);
  const minC = Math.min(c0, c1);
  const maxC = Math.max(c0, c1);

  if (tool === "rect") {{
    for (let r = minR; r <= maxR; r++) {{
      for (let c = minC; c <= maxC; c++) {{
        if (filled || r === minR || r === maxR || c === minC || c === maxC) {{
          addCell(r, c);
        }}
      }}
    }}
    return Array.from(cells.values());
  }}

  if (tool === "circle") {{
    if (minR === maxR && minC === maxC) {{
      addCell(minR, minC);
      return Array.from(cells.values());
    }}
    const cy = (minR + maxR) / 2;
    const cx = (minC + maxC) / 2;
    const ry = (maxR - minR) / 2 + 0.5;
    const rx = (maxC - minC) / 2 + 0.5;
    const inside = (r, c) => {{
      const nr = (r - cy) / ry;
      const nc = (c - cx) / rx;
      return nr * nr + nc * nc <= 1.0;
    }};
    for (let r = minR; r <= maxR; r++) {{
      for (let c = minC; c <= maxC; c++) {{
        if (!inside(r, c)) continue;
        if (
          filled ||
          !inside(r - 1, c) ||
          !inside(r + 1, c) ||
          !inside(r, c - 1) ||
          !inside(r, c + 1)
        ) {{
          addCell(r, c);
        }}
      }}
    }}
    return Array.from(cells.values());
  }}

  return [];
}}

export default function(component) {{
  const {{ data, setTriggerValue, parentElement }} = component;
  const rows = Math.max(1, Number(data?.rows ?? 10));
  const cols = Math.max(1, Number(data?.cols ?? 10));
  const probeRow = Math.max(0, Math.min(rows - 1, Number(data?.probeRow ?? 0)));
  const probeCol = Math.max(0, Math.min(cols - 1, Number(data?.probeCol ?? 0)));
  const incomingPixels = Array.isArray(data?.pixels) ? data.pixels : null;

  let st = parentElement._peState;
  if (!st) {{
    st = {{
      initialized: false,
      rows,
      cols,
      pixels: new Int16Array(rows * cols).fill(VALUE_SCALE),
      probeRow,
      probeCol,
      tool: "paint",
      prevDrawTool: "paint",
      brushSize: 1,
      brightnessPct: 0,
      filled: false,
      undoStack: [],
      redoStack: [],
      mountId: Math.random().toString(36).slice(2, 10),
      clientRev: 0,
      hover: null,
      dragging: false,
      dragMode: null,
      dragValue: 0,
      dragStart: null,
      dragLast: null,
      dragCurr: null,
      dragChanged: false,
      preStrokeSnapshot: null,
      offscreen: document.createElement("canvas"),
      setTriggerValue,
    }};
    parentElement._peState = st;
  }}

  // Always keep latest trigger callback and probe coordinates.
  st.setTriggerValue = setTriggerValue;
  st.probeRow = probeRow;
  st.probeCol = probeCol;

  const shapeChanged = !st.initialized || st.rows !== rows || st.cols !== cols;
  if (shapeChanged) {{
    st.rows = rows;
    st.cols = cols;
    const next = new Int16Array(rows * cols);
    if (incomingPixels && incomingPixels.length === rows * cols) {{
      for (let i = 0; i < next.length; i++) {{
        next[i] = Math.max(0, Math.min(VALUE_SCALE, Math.round(Number(incomingPixels[i]))));
      }}
    }} else {{
      next.fill(VALUE_SCALE);
    }}
    st.pixels = next;
    st.undoStack = [];
    st.redoStack = [];
    st.dragging = false;
    st.hover = null;
    st.initialized = true;
  }}

  const canvas = parentElement.querySelector(".pe-canvas");
  const statusEl = parentElement.querySelector(".pe-status");
  const rangeEl = parentElement.querySelector(".pe-range");
  const pctEl = parentElement.querySelector(".pe-pct");
  const swatchEl = parentElement.querySelector(".pe-swatch");
  const filledEl = parentElement.querySelector(".pe-filled");
  const filledLabelEl = parentElement.querySelector(".pe-toggle");
  const toolBtns = Array.from(parentElement.querySelectorAll("[data-tool]"));
  const sizeBtns = Array.from(parentElement.querySelectorAll("[data-size]"));
  const undoBtn = parentElement.querySelector('[data-action="undo"]');
  const redoBtn = parentElement.querySelector('[data-action="redo"]');
  const invertBtn = parentElement.querySelector('[data-action="invert"]');
  const fillBtn = parentElement.querySelector('[data-action="fill"]');
  const clearBtn = parentElement.querySelector('[data-action="clear"]');

  function computeLayout() {{
    const maxDim = Math.max(st.rows, st.cols);
    const cellPx = maxDim <= 100
      ? Math.max(4, Math.floor(MAX_BOX / maxDim))
      : MAX_BOX / maxDim;
    const cssW = Math.max(1, Math.round(st.cols * cellPx));
    const cssH = Math.max(1, Math.round(st.rows * cellPx));
    return {{ cellPx, cssW, cssH }};
  }}

  function updateToolbarUI() {{
    toolBtns.forEach((btn) => {{
      btn.classList.toggle("active", btn.dataset.tool === st.tool);
    }});
    sizeBtns.forEach((btn) => {{
      btn.classList.toggle("active", Number(btn.dataset.size) === st.brushSize);
    }});
    rangeEl.value = String(st.brightnessPct);
    pctEl.textContent = `${{st.brightnessPct}}%`;
    const g = Math.round((st.brightnessPct / 100) * 255);
    swatchEl.style.background = `rgb(${{g}}, ${{g}}, ${{g}})`;
    filledEl.checked = st.filled;
    const isShape = st.tool === "rect" || st.tool === "circle";
    filledLabelEl.classList.toggle("dimmed", !isShape);
    undoBtn.disabled = st.undoStack.length === 0;
    redoBtn.disabled = st.redoStack.length === 0;
    canvas.style.cursor = st.tool === "eyedropper" ? "copy" : "crosshair";
  }}

  function updateStatus() {{
    if (st.hover) {{
      const {{ r, c }} = st.hover;
      const pct = Math.round((st.pixels[r * st.cols + c] / VALUE_SCALE) * 100);
      statusEl.textContent =
        `Cell (${{r}}, ${{c}}) · ${{pct}}% optical power · Probed: (${{st.probeRow}}, ${{st.probeCol}})`;
    }} else {{
      statusEl.textContent =
        `${{st.rows}}×${{st.cols}} pixel grid · Probed: (${{st.probeRow}}, ${{st.probeCol}}) · Right-drag erases to 100%`;
    }}
  }}

  function render() {{
    const {{ cellPx, cssW, cssH }} = computeLayout();
    const dpr = window.devicePixelRatio || 1;
    const targetW = Math.round(cssW * dpr);
    const targetH = Math.round(cssH * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {{
      canvas.width = targetW;
      canvas.height = targetH;
      canvas.style.width = `${{cssW}}px`;
      canvas.style.height = `${{cssH}}px`;
    }}

    const off = st.offscreen;
    if (off.width !== st.cols || off.height !== st.rows) {{
      off.width = st.cols;
      off.height = st.rows;
    }}
    const offCtx = off.getContext("2d");
    const img = offCtx.createImageData(st.cols, st.rows);
    const buf = img.data;
    const px = st.pixels;
    for (let i = 0; i < px.length; i++) {{
      const g = Math.round((px[i] * 255) / VALUE_SCALE);
      const j = i * 4;
      buf[j] = g;
      buf[j + 1] = g;
      buf[j + 2] = g;
      buf[j + 3] = 255;
    }}

    // Live shape preview overlaid directly onto offscreen image data.
    if (st.dragging && st.dragMode === "shape" && st.dragStart && st.dragCurr) {{
      const preview = shapeCells(
        st.tool,
        st.dragStart.r,
        st.dragStart.c,
        st.dragCurr.r,
        st.dragCurr.c,
        st.brushSize,
        st.filled,
        st.rows,
        st.cols
      );
      const g = Math.round((st.dragValue * 255) / VALUE_SCALE);
      for (const [r, c] of preview) {{
        const j = (r * st.cols + c) * 4;
        buf[j] = g;
        buf[j + 1] = g;
        buf[j + 2] = g;
        buf[j + 3] = 255;
      }}
    }}
    offCtx.putImageData(img, 0, 0);

    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(off, 0, 0, cssW, cssH);

    // Auto-hiding gridlines when cells are >= 8 CSS pixels wide.
    const actualCellW = cssW / st.cols;
    const actualCellH = cssH / st.rows;
    if (actualCellW >= 8 && actualCellH >= 8) {{
      ctx.strokeStyle = "rgba(128, 128, 128, 0.28)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let c = 1; c < st.cols; c++) {{
        const x = Math.round(c * actualCellW) + 0.5;
        ctx.moveTo(x, 0);
        ctx.lineTo(x, cssH);
      }}
      for (let r = 1; r < st.rows; r++) {{
        const y = Math.round(r * actualCellH) + 0.5;
        ctx.moveTo(0, y);
        ctx.lineTo(cssW, y);
      }}
      ctx.stroke();
    }}

    // Probed-pixel highlight (high-contrast dual ring visible on white or black).
    const pxX = st.probeCol * actualCellW;
    const pxY = st.probeRow * actualCellH;
    if (actualCellW >= 6 && actualCellH >= 6) {{
      ctx.strokeStyle = "#ff4b4b";
      ctx.lineWidth = 2;
      ctx.strokeRect(pxX + 1, pxY + 1, Math.max(1, actualCellW - 2), Math.max(1, actualCellH - 2));
      if (actualCellW >= 10 && actualCellH >= 10) {{
        ctx.strokeStyle = "rgba(255, 255, 255, 0.9)";
        ctx.lineWidth = 1;
        ctx.strokeRect(pxX + 2.5, pxY + 2.5, Math.max(1, actualCellW - 5), Math.max(1, actualCellH - 5));
      }}
    }} else {{
      const cx = pxX + actualCellW / 2;
      const cy = pxY + actualCellH / 2;
      ctx.strokeStyle = "#ff4b4b";
      ctx.lineWidth = 1.5;
      ctx.strokeRect(cx - 4, cy - 4, 8, 8);
    }}

    // Hover footprint preview.
    if (st.hover && !st.dragging) {{
      const showBrush = st.tool === "paint" || st.tool === "eraser" || st.tool === "line";
      const size = showBrush ? st.brushSize : 1;
      const offIdx = -Math.floor((size - 1) / 2);
      const r0 = Math.max(0, st.hover.r + offIdx);
      const c0 = Math.max(0, st.hover.c + offIdx);
      const r1 = Math.min(st.rows - 1, st.hover.r + offIdx + size - 1);
      const c1 = Math.min(st.cols - 1, st.hover.c + offIdx + size - 1);
      ctx.strokeStyle = "rgba(37, 99, 235, 0.85)";
      ctx.lineWidth = 1.5;
      ctx.strokeRect(
        c0 * actualCellW + 0.75,
        r0 * actualCellH + 0.75,
        Math.max(2, (c1 - c0 + 1) * actualCellW - 1.5),
        Math.max(2, (r1 - r0 + 1) * actualCellH - 1.5)
      );
    }}

    ctx.restore();
    updateStatus();
  }}

  function pushUndo(snapshot) {{
    st.undoStack.push(snapshot);
    if (st.undoStack.length > MAX_HISTORY) {{
      st.undoStack.shift();
    }}
    st.redoStack = [];
  }}

  function commitToStreamlit() {{
    st.clientRev += 1;
    updateToolbarUI();
    render();
    st.setTriggerValue("drawing", {{
      token: `${{st.mountId}}:${{st.clientRev}}`,
      rows: st.rows,
      cols: st.cols,
      pixels: Array.from(st.pixels),
    }});
  }}

  function eventToCell(e) {{
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const c = Math.max(0, Math.min(st.cols - 1, Math.floor(((e.clientX - rect.left) / rect.width) * st.cols)));
    const r = Math.max(0, Math.min(st.rows - 1, Math.floor(((e.clientY - rect.top) / rect.height) * st.rows)));
    return {{ r, c }};
  }}

  function doUndo() {{
    if (st.undoStack.length === 0) return;
    st.redoStack.push(st.pixels.slice());
    st.pixels = st.undoStack.pop();
    commitToStreamlit();
  }}

  function doRedo() {{
    if (st.redoStack.length === 0) return;
    st.undoStack.push(st.pixels.slice());
    st.pixels = st.redoStack.pop();
    commitToStreamlit();
  }}

  function doInvert() {{
    pushUndo(st.pixels.slice());
    for (let i = 0; i < st.pixels.length; i++) {{
      st.pixels[i] = VALUE_SCALE - st.pixels[i];
    }}
    commitToStreamlit();
  }}

  function doFill(val) {{
    let diff = false;
    for (let i = 0; i < st.pixels.length; i++) {{
      if (st.pixels[i] !== val) {{
        diff = true;
        break;
      }}
    }}
    if (!diff) return;
    pushUndo(st.pixels.slice());
    st.pixels.fill(val);
    commitToStreamlit();
  }}

  // Bind toolbar controls cleanly via property assignment (idempotent on rerun).
  toolBtns.forEach((btn) => {{
    btn.onclick = () => {{
      const next = btn.dataset.tool;
      if (next !== "eyedropper") {{
        st.prevDrawTool = next;
      }}
      st.tool = next;
      updateToolbarUI();
      render();
    }};
  }});

  sizeBtns.forEach((btn) => {{
    btn.onclick = () => {{
      st.brushSize = Number(btn.dataset.size);
      updateToolbarUI();
      render();
    }};
  }});

  rangeEl.oninput = () => {{
    st.brightnessPct = Math.max(0, Math.min(100, Number(rangeEl.value)));
    updateToolbarUI();
  }};

  filledEl.onchange = () => {{
    st.filled = Boolean(filledEl.checked);
    updateToolbarUI();
  }};

  undoBtn.onclick = doUndo;
  redoBtn.onclick = doRedo;
  invertBtn.onclick = doInvert;
  fillBtn.onclick = () => doFill(Math.round((st.brightnessPct / 100) * VALUE_SCALE));
  clearBtn.onclick = () => doFill(VALUE_SCALE);

  canvas.oncontextmenu = (e) => e.preventDefault();

  canvas.onpointerdown = (e) => {{
    if (e.button !== 0 && e.button !== 2) return;
    e.preventDefault();
    const cell = eventToCell(e);
    if (!cell) return;

    const isRightClick = e.button === 2;

    if (!isRightClick && st.tool === "eyedropper") {{
      const sampled = st.pixels[cell.r * st.cols + cell.c];
      st.brightnessPct = Math.round((sampled / VALUE_SCALE) * 100);
      st.tool = st.prevDrawTool || "paint";
      updateToolbarUI();
      render();
      return;
    }}

    try {{
      canvas.setPointerCapture(e.pointerId);
    }} catch (_) {{}}

    st.dragging = true;
    st.hover = cell;
    st.dragStart = cell;
    st.dragLast = cell;
    st.dragCurr = cell;
    st.preStrokeSnapshot = st.pixels.slice();
    st.dragChanged = false;

    const brushVal = Math.round((st.brightnessPct / 100) * VALUE_SCALE);
    if (isRightClick || st.tool === "eraser") {{
      st.dragMode = "free";
      st.dragValue = VALUE_SCALE;
      st.dragChanged = stampBrush(st.pixels, st.rows, st.cols, cell.r, cell.c, st.brushSize, VALUE_SCALE);
    }} else if (st.tool === "paint") {{
      st.dragMode = "free";
      st.dragValue = brushVal;
      st.dragChanged = stampBrush(st.pixels, st.rows, st.cols, cell.r, cell.c, st.brushSize, brushVal);
    }} else {{
      st.dragMode = "shape";
      st.dragValue = brushVal;
    }}
    render();
  }};

  canvas.onpointermove = (e) => {{
    const cell = eventToCell(e);
    st.hover = cell;
    if (!st.dragging || !cell) {{
      render();
      return;
    }}
    st.dragCurr = cell;
    if (st.dragMode === "free") {{
      bresenham(st.dragLast.r, st.dragLast.c, cell.r, cell.c, (r, c) => {{
        if (stampBrush(st.pixels, st.rows, st.cols, r, c, st.brushSize, st.dragValue)) {{
          st.dragChanged = true;
        }}
      }});
      st.dragLast = cell;
    }}
    render();
  }};

  const finishStroke = (e) => {{
    if (!st.dragging) return;
    if (e && canvas.hasPointerCapture && canvas.hasPointerCapture(e.pointerId)) {{
      try {{
        canvas.releasePointerCapture(e.pointerId);
      }} catch (_) {{}}
    }}

    if (st.dragMode === "shape" && st.dragStart && st.dragCurr) {{
      const cells = shapeCells(
        st.tool,
        st.dragStart.r,
        st.dragStart.c,
        st.dragCurr.r,
        st.dragCurr.c,
        st.brushSize,
        st.filled,
        st.rows,
        st.cols
      );
      for (const [r, c] of cells) {{
        const idx = r * st.cols + c;
        if (st.pixels[idx] !== st.dragValue) {{
          st.pixels[idx] = st.dragValue;
          st.dragChanged = true;
        }}
      }}
    }}

    const changed = st.dragChanged;
    const snap = st.preStrokeSnapshot;
    st.dragging = false;
    st.dragMode = null;
    st.dragStart = null;
    st.dragLast = null;
    st.dragCurr = null;
    st.preStrokeSnapshot = null;
    st.dragChanged = false;

    if (changed && snap) {{
      pushUndo(snap);
      commitToStreamlit();
    }} else {{
      render();
    }}
  }};

  canvas.onpointerup = finishStroke;
  canvas.onpointercancel = finishStroke;
  canvas.onpointerleave = () => {{
    if (!st.dragging) {{
      st.hover = null;
      render();
    }}
  }};

  const onKeyDown = (e) => {{
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const active = document.activeElement;
    if (active) {{
      const tag = active.tagName;
      if (tag === "TEXTAREA") return;
      if (tag === "INPUT" && active.type !== "range" && active.type !== "checkbox" && active.type !== "button") {{
        return;
      }}
    }}
    const key = e.key.toLowerCase();
    if (key === "z" && !e.shiftKey) {{
      if (st.undoStack.length > 0) {{
        e.preventDefault();
        doUndo();
      }}
    }} else if (key === "y" || (key === "z" && e.shiftKey)) {{
      if (st.redoStack.length > 0) {{
        e.preventDefault();
        doRedo();
      }}
    }}
  }};

  window.addEventListener("keydown", onKeyDown);
  updateToolbarUI();
  render();

  return () => {{
    window.removeEventListener("keydown", onKeyDown);
  }};
}}
"""

_PIXEL_EDITOR = st.components.v2.component(
    "analog_cam_pixel_editor",
    html=_HTML,
    css=_CSS,
    js=_JS,
    isolate_styles=True,
)


def render_pixel_editor(
    grid: np.ndarray,
    *,
    probe_row: int,
    probe_col: int,
    key: str = "pixel_editor",
) -> tuple[str, np.ndarray] | None:
    """Mount the interactive pixel-grid editor and return ``(token, grid)`` on edit."""
    rows, cols = grid.shape
    result = _PIXEL_EDITOR(
        key=key,
        data={
            "rows": int(rows),
            "cols": int(cols),
            "probeRow": int(probe_row),
            "probeCol": int(probe_col),
            "pixels": encode_grid_payload(grid),
        },
        on_drawing_change=lambda: None,
    )
    if result is None:
        return None
    return decode_grid_payload(getattr(result, "drawing", None))
