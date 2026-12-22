import type { ReactNode } from 'react'

/** Défilement horizontal confiné au tableau, atteignable au clavier. */
export function TableScroll({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="table-scroll" role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  )
}
