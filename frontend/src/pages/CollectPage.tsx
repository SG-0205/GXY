import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { api, ApiError } from '../api/client'
import type { Job } from '../api/types'
import { ErrorState, Loading } from '../components/States'
import { RichText } from '../components/RichText'
import { useResource } from '../lib/useResource'
import { FundSearch } from './collect/FundSearch'
import { JobHistory, JobPanel } from './collect/Jobs'

export const POLL_MS = 1000

const isActive = (job: Job) => job.status === 'queued' || job.status === 'running'

export default function CollectPage() {
  const status = useResource('status', (signal) => api.status(signal))
  const funds = useResource('funds', (signal) => api.funds(signal))
  const jobs = useResource('jobs', (signal) => api.jobs(signal))

  const [selected, setSelected] = useState<string[]>([])
  const [limit, setLimit] = useState('8')
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<Error>()
  const [live, setLive] = useState<Job>()
  const [pollError, setPollError] = useState<Error>()
  const [viewed, setViewed] = useState<Job['id']>()
  const submitLock = useRef(false)

  // Reprise : un job déjà actif au chargement est suivi comme un job lancé ici.
  const resumed = jobs.data?.find(isActive)
  const current = live ?? resumed
  const activeId = current && isActive(current) ? current.id : null

  const refresh = useRef(() => {})
  useEffect(() => {
    refresh.current = () => {
      funds.reload()
      jobs.reload()
      status.reload()
    }
  })

  useEffect(() => {
    if (activeId === null) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const job = await api.job(activeId, controller.signal)
        if (controller.signal.aborted) return
        setLive(job)
        setPollError(undefined)
        if (!isActive(job)) {
          refresh.current()
          return
        }
      } catch (error) {
        if (controller.signal.aborted) return
        setPollError(error as Error)
        // Job disparu (base réinitialisée) : inutile d'insister.
        if (error instanceof ApiError && error.status === 404) {
          setLive(undefined)
          refresh.current()
          return
        }
      }
      timer = setTimeout(poll, POLL_MS)
    }
    timer = setTimeout(poll, POLL_MS)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [activeId])

  const contactMissing = status.data?.sec_contact_configured === false
  const parsedLimit = limit.trim() === '' ? null : Number(limit)
  const limitValid = parsedLimit === null || (Number.isInteger(parsedLimit) && parsedLimit >= 1)
  const canSubmit =
    status.data?.sec_contact_configured === true && selected.length > 0 && limitValid && !submitting && activeId === null

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!canSubmit || submitLock.current) return
    submitLock.current = true
    setSubmitting(true)
    setSubmitError(undefined)
    try {
      const job = await api.createJob(selected, parsedLimit)
      setLive(job)
      setViewed(undefined)
      if (isActive(job)) jobs.reload()
      else refresh.current()
    } catch (error) {
      setSubmitError(error as Error)
      // 409 : un autre job tourne déjà, on le retrouve pour le suivre.
      setLive(undefined)
      jobs.reload()
    } finally {
      submitLock.current = false
      setSubmitting(false)
    }
  }

  const toggle = useCallback((cik: string) => {
    setSelected((list) => (list.includes(cik) ? list.filter((c) => c !== cik) : [...list, cik]))
  }, [])

  const names = new Map((funds.data ?? funds.last ?? []).map((fund) => [fund.cik, fund.name]))
  const fundList = funds.data ?? funds.last
  const history = jobs.data ?? jobs.last
  const shown =
    viewed === undefined
      ? (current ?? history?.[0])
      : viewed === current?.id
        ? current
        : history?.find((job) => job.id === viewed)

  return (
    <>
      <header className="page-head">
        <h1>Collecte</h1>
        <p className="subtitle">Rapports 13F-HR récupérés sur EDGAR et stockés en local.</p>
      </header>

      {status.error && <ErrorState error={status.error} onRetry={status.reload} />}
      {contactMissing && (
        <div className="notice" role="alert">
          <p>
            <strong>Contact SEC non configuré : la collecte est désactivée.</strong>
          </p>
          <p>
            <RichText text={'La SEC exige une adresse de contact avec chaque requête. Arrêtez le serveur, puis relancez-le avec la variable `GXY_SEC_CONTACT` :'} />
          </p>
          <pre>GXY_SEC_CONTACT="votre-nom votre-adresse@exemple.org" uv run gxy serve</pre>
          <p>
            <RichText text={'Sans accès à EDGAR, `uv run gxy demo` charge un échantillon hors ligne.'} />
          </p>
        </div>
      )}

      <div className="collect">
        <div>
          <form onSubmit={submit}>
            <fieldset>
              <legend>Fonds à collecter</legend>
              {funds.error ? (
                <ErrorState error={funds.error} onRetry={funds.reload} />
              ) : !fundList ? (
                <Loading />
              ) : fundList.length === 0 ? (
                <p className="hint">Aucun fonds suivi : ajoutez-en un ci-dessous.</p>
              ) : (
                <>
                  <p className="select-actions">
                    <button type="button" className="link" onClick={() => setSelected(fundList.map((f) => f.cik))}>
                      Tout cocher
                    </button>
                    <button type="button" className="link" onClick={() => setSelected([])}>
                      Tout décocher
                    </button>
                  </p>
                  <ul className="choices">
                    {fundList.map((fund) => (
                      <li key={fund.cik}>
                        <label className="check">
                          <input type="checkbox" checked={selected.includes(fund.cik)} onChange={() => toggle(fund.cik)} />
                          <span>{fund.name}</span>
                          <span className="choice-meta">
                            {fund.filings > 0 ? `${fund.filings} rapport${fund.filings > 1 ? 's' : ''}` : 'vide'}
                          </span>
                        </label>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </fieldset>
            <label className="field">
              <span>Nombre de rapports par fonds (les plus récents)</span>
              <input
                type="number"
                min={1}
                step={1}
                inputMode="numeric"
                value={limit}
                aria-invalid={!limitValid}
                aria-describedby="limit-hint"
                onChange={(event) => setLimit(event.target.value)}
              />
              <span className="hint" id="limit-hint">
                {limitValid ? 'Laissez vide pour tout collecter.' : 'Saisissez un entier supérieur ou égal à 1.'}
              </span>
            </label>
            <button type="submit" className="primary" disabled={!canSubmit}>
              {submitting ? 'Lancement…' : activeId !== null ? 'Collecte en cours…' : 'Lancer la collecte'}
            </button>
            {submitError && <ErrorState error={submitError} />}
          </form>

          <FundSearch
            tracked={names}
            onAdded={(cik) => {
              funds.reload()
              status.reload()
              setSelected((list) => (list.includes(cik) ? list : [...list, cik]))
            }}
          />
        </div>

        <div>
          {jobs.error && <ErrorState error={jobs.error} onRetry={jobs.reload} />}
          {pollError && activeId !== null && <ErrorState error={pollError} />}
          {!history && !shown && !jobs.error ? <Loading /> : <JobPanel job={shown} names={names} />}
          <JobHistory jobs={history ?? []} current={current} viewed={shown?.id} names={names} onView={setViewed} />
        </div>
      </div>
    </>
  )
}
