"""Analyses d'un portefeuille 13F : synthèse par trimestre, positions, mouvements, consensus.

Seules les actions (`put_call=''`, `share_type='SH'`) sont analysées ; les options ne forment
qu'un total séparé. Les champs des dataclasses suivent le contrat de l'API.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from statistics import median

from gxy import db
from gxy.funds import normalize_cik


@dataclass(frozen=True)
class PeriodSummary:
    period: date
    filing_date: date
    value: int
    positions: int
    hhi: float
    top10_weight: float
    options_value: int
    warnings: list[str]


@dataclass(frozen=True)
class HoldingItem:
    cusip: str
    ticker: str | None
    name: str
    shares: int
    value: int
    weight: float


@dataclass(frozen=True)
class HoldingsPage:
    period: date
    total: int
    items: list[HoldingItem]


@dataclass(frozen=True)
class Move:
    cusip: str
    ticker: str | None
    name: str
    kind: str  # NEW, EXIT, ADD, REDUCE, HOLD ou SPLIT
    shares_before: int
    shares_after: int
    value_before: int
    value_after: int


@dataclass(frozen=True)
class Moves:
    period: date
    previous_period: date | None
    gap: bool
    items: list[Move]


@dataclass(frozen=True)
class ConsensusItem:
    cusip: str
    ticker: str | None
    name: str
    funds: int
    value: int


@dataclass(frozen=True)
class Consensus:
    period: date
    items: list[ConsensusItem]


def equities(portfolio: db.EffectivePortfolio) -> list[db.Holding]:
    """Actions détenues, par valeur décroissante."""
    return [h for h in portfolio.positions if not h.put_call and h.share_type == "SH"]


def _quarter(day: date) -> int:
    return day.year * 4 + (day.month - 1) // 3


def missing_quarters(before: date, after: date) -> list[date]:
    """Fins de trimestre strictement comprises entre deux périodes."""
    ends = ((3, 31), (6, 30), (9, 30), (12, 31))
    return [
        date(number // 4, *ends[number % 4])
        for number in range(_quarter(before) + 1, _quarter(after))
    ]


def period_summaries(conn: sqlite3.Connection, cik: str) -> list[PeriodSummary]:
    """Une synthèse par trimestre disponible, par période croissante."""
    cik = normalize_cik(cik)
    periods = db.list_periods(conn, cik)
    failed = conn.execute(
        "SELECT accession, period, warnings FROM filings WHERE fund_cik = ? "
        "AND status != 'parsed' AND period IS NOT NULL ORDER BY period, filing_date, accession",
        (cik,),
    ).fetchall()

    summaries = []
    previous = before = None
    for period in periods:
        portfolio = db.effective_positions(conn, cik, period)
        warnings = list(portfolio.warnings)
        if before and (incoherent := consistency_warning(before, portfolio)):
            warnings.append(incoherent)
        if previous and (missing := missing_quarters(previous, period)):
            listed = ", ".join(d.isoformat() for d in missing)
            warnings.append(f"Trimestre(s) manquant(s) avant celui-ci : {listed}.")
        # Les rapports en échec d'un trimestre absent sont rattachés au trimestre suivant.
        last = period == periods[-1]
        for row in failed:
            when = date.fromisoformat(row["period"])
            if when == period or (previous is not None and when <= previous):
                continue
            if when < period or last:
                warnings += [f"{row['accession']} : {m}" for m in json.loads(row["warnings"])]

        held = equities(portfolio)
        total = sum(h.value for h in held)
        weights = [h.value / total for h in held] if total else []
        summaries.append(
            PeriodSummary(
                period=period,
                filing_date=portfolio.filing_date,
                value=total,
                positions=len(held),
                hhi=math.fsum(w * w for w in weights),
                top10_weight=math.fsum(weights[:10]),
                options_value=sum(h.value for h in portfolio.positions if h.put_call),
                warnings=warnings,
            )
        )
        previous, before = period, portfolio
    return summaries


def _portfolio(
    conn: sqlite3.Connection, cik: str, period: date | str | None
) -> db.EffectivePortfolio | None:
    """Trimestre demandé, ou le plus récent ; None s'il n'existe pas."""
    if period is None:
        periods = db.list_periods(conn, cik)
        if not periods:
            return None
        period = periods[-1]
    return db.effective_positions(conn, cik, period)


def holdings(
    conn: sqlite3.Connection,
    cik: str,
    period: date | str | None = None,
    *,
    limit: int = 100,
    offset: int = 0,
) -> HoldingsPage | None:
    portfolio = _portfolio(conn, cik, period)
    if portfolio is None:
        return None
    held = equities(portfolio)
    total = sum(h.value for h in held)
    offset = max(offset, 0)
    items = [
        HoldingItem(h.cusip, h.ticker, h.name, h.shares, h.value, h.value / total if total else 0.0)
        for h in held[offset : offset + max(limit, 0)]
    ]
    return HoldingsPage(portfolio.period, len(held), items)


# Ratios de division usuels ; les regroupements (inverses) ne sont retenus qu'à partir de 1 pour 3.
_SPLIT_RATIOS = (1.5, 2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 30, 50)
_REVERSE_RATIOS = tuple(1 / r for r in _SPLIT_RATIOS if r >= 3)
# En dessous, les arrondis (milliers de dollars avant 2023) faussent le prix implicite.
_MIN_SPLIT_VALUE = 10_000
# On ne divise que des titres chers et on ne regroupe que des titres bon marché.
_MIN_PRICE_FOR_SPLIT = 50
_MAX_PRICE_FOR_REVERSE = 25
# En dessous, les médianes du portefeuille ne sont pas représentatives.
_MIN_MEDIAN_LINES = 20
# Variation médiane du prix implicite d'un trimestre à l'autre au-delà de laquelle un des deux
# rapports est faux (le pire trimestre de marché reste loin de ces bornes).
_MARKET_BOUNDS = (0.5, 2.0)


def _tolerances(ratio: float) -> tuple[float, float]:
    """(écart relatif admis sur les actions, écart logarithmique admis sur le cours).

    Plus le ratio est petit, plus un simple achat suivi d'une baisse lui ressemble :
    il faut alors un nombre d'actions presque exact et un cours presque stable.
    """
    if ratio < 1:
        return 0.05, math.log(1.25)
    if ratio < 2:
        return 0.002, math.log(1.1)
    if ratio < 3:
        return 0.02, math.log(1.25)
    if ratio < 4:
        return 0.10, math.log(1.45)
    return 0.10, math.log(2.1)


def _is_split(before: db.Holding, after: db.Holding, flow: float, market: float) -> bool:
    """Division probable : actions multipliées par un ratio usuel et prix implicite divisé d'autant.

    `flow` et `market` sont les variations médianes du portefeuille (actions et prix), pour ne
    pas confondre les souscriptions du fonds ou le marché avec la division. Une forte baisse
    accompagnée d'un achat dans le même rapport reste indiscernable d'une division.
    """
    if min(before.value, after.value) < _MIN_SPLIT_VALUE:
        return False
    shares = after.shares / before.shares
    old_price = before.value / before.shares
    price = (after.value / after.shares) / old_price
    if shares > 1:
        ratios = _SPLIT_RATIOS if old_price >= _MIN_PRICE_FOR_SPLIT else ()
    else:
        ratios = _REVERSE_RATIOS if old_price <= _MAX_PRICE_FOR_REVERSE else ()
    for ratio in ratios:
        share_tolerance, price_tolerance = _tolerances(ratio)
        if min(abs(shares / ratio - 1), abs(shares / flow / ratio - 1)) > share_tolerance:
            continue
        if abs(math.log(price * ratio / market)) <= price_tolerance:
            return True
    return False


def _medians(old: dict[str, db.Holding], new: dict[str, db.Holding]) -> tuple[float, float] | None:
    """Variations médianes (actions, prix implicite) des lignes communes, si assez nombreuses."""
    pairs = [(old[c], new[c]) for c in old.keys() & new.keys()]
    pairs = [(b, a) for b, a in pairs if b.shares and a.shares and b.value and a.value]
    if len(pairs) < _MIN_MEDIAN_LINES:
        return None
    return (
        median(a.shares / b.shares for b, a in pairs),
        median((a.value / a.shares) / (b.value / b.shares) for b, a in pairs),
    )


def _coherent(market: float) -> bool:
    return _MARKET_BOUNDS[0] <= market <= _MARKET_BOUNDS[1]


def consistency_warning(
    previous: db.EffectivePortfolio, current: db.EffectivePortfolio
) -> str | None:
    """Signale un trimestre dont les valeurs ne collent pas avec le précédent."""
    medians = _medians(
        {h.cusip: h for h in equities(previous)}, {h.cusip: h for h in equities(current)}
    )
    if medians is None or _coherent(medians[1]):
        return None
    return (
        f"Prix implicites incohérents entre {previous.period} et {current.period} "
        f"(médiane multipliée par {medians[1]:.2f}) : les valeurs d'un des deux rapports "
        "sont probablement fausses."
    )


def moves(conn: sqlite3.Connection, cik: str, period: date | str | None = None) -> Moves | None:
    """Mouvements par rapport au trimestre disponible précédent, d'après le nombre d'actions."""
    current = _portfolio(conn, cik, period)
    if current is None:
        return None
    earlier = [p for p in db.list_periods(conn, cik) if p < current.period]
    if not earlier:
        return Moves(current.period, None, False, [])
    previous = db.effective_positions(conn, cik, earlier[-1])
    old = {h.cusip: h for h in equities(previous)}
    new = {h.cusip: h for h in equities(current)}

    flow, market = _medians(old, new) or (1.0, 1.0)
    # Valeurs fausses : le prix implicite ne permet plus de reconnaître une division.
    splits_readable = _coherent(market)

    items = []
    for cusip in old.keys() | new.keys():
        before, after = old.get(cusip), new.get(cusip)
        shares_before = before.shares if before else 0
        shares_after = after.shares if after else 0
        if before is None:
            kind = "NEW"
        elif after is None:
            kind = "EXIT"
        elif shares_before == shares_after:
            kind = "HOLD"
        elif (
            splits_readable
            and shares_before
            and shares_after
            and _is_split(before, after, flow, market)
        ):
            kind = "SPLIT"
        else:
            kind = "ADD" if shares_after > shares_before else "REDUCE"
        named = after or before
        items.append(
            Move(
                cusip=cusip,
                ticker=named.ticker,
                name=named.name,
                kind=kind,
                shares_before=shares_before,
                shares_after=shares_after,
                value_before=before.value if before else 0,
                value_after=after.value if after else 0,
            )
        )
    items.sort(key=lambda m: (-max(m.value_before, m.value_after), m.cusip))
    return Moves(
        current.period,
        previous.period,
        bool(missing_quarters(previous.period, current.period)),
        items,
    )


def consensus(
    conn: sqlite3.Connection, period: date | str | None = None, *, limit: int = 50
) -> Consensus | None:
    """Titres détenus par le plus de fonds.

    Sans période : la plus récente que couvre au moins la moitié des fonds ayant des données,
    pour qu'un fonds en avance ne fasse pas un consensus à lui seul. None si la base est vide.
    """
    periods = {fund.cik: db.list_periods(conn, fund.cik) for fund in db.list_funds(conn)}
    periods = {cik: found for cik, found in periods.items() if found}
    if not periods:
        return None
    if period is None:
        counts: dict[date, int] = defaultdict(int)
        for found in periods.values():
            for value in found:
                counts[value] += 1
        period = max(p for p, count in counts.items() if 2 * count >= len(periods))
    elif isinstance(period, str):
        period = date.fromisoformat(period)

    owners: dict[str, int] = defaultdict(int)
    values: dict[str, int] = defaultdict(int)
    names: dict[str, db.Holding] = {}
    for cik, found in periods.items():
        if period not in found:
            continue
        for holding in equities(db.effective_positions(conn, cik, period)):
            owners[holding.cusip] += 1
            values[holding.cusip] += holding.value
            names[holding.cusip] = holding
    ranked = sorted(owners, key=lambda c: (-owners[c], -values[c], c))[: max(limit, 0)]
    return Consensus(
        period,
        [ConsensusItem(c, names[c].ticker, names[c].name, owners[c], values[c]) for c in ranked],
    )
