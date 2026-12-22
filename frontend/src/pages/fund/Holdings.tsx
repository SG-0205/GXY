import { useState } from 'react'
import { api } from '../../api/client'
import { Money } from '../../components/Money'
import { Security } from '../../components/Security'
import { Empty, ErrorState, Loading } from '../../components/States'
import { TableScroll } from '../../components/TableScroll'
import { formatInteger, formatPercent } from '../../lib/format'
import { useResource } from '../../lib/useResource'

const PAGE_SIZE = 25

/** Positions paginées côté serveur. Monté avec une clé fonds + période. */
export function Holdings({ cik, period }: { cik: string; period: string }) {
  const [offset, setOffset] = useState(0)
  const page = useResource(`${cik}|${period}|${offset}`, (signal) =>
    api.holdings(cik, period, PAGE_SIZE, offset, signal),
  )
  const shown = page.data ?? page.last
  const total = shown?.total ?? 0

  return (
    <section aria-labelledby="holdings-title">
      <h2 id="holdings-title">Positions</h2>
      {page.error ? (
        <ErrorState error={page.error} onRetry={page.reload} />
      ) : !shown ? (
        <Loading />
      ) : shown.items.length === 0 ? (
        <Empty title="Aucune position en actions pour ce trimestre." />
      ) : (
        <>
          <div className={page.loading ? 'stale' : undefined} aria-busy={page.loading}>
            <TableScroll label="Positions">
              <table className="securities">
                <thead>
                  <tr>
                    <th scope="col">Titre</th>
                    <th scope="col" className="num optional">Actions</th>
                    <th scope="col" className="num">Valeur</th>
                    <th scope="col" className="num">Poids</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.items.map((item) => (
                    <tr key={item.cusip}>
                      <th scope="row">
                        <Security {...item} />
                      </th>
                      <td className="num optional">{formatInteger(item.shares)}</td>
                      <td className="num">
                        <Money value={item.value} />
                      </td>
                      <td className="num">
                        {formatPercent(item.weight, { digits: 2 })}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableScroll>
          </div>
          <nav className="pager" aria-label="Pages des positions">
            <button type="button" disabled={offset === 0 || page.loading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
              ← Précédentes
            </button>
            <span aria-live="polite">
              {formatInteger(offset + 1)}–{formatInteger(Math.min(offset + PAGE_SIZE, total))} sur {formatInteger(total)}
            </span>
            <button type="button" disabled={offset + PAGE_SIZE >= total || page.loading} onClick={() => setOffset(offset + PAGE_SIZE)}>
              Suivantes →
            </button>
          </nav>
        </>
      )}
    </section>
  )
}
