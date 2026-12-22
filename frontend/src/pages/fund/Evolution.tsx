import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { PeriodSummary } from '../../api/types'
import { ChartFigure, axisProps, tooltipProps } from '../../components/Chart'
import {
  formatCompactDollars,
  formatDecimal,
  formatExactDollars,
  formatPercent,
  formatQuarter,
} from '../../lib/format'

const axisLabel = (value: string) =>
  ({ value, angle: -90, position: 'insideLeft', style: { textAnchor: 'middle', fill: 'var(--ink-muted)', fontSize: 12 } }) as const

const quarterAxis = (
  <XAxis
    dataKey="period"
    {...axisProps}
    tickFormatter={formatQuarter}
    minTickGap={12}
    height={38}
    label={{ value: 'Trimestre', position: 'insideBottom', fill: 'var(--ink-muted)', fontSize: 12 }}
  />
)

const grid = <CartesianGrid vertical={false} stroke="var(--rule)" />

/** Évolution trimestrielle ; la période sélectionnée est mise en évidence. */
export function Evolution({ periods, selected }: { periods: PeriodSummary[]; selected: string }) {
  const first = periods[0]
  const last = periods[periods.length - 1]
  if (!first || !last) return null
  const span = `${plural(periods.length)} de ${formatQuarter(first.period)} à ${formatQuarter(last.period)}`
  const label = (period: unknown) => formatQuarter(String(period))
  const dot = { r: 3, strokeWidth: 0, fill: 'var(--series-1)' }

  return (
    <div className="evolution">
      <ChartFigure
        title="Valeur du portefeuille en actions"
        summary={`${span} : de ${formatCompactDollars(first.value)} à ${formatCompactDollars(last.value)}.`}
        table={{
          columns: ['Trimestre', 'Valeur', 'Lignes'],
          rows: periods.map((p) => [formatQuarter(p.period), formatExactDollars(p.value), String(p.positions)]),
        }}
      >
        <ResponsiveContainer>
          <BarChart data={periods} margin={{ top: 4, right: 4, bottom: 0, left: 8 }}>
            {grid}
            {quarterAxis}
            <YAxis {...axisProps} axisLine={false} width={84} tickFormatter={formatCompactDollars} label={axisLabel('Valeur ($)')} />
            <Tooltip
              {...tooltipProps}
              cursor={{ fill: 'var(--hover)' }}
              labelFormatter={label}
              formatter={(value) => [formatExactDollars(Number(value)), 'Valeur']}
            />
            <Bar dataKey="value" maxBarSize={36} radius={[3, 3, 0, 0]} isAnimationActive={false}>
              {periods.map((p) => (
                <Cell key={p.period} fill={p.period === selected ? 'var(--series-1)' : 'var(--series-1-soft)'} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </ChartFigure>

      <ChartFigure
        title="Poids des 10 premières lignes"
        summary={`${span} : de ${formatPercent(first.top10_weight)} à ${formatPercent(last.top10_weight)}.`}
        table={{
          columns: ['Trimestre', 'Top 10'],
          rows: periods.map((p) => [formatQuarter(p.period), formatPercent(p.top10_weight)]),
        }}
      >
        <ResponsiveContainer>
          <LineChart data={periods} margin={{ top: 4, right: 8, bottom: 0, left: 8 }}>
            {grid}
            {quarterAxis}
            <YAxis {...axisProps} axisLine={false} width={62} tickFormatter={(v: number) => formatPercent(v, { digits: Number.isInteger(Math.round(v * 1e6) / 1e4) ? 0 : 1 })} label={axisLabel('Poids (%)')} />
            <Tooltip {...tooltipProps} labelFormatter={label} formatter={(value) => [formatPercent(Number(value)), 'Top 10']} />
            <Line dataKey="top10_weight" stroke="var(--series-1)" strokeWidth={2} dot={dot} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </ChartFigure>

      <ChartFigure
        title="Concentration (indice HHI)"
        summary={`${span} : de ${formatDecimal(first.hhi, 3)} à ${formatDecimal(last.hhi, 3)}. Plus l'indice est proche de 1, plus le portefeuille est concentré.`}
        table={{
          columns: ['Trimestre', 'HHI'],
          rows: periods.map((p) => [formatQuarter(p.period), formatDecimal(p.hhi, 3)]),
        }}
      >
        <ResponsiveContainer>
          <LineChart data={periods} margin={{ top: 4, right: 8, bottom: 0, left: 8 }}>
            {grid}
            {quarterAxis}
            <YAxis {...axisProps} axisLine={false} width={62} tickFormatter={(v: number) => formatDecimal(v, 3)} label={axisLabel('HHI (0 à 1)')} />
            <Tooltip {...tooltipProps} labelFormatter={label} formatter={(value) => [formatDecimal(Number(value), 3), 'HHI']} />
            <Line dataKey="hhi" stroke="var(--series-1)" strokeWidth={2} dot={dot} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </ChartFigure>
    </div>
  )
}

function plural(count: number): string {
  return count > 1 ? `${count} trimestres` : '1 trimestre'
}
