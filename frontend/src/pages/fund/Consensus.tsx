import { api } from '../../api/client'
import { Money } from '../../components/Money'
import { Security } from '../../components/Security'
import { Empty, ErrorState, Loading } from '../../components/States'
import { TableScroll } from '../../components/TableScroll'
import { formatInteger, formatQuarter } from '../../lib/format'
import { useResource } from '../../lib/useResource'

export function Consensus({ period }: { period: string }) {
  const consensus = useResource(period, (signal) => api.consensus(period, signal))
  return (
    <section aria-labelledby="consensus-title">
      <h2 id="consensus-title">Consensus entre fonds, {formatQuarter(period)}</h2>
      <p className="lede">Titres les plus partagés par les fonds en base sur ce trimestre, tous fonds confondus.</p>
      {consensus.error ? (
        <ErrorState error={consensus.error} onRetry={consensus.reload} />
      ) : !consensus.data ? (
        <Loading />
      ) : consensus.data.items.length === 0 ? (
        <Empty title="Aucun titre commun pour ce trimestre." />
      ) : (
        <TableScroll label="Consensus entre fonds">
          <table className="securities">
            <thead>
              <tr>
                <th scope="col">Titre</th>
                <th scope="col" className="num">Fonds</th>
                <th scope="col" className="num">Valeur cumulée</th>
              </tr>
            </thead>
            <tbody>
              {consensus.data.items.slice(0, 15).map((item) => (
                <tr key={item.cusip}>
                  <th scope="row">
                    <Security {...item} />
                  </th>
                  <td className="num">{formatInteger(item.funds)}</td>
                  <td className="num">
                    <Money value={item.value} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      )}
    </section>
  )
}
