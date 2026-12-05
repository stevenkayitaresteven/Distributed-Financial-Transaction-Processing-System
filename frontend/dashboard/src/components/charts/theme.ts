/**
 * Chart colors as values (SVG attributes cannot read Tailwind classes). Keep in
 * step with the @theme tokens in index.css. The categorical order is fixed and
 * validated as a set on the card surface; status colors are reserved for
 * series that *mean* good / bad (completed vs declined, up vs down).
 */
export const CHART = {
  surface: "#111b2e",
  grid: "#1e2a40",
  axis: "#2b3a55",
  ink: "#e6edf7",
  ink2: "#94a3b8",
  ink3: "#7c8aa0",
  cursor: "rgba(148, 163, 184, 0.08)",
  series: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
  status: { good: "#0aac23", warn: "#fbb315", serious: "#f18a59", critical: "#dc3c3d" },
  deEmphasis: "#3a4a66",
} as const;

export const SERIES = CHART.series;

/** Recessive axes: hairline, secondary ink ticks, no tick marks. */
export const axisProps = {
  stroke: CHART.axis,
  tick: { fill: CHART.ink3, fontSize: 11 },
  tickLine: false,
  axisLine: { stroke: CHART.axis },
} as const;

export const gridProps = {
  stroke: CHART.grid,
  strokeDasharray: undefined,
  vertical: false,
} as const;

/** Bars: <= 24px, 4px rounded data-end, square at the baseline. */
export const BAR_MAX = 24;
export const BAR_RADIUS: [number, number, number, number] = [4, 4, 0, 0];
export const BAR_RADIUS_H: [number, number, number, number] = [0, 4, 4, 0];
