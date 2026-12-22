/** Titre : ticker (s'il est connu), nom et CUSIP. */
export function Security({ ticker, name, cusip }: { ticker: string | null; name: string; cusip: string }) {
  return (
    <span className="security">
      <span className={ticker ? 'ticker' : 'ticker ticker-unknown'} title={ticker ? undefined : 'Ticker inconnu'}>
        {ticker ?? 'n. c.'}
      </span>
      <span className="security-name">
        {name}
        <span className="cusip">{cusip}</span>
      </span>
    </span>
  )
}
