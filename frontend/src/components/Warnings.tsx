import { RichText } from './RichText'

const VISIBLE = 6

export function Warnings({ warnings, title }: { warnings: string[]; title: string }) {
  if (warnings.length === 0) return null
  const render = (list: string[]) => (
    <ul>
      {list.map((warning, index) => (
        <li key={index}>
          <RichText text={warning} />
        </li>
      ))}
    </ul>
  )
  return (
    <aside className="warnings" aria-label={title}>
      <h3>
        <span aria-hidden="true">▲ </span>
        {title} ({warnings.length})
      </h3>
      {render(warnings.slice(0, VISIBLE))}
      {warnings.length > VISIBLE && (
        <details>
          <summary>Afficher les {warnings.length - VISIBLE} autres</summary>
          {render(warnings.slice(VISIBLE))}
        </details>
      )}
    </aside>
  )
}
