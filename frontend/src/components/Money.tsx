import { formatCompactDollars, formatExactDollars } from '../lib/format'
import { useExactAmounts } from '../lib/exactAmounts'

/** Montant compact ; la valeur exacte est au survol, ou partout via « Montants exacts ». */
export function Money({ value }: { value: number | null | undefined }) {
  const exact = useExactAmounts()
  if (value === null || value === undefined) return formatCompactDollars(value)
  return (
    <span className="money" title={formatExactDollars(value)}>
      {exact ? formatExactDollars(value) : formatCompactDollars(value)}
    </span>
  )
}
