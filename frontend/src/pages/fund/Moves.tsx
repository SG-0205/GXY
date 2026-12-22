import { useMemo, useState } from 'react'
import { api } from '../../api/client'
import type { Move, MoveKind } from '../../api/types'
import { Money } from '../../components/Money'
import { Security } from '../../components/Security'
import { Empty, ErrorState, Loading } from '../../components/States'
import { TableScroll } from '../../components/TableScroll'
import { formatDate, formatInteger, formatPercent, formatQuarter, plural } from '../../lib/format'
import { MOVE_KINDS, moveKind } from '../../lib/moves'
import { useResource } from '../../lib/useResource'

const STEP = 25

const change = (move: Move) => Math.abs((move.value_after ?? 0) - (move.value_before ?? 0))

function shareChange(move: Move): string | null {
  if (move.kind !== 'ADD' && move.kind !== 'REDUCE') return null
  if (!move.shares_before || move.shares_after === null) return null
  return formatPercent(move.shares_after / move.shares_before - 1, { signed: true })
}

/** Mouvements d'un trimestre. Monté avec une clé fonds + période. */
export function Moves({ cik, period }: { cik: string; period: string }) {
  const moves = useResource(`${cik}|${period}`, (signal) => api.moves(cik, period, signal))
  const [kind, setKind] = useState<MoveKind | null>(null)
  const [text, setText] = useState('')
  const [limit, setLimit] = useState(STEP)

  const items = moves.data?.items
  const sorted = useMemo(() => [...(items ?? [])].sort((a, b) => change(b) - change(a)), [items])
  const needle = text.trim().toLocaleLowerCase('fr')
  const filtered = sorted.filter(
    (move) =>
      (kind === null || move.kind === kind) &&
      (needle === '' || `${move.ticker ?? ''} ${move.name} ${move.cusip}`.toLocaleLowerCase('fr').includes(needle)),
  )

  const select = (next: MoveKind | null) => {
    setKind(next)
    setLimit(STEP)
  }

  const data = moves.data
  return (
    <section aria-labelledby="moves-title">
      <h2 id="moves-title">Mouvements</h2>
      {moves.error ? (
        <ErrorState error={moves.error} onRetry={moves.reload} />
      ) : !data ? (
        <Loading />
      ) : data.previous_period === null ? (
        <Empty title="Pas de trimestre antérieur en base : aucun mouvement à comparer.">
          <p>Une collecte avec davantage de rapports permettra la comparaison.</p>
        </Empty>
      ) : (
        <>
          <p className="lede">
            Comparaison de {formatQuarter(data.period)} avec {formatQuarter(data.previous_period)} (
            {formatDate(data.previous_period)}), d'après le nombre d'actions.
          </p>
          {sorted.some((move) => move.kind === 'SPLIT') && (
            <p className="hint">
              « Division probable » est déduit d'après le nombre d'actions et le prix implicite : cette
              heuristique peut se tromper.
            </p>
          )}
          {data.gap && (
            <p className="notice">
              <strong>Trimestre manquant.</strong> Il manque au moins un rapport entre ces deux dates :
              les mouvements ci-dessous cumulent plusieurs trimestres.
            </p>
          )}
          <div className="filters">
            <div className="chips" role="group" aria-label="Filtrer par type de mouvement">
              <button type="button" aria-pressed={kind === null} onClick={() => select(null)}>
                Tous <span className="count">{formatInteger(sorted.length)}</span>
              </button>
              {(Object.keys(MOVE_KINDS) as MoveKind[]).map((key) => (
                <button key={key} type="button" aria-pressed={kind === key} onClick={() => select(key)}>
                  <span aria-hidden="true">{MOVE_KINDS[key].symbol}</span> {MOVE_KINDS[key].label}{' '}
                  <span className="count">{formatInteger(sorted.filter((m) => m.kind === key).length)}</span>
                </button>
              ))}
            </div>
            <label className="field field-inline">
              <span>Titre</span>
              <input
                type="search"
                value={text}
                placeholder="Ticker, nom ou CUSIP"
                onChange={(event) => {
                  setText(event.target.value)
                  setLimit(STEP)
                }}
              />
            </label>
          </div>
          <p className="sr-only" role="status">
            {plural(filtered.length, 'mouvement affiché', 'mouvements affichés')}
          </p>
          {filtered.length === 0 ? (
            <Empty title="Aucun mouvement ne correspond à ce filtre." />
          ) : (
            <TableScroll label="Mouvements">
              <table className="securities">
                <thead>
                  <tr>
                    <th scope="col">Titre</th>
                    <th scope="col">Mouvement</th>
                    <th scope="col" className="num optional">Actions avant</th>
                    <th scope="col" className="num optional">Actions après</th>
                    <th scope="col" className="num optional">Valeur avant</th>
                    <th scope="col" className="num">Valeur après</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.slice(0, limit).map((move) => {
                    const meta = moveKind(move.kind)
                    return (
                      <tr key={move.cusip}>
                        <th scope="row">
                          <Security {...move} />
                        </th>
                        <td>
                          <span className={`move move-${meta.tone}`}>
                            <span aria-hidden="true">{meta.symbol}</span> {meta.label}
                          </span>
                          <span className="move-change">{shareChange(move)}</span>
                        </td>
                        <td className="num optional">{formatInteger(move.shares_before)}</td>
                        <td className="num optional">{formatInteger(move.shares_after)}</td>
                        <td className="num optional">
                          <Money value={move.value_before} />
                        </td>
                        <td className="num">
                          <Money value={move.value_after} />
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </TableScroll>
          )}
          {filtered.length > limit && (
            <p className="pager">
              <button type="button" onClick={() => setLimit(limit + STEP * 4)}>
                Afficher plus
              </button>
              <span>
                {formatInteger(limit)} sur {formatInteger(filtered.length)}, par variation de valeur décroissante
              </span>
            </p>
          )}
        </>
      )}
    </section>
  )
}
