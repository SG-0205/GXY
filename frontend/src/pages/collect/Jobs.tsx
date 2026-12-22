import { useEffect, useRef } from 'react'
import type { Job, JobStatus } from '../../api/types'
import { Empty } from '../../components/States'
import { TableScroll } from '../../components/TableScroll'
import { formatDateTime, formatInteger } from '../../lib/format'

const STATUS: Record<JobStatus, { label: string; symbol: string }> = {
  queued: { label: 'En attente', symbol: '…' },
  running: { label: 'En cours', symbol: '▶' },
  done: { label: 'Terminée', symbol: '✓' },
  error: { label: 'Échec', symbol: '×' },
}

function JobBadge({ status }: { status: JobStatus }) {
  return (
    <span className={`badge badge-${status}`}>
      <span aria-hidden="true">{STATUS[status].symbol}</span> {STATUS[status].label}
    </span>
  )
}

const PROBLEM = /erreur|échec|avertissement|ignoré|refusé|impossible|interrompu/i

const fundNames = (job: Job, names: Map<string, string>) =>
  job.ciks.map((cik) => names.get(cik) ?? `CIK ${cik}`).join(', ')

/** Progression et journal du job affiché. */
export function JobPanel({ job, names }: { job: Job | undefined; names: Map<string, string> }) {
  const log = useRef<HTMLOListElement>(null)
  const length = job?.log.length

  useEffect(() => {
    const element = log.current
    if (element) element.scrollTop = element.scrollHeight
  }, [length, job?.id])

  const problems = job?.log.filter((line) => PROBLEM.test(line)).length ?? 0

  return (
    <section aria-labelledby="job-title" className="job">
      <h2 id="job-title">Journal</h2>
      {!job ? (
        <Empty title="Aucune collecte pour l'instant.">
          <p>Cochez des fonds puis lancez la collecte : la progression s'affichera ici.</p>
        </Empty>
      ) : (
        <>
          <p className="job-head">
            <JobBadge status={job.status} /> <span>{fundNames(job, names)}</span>
          </p>
          <progress
            aria-label="Progression de la collecte"
            max={job.total || 1}
            value={job.total ? job.done : job.status === 'done' ? 1 : job.status === 'error' ? 0 : undefined}
          />
          <p className="job-message" role="status" aria-live="polite">
            {job.total > 0 && (
              <strong>
                {formatInteger(job.done)} / {formatInteger(job.total)}{' '}
              </strong>
            )}
            {job.status !== 'error' && job.message}
          </p>
          {job.status === 'error' && (
            <p className="notice notice-error" role="alert">
              <strong>{job.message}</strong>
            </p>
          )}
          {problems > 0 && (
            <p className="hint">
              <span aria-hidden="true">▲ </span>
              {problems} ligne{problems > 1 ? 's' : ''} du journal à vérifier (repérée{problems > 1 ? 's' : ''} par ▲).
            </p>
          )}
          {job.log.length > 0 && (
            <ol className="log" ref={log} role="log" aria-label="Journal de collecte" aria-live="off" tabIndex={0}>
              {job.log.map((line, index) => (
                <li key={index} className={PROBLEM.test(line) ? 'log-problem' : undefined}>
                  {PROBLEM.test(line) && <span aria-label="À vérifier :">▲ </span>}
                  {line}
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  )
}

export function JobHistory({
  jobs,
  current,
  viewed,
  names,
  onView,
}: {
  jobs: Job[]
  current: Job | undefined
  viewed: Job['id'] | undefined
  names: Map<string, string>
  onView: (id: Job['id']) => void
}) {
  if (jobs.length === 0) return null
  return (
    <section aria-labelledby="history-title">
      <h2 id="history-title">Historique</h2>
      <TableScroll label="Historique des collectes">
        <table className="history">
          <thead>
            <tr>
              <th scope="col">Lancée le</th>
              <th scope="col">État</th>
              <th scope="col">Fonds</th>
              <th scope="col" className="num optional">Rapports</th>
              <th scope="col">
                <span className="sr-only">Journal</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {jobs.map((entry) => {
              const job = current?.id === entry.id ? current : entry
              return (
                <tr key={job.id} className={job.id === viewed ? 'selected' : undefined}>
                  <td>{formatDateTime(job.created_at)}</td>
                  <td className="nowrap">
                    <JobBadge status={job.status} />
                  </td>
                  <td className="truncate" title={fundNames(job, names)}>
                    {fundNames(job, names)}
                  </td>
                  <td className="num optional">
                    {formatInteger(job.done)} / {formatInteger(job.total)}
                  </td>
                  <td>
                    <button type="button" className="link" aria-pressed={job.id === viewed} onClick={() => onView(job.id)}>
                      Voir
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </TableScroll>
    </section>
  )
}
