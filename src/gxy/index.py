"""Indices synthétiques tirés des portefeuilles 13F, sans biais d'anticipation.

Règles :
- à chaque dépôt d'un des fonds (date D), la cible est calculée avec ce qui est connu à D
  (dernier trimestre connu de chaque fonds, amendements déposés au plus tard à D) ;
- l'ordre passe à la première séance STRICTEMENT après D ; entre deux, les poids dérivent ;
- l'indice ne démarre que lorsque tous les fonds choisis ont publié au moins un rapport.
"""

from __future__ import annotations

import math
import sqlite3
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from statistics import stdev

from gxy import analysis, db
from gxy.funds import normalize_cik
from gxy.prices import PriceProvider

BENCHMARK = "SPY"
_LOW_COVERAGE = 0.8
# Séances sans cours au-delà desquelles un titre est considéré comme n'étant plus coté.
_STALE_SESSIONS = 5
# Un dépôt suit la fin du trimestre de 45 jours au plus : au-delà, le suivant manque.
_STALE_DAYS = 150


class IndexDataError(ValueError):
    """La demande ne permet pas de calculer un indice."""


@dataclass(frozen=True)
class SeriesPoint:
    date: date
    index: float
    benchmark: float | None


@dataclass(frozen=True)
class Stats:
    total_return: float | None
    annualized: float | None
    volatility: float | None
    max_drawdown: float | None


@dataclass(frozen=True)
class Constituent:
    ticker: str
    name: str
    weight: float


@dataclass(frozen=True)
class Rebalance:
    date: date
    coverage: float
    constituents: list[Constituent]


@dataclass(frozen=True)
class IndexResult:
    series: list[SeriesPoint]
    stats: Stats
    benchmark_stats: Stats | None
    rebalances: list[Rebalance]
    warnings: list[str]


@dataclass(frozen=True)
class _Target:
    ticker: str | None
    name: str
    weight: float  # avant exclusion des titres sans cours


def compute_stats(dates: Sequence[date], values: Sequence[float]) -> Stats:
    """Rendements en fractions ; None quand la série est trop courte pour la mesure."""
    if len(values) < 2:
        return Stats(None, None, None, None)
    total = values[-1] / values[0] - 1
    days = (dates[-1] - dates[0]).days
    # Annualiser quelques jours donnerait des chiffres absurdes.
    annualized = (1 + total) ** (365.25 / days) - 1 if days >= 30 else None
    returns = [after / before - 1 for before, after in pairwise(values)]
    volatility = stdev(returns) * math.sqrt(252) if len(returns) >= 2 else None
    peak, drawdown = values[0], 0.0
    for value in values:
        peak = max(peak, value)
        drawdown = min(drawdown, value / peak - 1)
    return Stats(total, annualized, volatility, drawdown)


def build_index(
    conn: sqlite3.Connection,
    provider: PriceProvider,
    ciks: Sequence[str],
    *,
    top_n: int = 20,
    weighting: str = "value",
    start: date | None = None,
    end: date | None = None,
) -> IndexResult:
    """Indice en base 100 des `top_n` titres des fonds, comparé à SPY.

    Lève `IndexDataError` si rien n'est calculable et `PriceError` si les cours manquent
    par panne de la source.
    """
    if top_n < 1:
        raise IndexDataError("top_n doit être un entier positif.")
    if weighting not in ("value", "equal"):
        raise IndexDataError(f"Pondération inconnue : {weighting!r}")
    funds = list(dict.fromkeys(normalize_cik(c) for c in ciks))
    if not funds:
        raise IndexDataError("Choisissez au moins un fonds.")
    end = end or date.today()
    warnings: list[str] = []
    targets = _targets(conn, funds, top_n, weighting, start, end, warnings)

    tickers = {t.ticker for _, target in targets for t in target if t.ticker}
    history = provider.history(tickers | {BENCHMARK}, targets[0][0], end)
    if stale_until := getattr(provider, "stale_until", None):
        warnings.append(
            f"Source de cours injoignable : cours en cache utilisés, arrêtés au {stale_until}."
        )
    prices = {
        ticker: {d: p for d, p in series.items() if d <= end and math.isfinite(p) and p > 0}
        for ticker, series in history.items()
    }
    benchmark = prices.get(BENCHMARK, {})
    sessions = sorted(benchmark or {d for series in prices.values() for d in series})

    # Plusieurs dépôts avant la même séance : seul le dernier état connu est traité.
    trades: dict[date, list[_Target]] = {}
    for filed, target in targets:
        position = bisect_right(sessions, filed)
        if position < len(sessions):
            trades[sessions[position]] = target
        else:
            warnings.append(f"Dépôt du {filed} pas encore applicable : aucune séance ensuite.")

    series, rebalances = _simulate(prices, sessions, trades, warnings)
    if not series:
        raise IndexDataError(
            "Aucun cours exploitable pour ces positions : l'indice ne peut pas être calculé."
        )

    dates = [d for d, _ in series]
    compared = _benchmark(benchmark, dates, warnings)
    return IndexResult(
        series=[SeriesPoint(d, v, b) for (d, v), b in zip(series, compared, strict=True)],
        stats=compute_stats(dates, [v for _, v in series]),
        benchmark_stats=None if compared[0] is None else compute_stats(dates, compared),
        rebalances=rebalances,
        warnings=list(dict.fromkeys(warnings)),
    )


def _fund_name(conn: sqlite3.Connection, cik: str) -> str:
    fund = db.get_fund(conn, cik)
    return fund.name if fund else f"CIK {cik}"


def _targets(
    conn: sqlite3.Connection,
    funds: list[str],
    top_n: int,
    weighting: str,
    start: date | None,
    end: date,
    warnings: list[str],
) -> list[tuple[date, list[_Target]]]:
    """Cibles successives `(date d'information, titres)`."""
    names = {cik: _fund_name(conn, cik) for cik in funds}
    marks = ", ".join("?" * len(funds))
    rows = conn.execute(
        f"SELECT DISTINCT filing_date FROM filings WHERE fund_cik IN ({marks}) "
        "AND status = 'parsed' AND filing_date <= ? ORDER BY filing_date",
        (*funds, end.isoformat()),
    )
    events = [date.fromisoformat(r["filing_date"]) for r in rows]

    first_known = {}
    for cik in funds:
        known = next((d for d in events if db.list_periods(conn, cik, as_of=d)), None)
        if known is None:
            raise IndexDataError(f"Aucun rapport importé pour {names[cik]} avant le {end}.")
        first_known[cik] = known
    ready = max(first_known.values())
    if len(set(first_known.values())) > 1 and (start is None or start <= ready):
        late = ", ".join(names[c] for c, d in first_known.items() if d == ready)
        warnings.append(
            f"L'indice démarre après le {ready} : avant cette date, {late} n'avait rien publié."
        )
    if start is not None:
        # Ce qui était connu la veille s'applique dès la séance du `start`.
        eve = start - timedelta(days=1)
        events = [eve] + [d for d in events if d > eve]

    targets: list[tuple[date, list[_Target]]] = []
    state = None
    used: dict[str, set[date]] = {cik: set() for cik in funds}
    for filed in events:
        if filed < ready:
            continue
        portfolios = {}
        for cik in funds:
            latest = db.list_periods(conn, cik, as_of=filed)[-1]
            portfolios[cik] = db.effective_positions(conn, cik, latest, as_of=filed)
        new_state = tuple(tuple(p.accessions) for p in portfolios.values())
        for cik, portfolio in portfolios.items():
            used[cik].add(portfolio.period)
            warnings += [f"{names[cik]} : {w}" for w in portfolio.warnings]
        if new_state != state:  # sinon : rien de neuf (amendement d'un ancien trimestre)
            state = new_state
            target = _target(portfolios, names, top_n, weighting, warnings)
            if target:
                targets.append((filed, target))
    if not targets:
        raise IndexDataError("Aucune position en actions sur la période demandée.")

    for cik, periods in used.items():
        available = db.list_periods(conn, cik, as_of=end)
        for previous, current in pairwise(available):
            if current in periods or previous in periods:
                incoherent = analysis.consistency_warning(
                    db.effective_positions(conn, cik, previous, as_of=end),
                    db.effective_positions(conn, cik, current, as_of=end),
                )
                if incoherent:
                    warnings.append(f"{names[cik]} : {incoherent}")
        known = [p for p in available if p >= min(periods)]
        missing = [d for a, b in pairwise(known) for d in analysis.missing_quarters(a, b)]
        if missing:
            listed = ", ".join(d.isoformat() for d in missing)
            warnings.append(f"{names[cik]} : trimestre(s) manquant(s) ({listed}).")
        if (min(end, date.today()) - known[-1]).days > _STALE_DAYS:
            warnings.append(
                f"{names[cik]} : dernier trimestre connu {known[-1]}, positions figées depuis."
            )
    return targets


def _target(
    portfolios: dict[str, db.EffectivePortfolio],
    names: dict[str, str],
    top_n: int,
    weighting: str,
    warnings: list[str],
) -> list[_Target]:
    """Moyenne des poids de chaque fonds, puis les `top_n` premiers."""
    weights: dict[str, float] = {}
    identity: dict[str, tuple[float, str | None, str]] = {}
    counted = 0
    for cik, portfolio in portfolios.items():
        held = analysis.equities(portfolio)
        total = sum(h.value for h in held)
        if not total:
            warnings.append(f"{names[cik]} : aucune action au {portfolio.period}.")
            continue
        counted += 1
        for holding in held:
            if not holding.value:
                continue
            key = holding.ticker or holding.cusip
            weight = holding.value / total
            weights[key] = weights.get(key, 0.0) + weight
            if key not in identity or weight > identity[key][0]:
                identity[key] = (weight, holding.ticker, holding.name)
    top = sorted(weights, key=lambda k: (-weights[k], k))[:top_n]
    return [
        _Target(
            ticker=identity[key][1],
            name=identity[key][2],
            weight=1 / len(top) if weighting == "equal" else weights[key] / counted,
        )
        for key in top
    ]


def _simulate(
    prices: dict[str, dict[date, float]],
    sessions: list[date],
    trades: dict[date, list[_Target]],
    warnings: list[str],
) -> tuple[list[tuple[date, float]], list[Rebalance]]:
    series: list[tuple[date, float]] = []
    rebalances: list[Rebalance] = []
    units: dict[str, float] = {}
    last: dict[str, float] = {}  # dernier cours connu des titres détenus
    seen: dict[str, date] = {}
    value = 100.0

    def check_stale(upto: int) -> None:
        for ticker in units:
            if upto - bisect_left(sessions, seen[ticker]) > _STALE_SESSIONS:
                warnings.append(
                    f"{ticker} : plus de cours après le {seen[ticker]}, dernier cours reporté "
                    "jusqu'au rééquilibrage suivant."
                )

    begin = bisect_left(sessions, min(trades)) if trades else len(sessions)
    for number in range(begin, len(sessions)):
        day = sessions[number]
        for ticker in units:
            if price := prices[ticker].get(day):
                last[ticker], seen[ticker] = price, day
        if units:
            value = math.fsum(n * last[t] for t, n in units.items())
        if target := trades.get(day):
            usable = [t for t in target if t.ticker and day in prices.get(t.ticker, {})]
            total = math.fsum(t.weight for t in target)
            covered = math.fsum(t.weight for t in usable)
            coverage = covered / total
            if coverage < _LOW_COVERAGE:
                excluded = [t.name for t in target if t not in usable]
                listed = ", ".join(excluded[:5]) + (", …" if len(excluded) > 5 else "")
                warnings.append(
                    f"Couverture de {coverage:.0%} au rééquilibrage du {day} "
                    f"(sans ticker ou sans cours : {listed})."
                )
            if not usable:
                warnings.append(f"Rééquilibrage du {day} impossible : positions conservées.")
            else:
                check_stale(number)
                constituents = [Constituent(t.ticker, t.name, t.weight / covered) for t in usable]
                units = {}
                for item in constituents:
                    last[item.ticker] = prices[item.ticker][day]
                    seen[item.ticker] = day
                    units[item.ticker] = value * item.weight / last[item.ticker]
                rebalances.append(Rebalance(day, coverage, constituents))
        if units:
            series.append((day, value))
    if units:
        check_stale(len(sessions))
    return series, rebalances


def _benchmark(
    benchmark: dict[date, float], dates: list[date], warnings: list[str]
) -> list[float | None]:
    """SPY en base 100 sur les mêmes dates ; le calendrier suit SPY quand il existe."""
    if dates[0] not in benchmark:
        warnings.append(f"Cours de {BENCHMARK} indisponibles : pas de comparaison au marché.")
        return [None] * len(dates)
    base, current, result = benchmark[dates[0]], benchmark[dates[0]], []
    for day in dates:
        current = benchmark.get(day, current)
        result.append(current / base * 100)
    return result
