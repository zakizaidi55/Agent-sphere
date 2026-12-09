import type { SeriesPoint } from '@/types/workspace'

/** Dependency-free bar chart over real series points (one bar per period, summed over sources). */
export function UsageChart({ points, label, formatValue }: {
  points: SeriesPoint[]
  label: string
  formatValue?: (n: number) => string
}) {
  const byDay = new Map<string, number>()
  for (const p of points) byDay.set(p.periodStart, (byDay.get(p.periodStart) ?? 0) + p.quantity)
  const rows = [...byDay.entries()].sort(([a], [b]) => a.localeCompare(b))
  if (rows.length === 0) {
    return <p data-testid="chart-empty" className="rounded border border-dashed p-6 text-center text-xs text-muted-foreground">No usage recorded in this period.</p>
  }
  const max = Math.max(...rows.map(([, v]) => v), 1)
  const fmt = formatValue ?? ((n: number) => Math.round(n).toLocaleString())
  const w = 12, gap = 4, h = 100
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${rows.length * (w + gap)} ${h + 14}`} className="h-40 w-full">
      {rows.map(([day, v], i) => {
        const bh = Math.max((v / max) * h, v > 0 ? 2 : 0)
        return (
          <g key={day}>
            <title>{`${day}: ${fmt(v)}`}</title>
            <rect x={i * (w + gap)} y={h - bh} width={w} height={bh} rx={2} className="fill-primary/70" />
          </g>
        )
      })}
      <text x={0} y={h + 11} className="fill-muted-foreground text-[6px]">{rows[0][0]}</text>
      <text x={rows.length * (w + gap)} y={h + 11} textAnchor="end" className="fill-muted-foreground text-[6px]">{rows[rows.length - 1][0]}</text>
    </svg>
  )
}
