import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { RichText } from './RichText'

export function Loading({ label = 'Chargement…' }: { label?: string }) {
  return (
    <p className="state state-loading" role="status">
      <span className="spinner" aria-hidden="true" />
      {label}
    </p>
  )
}

export function ErrorState({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  return (
    <div className="state state-error" role="alert">
      <p>
        <RichText text={error.message} />
      </p>
      {onRetry && (
        <button type="button" onClick={onRetry}>
          Réessayer
        </button>
      )}
    </div>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state state-empty">
      <p className="state-title">{title}</p>
      {children}
    </div>
  )
}

export function HowToGetData() {
  return (
    <p>
      <Link to="/collecte">Lancez une collecte</Link> depuis EDGAR, ou chargez l'échantillon hors
      ligne avec <code>uv run gxy demo</code>.
    </p>
  )
}
