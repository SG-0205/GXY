import { useId, type ReactNode } from 'react'
import { TableScroll } from './TableScroll'

export interface DataTable {
  columns: string[]
  rows: string[][]
}

export interface LegendEntry {
  label: string
  color: string
  dashed?: boolean
}

export const axisProps = {
  stroke: 'var(--axis)',
  tick: { fill: 'var(--ink-muted)', fontSize: 12 },
  tickLine: false,
} as const

export const tooltipProps = {
  contentStyle: {
    background: 'var(--surface-raised)',
    border: '1px solid var(--rule-strong)',
    borderRadius: 4,
    fontSize: 13,
    fontVariantNumeric: 'tabular-nums',
  },
  labelStyle: { color: 'var(--ink)', fontWeight: 600 },
  itemStyle: { color: 'var(--ink)', padding: 0 },
} as const

/** Graphique avec titre, légende, résumé pour lecteur d'écran et tableau des données. */
export function ChartFigure({
  title,
  summary,
  table,
  legend,
  height = 220,
  children,
}: {
  title: string
  summary: string
  table: DataTable
  legend?: LegendEntry[]
  height?: number
  children: ReactNode
}) {
  const id = useId()
  return (
    <figure className="chart" aria-labelledby={id}>
      <figcaption id={id}>{title}</figcaption>
      {legend && (
        <ul className="legend">
          {legend.map((entry) => (
            <li key={entry.label}>
              <svg width="24" height="8" aria-hidden="true">
                <line x1="0" y1="4" x2="24" y2="4" stroke={entry.color} strokeWidth="2.5" strokeDasharray={entry.dashed ? '5 3' : undefined} />
              </svg>
              {entry.label}
            </li>
          ))}
        </ul>
      )}
      <p className="sr-only">{summary}</p>
      <div className="chart-plot" style={{ height }}>
        {children}
      </div>
      <details className="chart-data">
        <summary>Données du graphique</summary>
        <TableScroll label={`Données : ${title}`}>
          <table>
            <thead>
              <tr>
                {table.columns.map((column) => (
                  <th key={column} scope="col">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.map((row, index) => (
                <tr key={index}>
                  {row.map((cell, column) =>
                    column === 0 ? (
                      <th key={column} scope="row">
                        {cell}
                      </th>
                    ) : (
                      <td key={column} className="num">
                        {cell}
                      </td>
                    ),
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      </details>
    </figure>
  )
}
