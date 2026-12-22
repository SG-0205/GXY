"""Cours ajustés : interface, fournisseur Yahoo Finance et cache SQLite."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Protocol

History = dict[str, dict[date, float]]

# Tickers de la liste SEC dont la forme Yahoo diffère. La liste omet le séparateur des
# classes d'actions : on énumère les cas connus plutôt que de deviner.
_YAHOO_SYMBOLS = {
    ticker: f"{ticker[:-1]}-{ticker[-1]}"
    for ticker in (
        "AKOA AKOB BFA BFB BIOB BRKA BRKB CRDA CRDB CWENA GEFB HEIA HVTA "
        "JWA JWB LENB LGFA LGFB MKCV MOGA MOGB PBRA TAPA UHALB WSOB"
    ).split()
} | {"FB": "META"}  # changement de nom : même titre (CUSIP inchangé)


# Plage passée où SPY a forcément des cours.
_PROBE_RANGE = (date(2024, 1, 2), date(2024, 1, 12))


class PriceError(RuntimeError):
    """La source de cours est injoignable ou refuse de répondre."""


class PriceProvider(Protocol):
    def history(self, tickers: Iterable[str], start: date, end: date) -> History:
        """Cours ajustés par ticker (forme SEC), bornes incluses.

        Un ticker sans cours est absent du résultat ; une panne lève `PriceError`.
        """


def yahoo_symbol(ticker: str) -> str:
    return _YAHOO_SYMBOLS.get(ticker) or ticker.replace(".", "-").replace("/", "-")


def _valid(price: object) -> bool:
    return isinstance(price, int | float) and math.isfinite(price) and price > 0


def _download(symbols: list[str], start: date, end: date):
    import yfinance  # import coûteux, seulement quand on va sur le réseau

    return yfinance.download(
        symbols,
        start=start,
        end=end,
        auto_adjust=True,
        actions=False,
        progress=False,
        group_by="column",
        multi_level_index=True,
        timeout=30,
    )


class YFinanceProvider:
    """Cours ajustés des divisions et dividendes, demandés par lots."""

    def __init__(self, download: Callable | None = None, batch_size: int = 100) -> None:
        self._download = download or _download
        self._batch_size = batch_size

    def history(self, tickers: Iterable[str], start: date, end: date) -> History:
        symbols: dict[str, list[str]] = {}
        for ticker in tickers:
            symbols.setdefault(yahoo_symbol(ticker), []).append(ticker)
        ordered = sorted(symbols)
        result: History = {}
        for first in range(0, len(ordered), self._batch_size):
            batch = ordered[first : first + self._batch_size]
            found = self._fetch(batch, start, end)
            if not found:
                self._check_reachable(batch)
            for symbol, series in found.items():
                for ticker in symbols.get(symbol, []):
                    result[ticker] = dict(series)
        return result

    def _fetch(self, symbols: list[str], start: date, end: date) -> History:
        try:
            frame = self._download(symbols, start, end + timedelta(days=1))  # fin exclue
            if frame is None or frame.empty or "Close" not in frame:
                return {}
            found: History = {}
            for symbol, column in frame["Close"].items():
                series = {
                    stamp.date(): float(price)
                    for stamp, price in column.items()
                    if _valid(price) and start <= stamp.date() <= end
                }
                if series:
                    found[str(symbol)] = series
            return found
        except Exception as error:
            raise PriceError(f"Cours indisponibles (Yahoo Finance) : {error}") from error

    def _check_reachable(self, batch: list[str]) -> None:
        """yfinance avale les pannes et renvoie du vide : on sonde avec SPY pour trancher."""
        if batch == ["SPY"] or not self._fetch(["SPY"], *_PROBE_RANGE):
            raise PriceError(
                "Yahoo Finance ne renvoie aucun cours (réseau coupé ou limite de débit)."
            )


# Durée pendant laquelle une absence de cours n'est pas revérifiée.
_MISSING_TTL = timedelta(days=1)


class CachedPriceProvider:
    """Cache dans la table `prices`, devant une autre source.

    Les cours ajustés changent rétroactivement : une série n'est jamais complétée par bouts,
    elle est redemandée en entier puis remplacée. La séance du jour n'est jamais mise en cache.

    Source injoignable : si tous les titres demandés sont en cache depuis `start` (ou connus
    sans cours), les séries en cache sont servies, coupées à leur dernière date commune, que
    `stale_until` indique. Une série n'est jamais raccordée à une autre.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        source: PriceProvider,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._conn = conn
        self._source = source
        self._today = today
        self._failed: set[str] = set()
        # Fin des séries servies depuis le cache faute de source, sinon None.
        self.stale_until: date | None = None

    def history(self, tickers: Iterable[str], start: date, end: date) -> History:
        self.stale_until = None
        tickers = sorted(set(tickers))
        end = min(end, self._today() - timedelta(days=1))
        if end < start:
            return {}
        ranges: dict[tuple[date, date], list[str]] = {}
        for ticker in tickers:
            if ticker in self._failed:
                continue
            row = self._conn.execute(
                "SELECT start, end, fetched_at, EXISTS (SELECT 1 FROM prices p WHERE "
                "p.ticker = c.ticker) AS found FROM price_coverage c WHERE ticker = ?",
                (ticker,),
            ).fetchone()
            wanted = (start, end)
            if row:
                cached = (date.fromisoformat(row["start"]), date.fromisoformat(row["end"]))
                if cached[0] <= start and end <= cached[1]:
                    age = self._today() - date.fromisoformat(row["fetched_at"])
                    if row["found"] or age <= _MISSING_TTL:
                        continue
                wanted = (min(start, cached[0]), max(end, cached[1]))
            ranges.setdefault(wanted, []).append(ticker)

        cached_ends: list[date] = []
        for (first, last), group in ranges.items():
            try:
                fetched = self._source.history(group, first, last)
            except PriceError:
                for ticker in group:
                    found, cached_end = self._offline(ticker, start)
                    if cached_end is None:
                        raise
                    if found:
                        cached_ends.append(cached_end)
                    else:
                        self._failed.add(ticker)
                continue
            for ticker in group:
                self._store(ticker, fetched.get(ticker, {}), first, last)

        if cached_ends:
            end = self.stale_until = min(cached_ends)

        result: History = {}
        for ticker in tickers:
            if ticker in self._failed:
                continue
            rows = self._conn.execute(
                "SELECT date, adj_close FROM prices WHERE ticker = ? AND date BETWEEN ? AND ? "
                "ORDER BY date",
                (ticker, start.isoformat(), end.isoformat()),
            )
            series = {date.fromisoformat(r["date"]): r["adj_close"] for r in rows}
            if series:
                result[ticker] = series
        return result

    def _offline(self, ticker: str, start: date) -> tuple[bool, date | None]:
        """`(a des cours, fin en cache)` ; fin None si le cache ne peut pas remplacer la source."""
        row = self._conn.execute(
            "SELECT start, end, EXISTS (SELECT 1 FROM prices p WHERE p.ticker = c.ticker) "
            "AS found FROM price_coverage c WHERE ticker = ?",
            (ticker,),
        ).fetchone()
        if row is None:
            return False, None
        first, last = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
        if row["found"] and (first > start or last < start):
            return True, None
        return bool(row["found"]), last

    def _store(self, ticker: str, series: dict[date, float], first: date, last: date) -> None:
        rows = [
            (ticker, day.isoformat(), float(price))
            for day, price in series.items()
            if _valid(price) and first <= day <= last
        ]
        if not rows:
            self._failed.add(ticker)
            had_prices = self._conn.execute(
                "SELECT 1 FROM prices WHERE ticker = ? LIMIT 1", (ticker,)
            ).fetchone()
            if had_prices:
                return  # on garde l'ancienne série entière pour les plages qu'elle couvre
        with self._conn:
            self._conn.execute("DELETE FROM prices WHERE ticker = ?", (ticker,))
            self._conn.executemany("INSERT INTO prices VALUES (?, ?, ?)", rows)
            self._conn.execute(
                "INSERT OR REPLACE INTO price_coverage VALUES (?, ?, ?, ?)",
                (ticker, first.isoformat(), last.isoformat(), self._today().isoformat()),
            )
