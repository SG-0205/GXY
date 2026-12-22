import { useState } from 'react'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { IndexRequest, IndexResult, Stats } from '../../api/types'
import { ChartFigure, axisProps, tooltipProps } from '../../components/Chart'
import { Empty } from '../../components/States'
import { TableScroll } from '../../components/TableScroll'
import { Warnings } from '../../components/Warnings'
import { formatDate, formatDecimal, formatMonth, formatPercent, plural } from '../../lib/format'

const LOW_COVERAGE = 0.9

const STAT_ROWS: { key: keyof Stats; label: string; signed: boolean }[] = [
  { key: 'total_return', label: 'Rendement total', signed: true },
  { key: 'annualized', label: 'Rendement annualisé', signed: true },
  { key: 'volatility', label: 'Volatilité', signed: false },
  { key: 'max_drawdown', label: 'Perte maximale (drawdown)', signed: true },
]

export function IndexReport({ request, result, names }: { request: IndexRequest; result: IndexResult; names: Map<string, string> }) {
  const { series, stats, benchmark_stats: benchmark, rebalances, warnings } = result
  const hasBenchmark = series.some((point) => point.benchmark !== null)
  const coverages = rebalances.map((r) => r.coverage)
  const lowest = coverages.length ? Math.min(...coverages) : null
  const average = coverages.length ? coverages.reduce((a, b) => a + b, 0) / coverages.length : null
  const first = series[0]
  const last = series[series.length - 1]

  return (
    <section aria-labelledby="result-title" className="report">
      <h2 id="result-title">Résultat</h2>
      <p className="lede">
        {request.ciks.map((cik) => names.get(cik) ?? cik).join(' + ')} · top {request.top_n} ·{' '}
        {request.weighting === 'value' ? 'pondéré par valeur' : 'équipondéré'}
        {request.start ? ` · depuis le ${formatDate(request.start)}` : ''}
      </p>

      {lowest !== null && (
        <p className={lowest < LOW_COVERAGE ? 'notice' : 'coverage'}>
          {lowest < LOW_COVERAGE && <span aria-hidden="true">▲ </span>}
          <strong>Couverture : {formatPercent(average)} en moyenne, {formatPercent(lowest)} au minimum.</strong>{' '}
          {lowest < 1
            ? 'Les titres sans ticker ou sans cours sont exclus et les poids renormalisés.'
            : 'Tous les titres retenus ont un cours.'}
        </p>
      )}
      <Warnings title="Avertissements" warnings={warnings} />

      {!first || !last ? (
        <Empty title="Aucune série calculable avec ces paramètres." />
      ) : (
        <>
          <TableScroll label="Statistiques">
            <table className="stats">
              <thead>
                <tr>
                  <th scope="col">
                    <span className="sr-only">Mesure</span>
                  </th>
                  <th scope="col" className="num">Indice</th>
                  <th scope="col" className="num">SPY</th>
                </tr>
              </thead>
              <tbody>
                {STAT_ROWS.map(({ key, label, signed }) => (
                  <tr key={key}>
                    <th scope="row">{label}</th>
                    <td className="num">{formatPercent(stats[key], { signed })}</td>
                    <td className="num">{formatPercent(benchmark?.[key], { signed })}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
          {!benchmark && <p className="hint">Comparaison SPY indisponible pour ce calcul.</p>}

          <ChartFigure
            title="Évolution, base 100"
            height={320}
            summary={`Du ${formatDate(first.date)} au ${formatDate(last.date)}, l'indice passe de ${formatDecimal(first.index, 1)} à ${formatDecimal(last.index, 1)}${
              last.benchmark !== null ? `, le SPY termine à ${formatDecimal(last.benchmark, 1)}` : ''
            }.`}
            legend={[
              { label: 'Indice (trait plein)', color: 'var(--series-1)' },
              ...(hasBenchmark ? [{ label: 'SPY (tirets)', color: 'var(--series-2)', dashed: true }] : []),
            ]}
            table={{
              columns: ['Date', 'Indice', 'SPY'],
              rows: monthEnds(series).map((p) => [formatDate(p.date), formatDecimal(p.index, 1), formatDecimal(p.benchmark, 1)]),
            }}
          >
            <ResponsiveContainer>
              <LineChart data={series} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}>
                <CartesianGrid vertical={false} stroke="var(--rule)" />
                <XAxis
                  dataKey="date"
                  {...axisProps}
                  tickFormatter={formatMonth}
                  minTickGap={28}
                  height={38}
                  label={{ value: 'Date', position: 'insideBottom', fill: 'var(--ink-muted)', fontSize: 12 }}
                />
                <YAxis
                  {...axisProps}
                  axisLine={false}
                  width={56}
                  domain={['auto', 'auto']}
                  tickFormatter={(v: number) => formatDecimal(v, 0)}
                  label={{ value: 'Base 100', angle: -90, position: 'insideLeft', fill: 'var(--ink-muted)', fontSize: 12 }}
                />
                <ReferenceLine y={100} stroke="var(--axis)" strokeDasharray="2 3" />
                <Tooltip
                  {...tooltipProps}
                  labelFormatter={(date) => formatDate(String(date))}
                  formatter={(value, name) => [formatDecimal(Number(value), 1), name]}
                />
                <Line name="Indice" dataKey="index" stroke="var(--series-1)" strokeWidth={2} dot={false} isAnimationActive={false} />
                {hasBenchmark && (
                  <Line name="SPY" dataKey="benchmark" stroke="var(--series-2)" strokeWidth={2} strokeDasharray="6 4" dot={false} isAnimationActive={false} />
                )}
              </LineChart>
            </ResponsiveContainer>
          </ChartFigure>
        </>
      )}
      {rebalances.length > 0 && <Composition rebalances={rebalances} />}
    </section>
  )
}

/** La table de données ne garde que le premier point et le dernier de chaque mois. */
function monthEnds<T extends { date: string }>(series: T[]): T[] {
  return series.filter((point, i) => i === 0 || point.date.slice(0, 7) !== series[i + 1]?.date.slice(0, 7))
}

function Composition({ rebalances }: { rebalances: IndexResult['rebalances'] }) {
  const [index, setIndex] = useState(rebalances.length - 1)
  const selected = rebalances[index] ?? rebalances[rebalances.length - 1]
  if (!selected) return null
  return (
    <>
      <h2>Composition par rééquilibrage</h2>
      <label className="field field-narrow">
        <span>Rééquilibrage</span>
        <select value={index} onChange={(event) => setIndex(Number(event.target.value))}>
          {rebalances.map((rebalance, i) => (
            <option key={rebalance.date} value={i}>
              {formatDate(rebalance.date)} · couverture {formatPercent(rebalance.coverage)}
            </option>
          ))}
        </select>
      </label>
      <p className={selected.coverage < LOW_COVERAGE ? 'notice' : 'coverage'}>
        {selected.coverage < LOW_COVERAGE && <span aria-hidden="true">▲ </span>}
        Couverture au {formatDate(selected.date)} : <strong>{formatPercent(selected.coverage)}</strong> ·{' '}
        {plural(selected.constituents.length, 'titre')}
      </p>
      <TableScroll label="Composition">
        <table className="securities">
          <thead>
            <tr>
              <th scope="col">Titre</th>
              <th scope="col" className="num">Poids</th>
            </tr>
          </thead>
          <tbody>
            {selected.constituents.map((item) => (
              <tr key={item.ticker}>
                <th scope="row">
                  <span className="security">
                    <span className="ticker">{item.ticker}</span>
                    <span className="security-name">{item.name}</span>
                  </span>
                </th>
                <td className="num">
                  {formatPercent(item.weight, { digits: 2 })}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
    </>
  )
}
