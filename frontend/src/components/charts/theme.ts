/** Chart colours: brand series colours are fixed; axes and grid follow the theme via CSS variables. */
export const CHART = {
  teal: "#55BEC5",
  orange: "#F4773D",
  lavender: "#C4A7F5",
  navy: "#193B5A",
  cyan: "#BCEEF0",
  grid: "var(--border)",
  axis: "var(--muted-foreground)",
  // navy disappears on the dark background: use a light series colour in dark mode
  primaryLine: "var(--chart-primary)",
} as const;

export const axisProps = {
  stroke: CHART.axis,
  tick: { fill: CHART.axis, fontSize: 12 },
  tickLine: false,
  axisLine: { stroke: CHART.grid },
} as const;

export const tooltipStyle = {
  contentStyle: {
    background: "var(--surface)",
    border: "1px solid var(--border)",
    borderRadius: 12,
    color: "var(--foreground)",
    fontSize: 12,
  },
  labelStyle: { color: "var(--foreground)", fontWeight: 600 },
  itemStyle: { color: "var(--foreground)" },
} as const;

/** Typed Recharts tooltip formatter: values arrive as ValueType | undefined in Recharts 3. */
export function tip(format: (v: number) => string, label?: string) {
  return (value: unknown, name: unknown): [string, string] => [format(Number(value)), label ?? String(name)];
}
