import { useEffect, useState } from 'react'
import { api } from '../../api/client'
import { Empty, ErrorState, Loading } from '../../components/States'
import { useResource } from '../../lib/useResource'

const DEBOUNCE_MS = 300

/** Recherche dans l'annuaire des CIK : propose des candidats, n'en choisit jamais un seul. */
export function FundSearch({ tracked, onAdded }: { tracked: Map<string, string>; onAdded: (cik: string) => void }) {
  const [text, setText] = useState('')
  const [term, setTerm] = useState('')
  const [adding, setAdding] = useState<string>()
  const [addError, setAddError] = useState<Error>()

  useEffect(() => {
    const timer = setTimeout(() => setTerm(text.trim()), DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [text])

  const search = useResource(term.length >= 2 ? term : null, (signal) => api.searchFunds(term, signal))

  const add = async (cik: string) => {
    setAdding(cik)
    setAddError(undefined)
    try {
      await api.addFund(cik)
      onAdded(cik)
    } catch (error) {
      setAddError(error as Error)
    } finally {
      setAdding(undefined)
    }
  }

  return (
    <section aria-labelledby="search-title" className="search">
      <h2 id="search-title">Ajouter un fonds</h2>
      <label className="field">
        <span>Nom du gestionnaire (2 caractères minimum)</span>
        <input type="search" value={text} autoComplete="off" onChange={(event) => setText(event.target.value)} />
      </label>
      {addError && <ErrorState error={addError} />}
      <div aria-live="polite">
        {search.loading && <Loading label="Recherche…" />}
        {search.error && <ErrorState error={search.error} onRetry={search.reload} />}
        {search.data?.length === 0 && <Empty title="Aucun résultat." />}
        {search.data && search.data.length > 0 && (
          <ul className="results">
            {search.data.map((result) => (
              <li key={result.cik}>
                <span>
                  {result.name}
                  <span className="cusip">CIK {result.cik}</span>
                </span>
                {tracked.has(result.cik) ? (
                  <span className="hint">Déjà suivi</span>
                ) : (
                  <button type="button" disabled={adding !== undefined} onClick={() => add(result.cik)} aria-label={`Ajouter ${result.name}`}>
                    {adding === result.cik ? 'Ajout…' : 'Ajouter'}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}
