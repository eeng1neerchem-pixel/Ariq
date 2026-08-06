/* The decadal calendar strip — the signature element.
 *
 * The season is a horizontal ledger of 24 decades. Every field is one row and
 * every delivery is a mark, so a whole season's schedule is a single object you
 * can look at rather than a table you have to read.
 *
 * The argument the district needs to see is in the PATTERN, not in any number:
 * the baseline is a fixed rotation, so it prints as regular diagonal banding
 * that ignores what is growing. The optimized schedule bends to each crop's
 * phenology, so wheat rows fill early and empty by July while cotton rows fill
 * through July and August. Two panels, same ink, same scale.
 */

export type Field = {
  id: string;
  crop: string;
  ha: number;
  demand: number[];
  base: number[] | null;
  opt: number[] | null;
  /* Service ratios come from the model, not from this file. They depend on
   * initial soil storage, which the browser never sees; recomputing them here
   * silently omitted it and reported every field below 70% service. */
  svcB: number | null;
  svcO: number | null;
};

const INK = "#2a4b54";
const GAIN = "#00a189";
const RULE = "#ded9cc";
const SILT = "#8d8778";
const COTTON = "#fbfaf6";

/** Crop display order and label. Groups the ledger so phenology is legible. */
export const CROP_ORDER = [
  ["winter_wheat", "Winter wheat"],
  ["winter_wheat_then_second_crop", "Wheat + second crop"],
  ["cotton", "Cotton"],
  ["cotton_2", "Cotton"],
  ["perennial_orchard_or_lucerne", "Perennial"],
  ["other_summer_crop", "Other summer crop"],
  ["fallow_bare", "Fallow"],
] as const;

function cropRank(c: string): number {
  const i = CROP_ORDER.findIndex(([k]) => k === c);
  return i < 0 ? 99 : i;
}

export function sortForLedger(fields: Field[]): Field[] {
  return [...fields].sort((a, b) => {
    const d = cropRank(a.crop) - cropRank(b.crop);
    if (d) return d;
    // within a crop, order by when water is first needed: makes the
    // phenology gradient visible as a soft diagonal instead of noise
    const fa = a.demand.findIndex((v) => v > 0);
    const fb = b.demand.findIndex((v) => v > 0);
    if (fa !== fb) return fa - fb;
    return b.ha - a.ha;
  });
}

function setupCanvas(c: HTMLCanvasElement, w: number, h: number) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  c.width = Math.round(w * dpr);
  c.height = Math.round(h * dpr);
  c.style.width = w + "px";
  c.style.height = h + "px";
  const ctx = c.getContext("2d")!;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.textBaseline = "middle";
  ctx.font = '600 9px "Archivo Narrow", sans-serif';
  return ctx;
}

type LedgerOpts = {
  decades: string[];
  rowH?: number;
  colW?: number;
  gap?: number;
};

/** Dense two-panel ledger: baseline beside optimized, plus a service column. */
export function drawLedger(
  canvas: HTMLCanvasElement,
  fields: Field[],
  opts: LedgerOpts
) {
  const rowH = opts.rowH ?? 1.5;
  const colW = opts.colW ?? 18;
  const gap = opts.gap ?? 38;
  const T = opts.decades.length;
  const labelW = 118;
  const svcW = 74;
  const panelW = T * colW;
  const headH = 26;
  const bodyH = fields.length * rowH;
  const W = labelW + panelW + gap + panelW + gap + svcW;
  const H = headH + bodyH + 30;

  const ctx = setupCanvas(canvas, W, H);
  ctx.fillStyle = COTTON;
  ctx.fillRect(0, 0, W, H);

  // Shared scale across both panels, so the two are directly comparable.
  let peak = 0;
  for (const f of fields) {
    for (let t = 0; t < T; t++) {
      peak = Math.max(peak, f.base?.[t] ?? 0, f.opt?.[t] ?? 0);
    }
  }
  if (peak <= 0) peak = 1;

  const x0 = labelW;
  const x1 = labelW + panelW + gap;

  // month rules and labels
  const drawFrame = (x: number, title: string) => {
    ctx.fillStyle = "#57524a";
    ctx.font = '700 10px "Archivo Narrow", sans-serif';
    ctx.fillText(title, x, 9);
    ctx.font = '600 9px "Archivo Narrow", sans-serif';
    for (let t = 0; t < T; t++) {
      const d = opts.decades[t];
      const isMonthStart = d.endsWith("D1");
      if (isMonthStart) {
        ctx.strokeStyle = RULE;
        ctx.beginPath();
        ctx.moveTo(x + t * colW + 0.5, headH - 8);
        ctx.lineTo(x + t * colW + 0.5, headH + bodyH);
        ctx.stroke();
        ctx.fillStyle = SILT;
        ctx.fillText(d.slice(5, 7), x + t * colW + 2, headH - 14);
      }
    }
    ctx.strokeStyle = RULE;
    ctx.strokeRect(x + 0.5, headH + 0.5, panelW, bodyH);
  };
  drawFrame(x0, "Baseline — fixed rotation");
  drawFrame(x1, "Optimized — by crop need");

  // rows
  ctx.font = '600 9px "Archivo Narrow", sans-serif';
  let y = headH;
  let lastCrop = "";
  let groupStart = y;
  const groups: { label: string; y0: number; y1: number }[] = [];

  for (const f of fields) {
    const label = CROP_ORDER.find(([k]) => k === f.crop)?.[1] ?? f.crop;
    if (label !== lastCrop) {
      if (lastCrop) groups.push({ label: lastCrop, y0: groupStart, y1: y });
      lastCrop = label;
      groupStart = y;
    }
    for (let t = 0; t < T; t++) {
      const b = f.base?.[t] ?? 0;
      const o = f.opt?.[t] ?? 0;
      if (b > 0) {
        ctx.fillStyle = INK;
        ctx.globalAlpha = 0.15 + 0.85 * Math.min(1, b / peak);
        ctx.fillRect(x0 + t * colW + 1, y, colW - 1.5, Math.max(rowH - 0.3, 0.8));
      }
      if (o > 0) {
        ctx.fillStyle = INK;
        ctx.globalAlpha = 0.15 + 0.85 * Math.min(1, o / peak);
        ctx.fillRect(x1 + t * colW + 1, y, colW - 1.5, Math.max(rowH - 0.3, 0.8));
      }
    }
    ctx.globalAlpha = 1;
    y += rowH;
  }
  if (lastCrop) groups.push({ label: lastCrop, y0: groupStart, y1: y });

  // group labels and separators
  for (const g of groups) {
    ctx.strokeStyle = RULE;
    ctx.beginPath();
    ctx.moveTo(0, g.y0 + 0.5);
    ctx.lineTo(W - svcW - gap, g.y0 + 0.5);
    ctx.stroke();
    ctx.fillStyle = "#57524a";
    ctx.font = '700 9.5px "Archivo Narrow", sans-serif';
    const mid = (g.y0 + g.y1) / 2;
    ctx.fillText(g.label, 2, Math.max(mid, g.y0 + 6));
    ctx.fillStyle = SILT;
    ctx.font = '400 9px "Archivo Narrow", sans-serif';
    ctx.fillText(
      `${Math.round((g.y1 - g.y0) / rowH)} fields`,
      2,
      Math.max(mid, g.y0 + 6) + 10
    );
  }

  // service column: baseline vs optimized per field.
  // The only place the accent appears, because it is the only improvement.
  const xs = x1 + panelW + gap;
  ctx.fillStyle = "#57524a";
  ctx.font = '700 10px "Archivo Narrow", sans-serif';
  ctx.fillText("Service", xs, 9);
  y = headH;
  for (const f of fields) {
    const sb = f.svcB ?? 0;
    const so = f.svcO ?? 0;
    ctx.fillStyle = INK;
    ctx.globalAlpha = 0.55;
    ctx.fillRect(xs, y, svcW * sb, Math.max(rowH - 0.3, 0.8));
    ctx.globalAlpha = 1;
    if (so > sb) {
      ctx.fillStyle = GAIN;
      ctx.fillRect(xs + svcW * sb, y, svcW * (so - sb), Math.max(rowH - 0.3, 0.8));
    }
    y += rowH;
  }
  ctx.strokeStyle = RULE;
  ctx.strokeRect(xs + 0.5, headH + 0.5, svcW, bodyH);

  // footer key
  ctx.font = '400 9.5px "Archivo Narrow", sans-serif';
  ctx.fillStyle = SILT;
  ctx.fillText(
    "Each row is one field. Each column is one decade. Darker marks are larger deliveries.",
    0,
    headH + bodyH + 14
  );
}

/** Single-field strip used in the side panels. */
export function drawFieldStrip(
  canvas: HTMLCanvasElement,
  f: Field,
  decades: string[]
) {
  const colW = 11;
  const T = decades.length;
  const W = T * colW + 2;
  const rowH = 15;
  const H = 84;
  const ctx = setupCanvas(canvas, W, H);
  ctx.fillStyle = COTTON;
  ctx.fillRect(0, 0, W, H);

  let peak = 1;
  for (let t = 0; t < T; t++)
    peak = Math.max(peak, f.demand[t], f.base?.[t] ?? 0, f.opt?.[t] ?? 0);

  const rows: [string, number[] | null][] = [
    ["Need", f.demand],
    ["Baseline", f.base],
    ["Optimized", f.opt],
  ];
  rows.forEach(([label, arr], i) => {
    const y = 16 + i * (rowH + 6);
    ctx.fillStyle = SILT;
    ctx.font = '700 9px "Archivo Narrow", sans-serif';
    ctx.fillText(label, 0, y - 6);
    for (let t = 0; t < T; t++) {
      const v = arr?.[t] ?? 0;
      if (v <= 0) continue;
      ctx.fillStyle = i === 0 ? SILT : INK;
      ctx.globalAlpha = 0.2 + 0.8 * Math.min(1, v / peak);
      ctx.fillRect(t * colW + 1, y, colW - 1.5, rowH - 4);
      ctx.globalAlpha = 1;
    }
    ctx.strokeStyle = RULE;
    ctx.strokeRect(0.5, y + 0.5, T * colW, rowH - 4);
  });

  ctx.fillStyle = SILT;
  ctx.font = '400 8.5px "Archivo Narrow", sans-serif';
  for (let t = 0; t < T; t++) {
    if (decades[t].endsWith("D1"))
      ctx.fillText(decades[t].slice(5, 7), t * colW + 1, H - 5);
  }
}
