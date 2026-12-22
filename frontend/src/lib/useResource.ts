import { useCallback, useEffect, useRef, useState } from 'react'

interface State<T> {
  key: string | null
  data?: T
  error?: Error
}

export interface Resource<T> {
  /** Données de la clé courante uniquement : jamais celles d'un autre fonds ou d'une autre période. */
  data: T | undefined
  /** Dernières données reçues, même périmées (utile pour paginer sans saut de page). */
  last: T | undefined
  error: Error | undefined
  loading: boolean
  reload: () => void
}

/** Charge une ressource ; abandonne la requête quand la clé change. `null` : rien à charger. */
export function useResource<T>(
  key: string | null,
  load: (signal: AbortSignal) => Promise<T>,
): Resource<T> {
  const [state, setState] = useState<State<T>>({ key: null })
  const [attempt, setAttempt] = useState(0)
  const loader = useRef(load)

  useEffect(() => {
    loader.current = load
  })

  useEffect(() => {
    if (key === null) return
    const controller = new AbortController()
    loader.current(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ key, data })
      },
      (error: unknown) => {
        if (controller.signal.aborted) return
        setState({ key, error: error instanceof Error ? error : new Error(String(error)) })
      },
    )
    return () => controller.abort()
  }, [key, attempt])

  const reload = useCallback(() => {
    setState((previous) => ({ key: null, data: previous.data }))
    setAttempt((value) => value + 1)
  }, [])

  const current = key !== null && state.key === key
  return {
    data: current ? state.data : undefined,
    last: state.data,
    error: current ? state.error : undefined,
    loading: key !== null && !current,
    reload,
  }
}
