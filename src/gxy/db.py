"""Stockage SQLite des fonds, rapports et positions. Montants en dollars entiers."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from gxy.funds import Fund, normalize_cik
from gxy.models import ParsedFiling

SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE funds (
    cik TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    successor_ciks TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE filings (
    accession TEXT PRIMARY KEY,
    fund_cik TEXT NOT NULL REFERENCES funds (cik),
    cik TEXT NOT NULL,
    form TEXT NOT NULL,
    period TEXT,
    filing_date TEXT NOT NULL,
    is_amendment INTEGER NOT NULL DEFAULT 0,
    amendment_type TEXT,
    amendment_no INTEGER,
    status TEXT NOT NULL CHECK (status IN ('parsed', 'skipped', 'error')),
    warnings TEXT NOT NULL DEFAULT '[]',
    declared_entry_total INTEGER,
    declared_value_total INTEGER
);
CREATE INDEX filings_by_period ON filings (fund_cik, period, filing_date);
CREATE TABLE securities (
    cusip TEXT PRIMARY KEY,
    ticker TEXT,
    name TEXT NOT NULL
);
CREATE TABLE positions (
    accession TEXT NOT NULL REFERENCES filings (accession) ON DELETE CASCADE,
    cusip TEXT NOT NULL REFERENCES securities (cusip),
    put_call TEXT NOT NULL CHECK (put_call IN ('', 'PUT', 'CALL')),
    share_type TEXT NOT NULL CHECK (share_type IN ('SH', 'PRN')),
    value INTEGER NOT NULL,
    shares INTEGER NOT NULL,
    title_of_class TEXT NOT NULL,
    PRIMARY KEY (accession, cusip, put_call, share_type)
);
CREATE TABLE prices (
    ticker TEXT NOT NULL,
    date TEXT NOT NULL,
    adj_close REAL NOT NULL,
    PRIMARY KEY (ticker, date)
);
-- Plage demandée à la source pour chaque ticker ; sans ligne dans `prices` : aucun cours.
CREATE TABLE price_coverage (
    ticker TEXT PRIMARY KEY,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'error')),
    ciks TEXT NOT NULL,
    filing_limit INTEGER,
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    log TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    finished_at TEXT
);
"""


@dataclass(frozen=True)
class Holding:
    cusip: str
    put_call: str
    share_type: str
    name: str
    ticker: str | None
    value: int
    shares: int


@dataclass(frozen=True)
class EffectivePortfolio:
    """Portefeuille d'un fonds pour un trimestre, amendements appliqués."""

    cik: str
    period: date
    filing_date: date  # dépôt le plus récent pris en compte
    accessions: list[str]
    positions: list[Holding]
    warnings: list[str]


def connect(path: Path | str) -> sqlite3.Connection:
    """Ouvre la base (créée au besoin). Une connexion par thread ou par requête."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        conn.executescript(
            f"BEGIN IMMEDIATE;{_SCHEMA}PRAGMA user_version = {SCHEMA_VERSION};COMMIT;"
        )
    elif version != SCHEMA_VERSION:
        conn.close()
        raise RuntimeError(f"Version de base inconnue ({version}) : {path}")
    return conn


def upsert_fund(conn: sqlite3.Connection, fund: Fund) -> None:
    with conn:
        conn.execute(
            "INSERT INTO funds VALUES (?, ?, ?) ON CONFLICT (cik) DO UPDATE SET "
            "name = excluded.name, successor_ciks = excluded.successor_ciks",
            (fund.cik, fund.name, json.dumps(fund.successor_ciks)),
        )


def _fund(row: sqlite3.Row) -> Fund:
    return Fund(row["cik"], row["name"], tuple(json.loads(row["successor_ciks"])))


def get_fund(conn: sqlite3.Connection, cik: str) -> Fund | None:
    row = conn.execute("SELECT * FROM funds WHERE cik = ?", (normalize_cik(cik),)).fetchone()
    return _fund(row) if row else None


def list_funds(conn: sqlite3.Connection) -> list[Fund]:
    return [_fund(row) for row in conn.execute("SELECT * FROM funds ORDER BY name, cik")]


def filing_status(conn: sqlite3.Connection, accession: str) -> str | None:
    row = conn.execute("SELECT status FROM filings WHERE accession = ?", (accession,)).fetchone()
    return row["status"] if row else None


def save_filing(
    conn: sqlite3.Connection,
    parsed: ParsedFiling,
    *,
    fund_cik: str,
    tickers: Mapping[str, str] | None = None,
) -> None:
    """Importe un rapport en une transaction ; un réimport le remplace."""
    tickers = tickers or {}
    with conn:
        conn.execute("DELETE FROM filings WHERE accession = ?", (parsed.accession,))
        conn.execute(
            "INSERT INTO filings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'parsed', ?, ?, ?)",
            (
                parsed.accession,
                normalize_cik(fund_cik),
                parsed.cik,
                parsed.form,
                parsed.period.isoformat(),
                parsed.filing_date.isoformat(),
                parsed.is_amendment,
                parsed.amendment_type,
                parsed.amendment_no,
                json.dumps(parsed.warnings, ensure_ascii=False),
                parsed.declared_entry_total,
                parsed.declared_value_total,
            ),
        )
        conn.executemany(
            "INSERT INTO securities VALUES (?, ?, ?) ON CONFLICT (cusip) DO UPDATE SET "
            "ticker = COALESCE(excluded.ticker, ticker), name = excluded.name",
            [(p.cusip, tickers.get(p.cusip), p.name) for p in parsed.positions],
        )
        conn.executemany(
            "INSERT INTO positions VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    parsed.accession,
                    p.cusip,
                    p.put_call,
                    p.share_type,
                    p.value,
                    p.shares,
                    p.title_of_class,
                )
                for p in parsed.positions
            ],
        )


def record_filing_status(
    conn: sqlite3.Connection,
    *,
    accession: str,
    fund_cik: str,
    cik: str,
    form: str,
    filing_date: date | str,
    period: date | str | None,
    status: str,
    warnings: list[str],
) -> None:
    """Trace un rapport ignoré ou en erreur, sans jamais écraser un rapport déjà importé."""
    with conn:
        conn.execute(
            "INSERT INTO filings (accession, fund_cik, cik, form, filing_date, period, status, "
            "warnings) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (accession) DO UPDATE SET "
            "status = excluded.status, warnings = excluded.warnings WHERE status != 'parsed'",
            (
                accession,
                normalize_cik(fund_cik),
                normalize_cik(cik),
                form,
                str(filing_date),
                str(period) if period else None,
                status,
                json.dumps(warnings, ensure_ascii=False),
            ),
        )


def list_periods(conn: sqlite3.Connection, cik: str, as_of: date | str | None = None) -> list[date]:
    """Trimestres disposant d'un rapport de base, par ordre croissant."""
    rows = conn.execute(
        "SELECT DISTINCT period FROM filings WHERE fund_cik = ? AND status = 'parsed' "
        "AND (is_amendment = 0 OR amendment_type = 'RESTATEMENT') AND filing_date <= ? "
        "ORDER BY period",
        (normalize_cik(cik), _day(as_of)),
    )
    return [date.fromisoformat(row["period"]) for row in rows]


def _day(value: date | str | None) -> str:
    if value is None:
        return "9999-12-31"
    return (date.fromisoformat(value) if isinstance(value, str) else value).isoformat()


def _used_filings(
    conn: sqlite3.Connection, cik: str, period: date | str, as_of: date | str | None
) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """Tous les rapports d'un trimestre, et ceux qui composent le portefeuille (base en tête)."""
    filings = conn.execute(
        "SELECT * FROM filings WHERE fund_cik = ? AND period = ? AND filing_date <= ? "
        "ORDER BY filing_date, COALESCE(amendment_no, 0), accession",
        (cik, _day(period), _day(as_of)),
    ).fetchall()
    bases = [
        index
        for index, f in enumerate(filings)
        if f["status"] == "parsed"
        and (not f["is_amendment"] or f["amendment_type"] == "RESTATEMENT")
    ]
    if not bases:
        return filings, []
    used = [filings[bases[-1]]] + [
        f
        for f in filings[bases[-1] + 1 :]
        if f["status"] == "parsed" and f["amendment_type"] == "NEW HOLDINGS"
    ]
    return filings, used


def equity_value(conn: sqlite3.Connection, cik: str, period: date | str) -> int:
    """Valeur en actions d'un trimestre, sans reconstruire le portefeuille."""
    _, used = _used_filings(conn, normalize_cik(cik), period, None)
    marks = ", ".join("?" * len(used))
    return conn.execute(
        "SELECT COALESCE(SUM(value), 0) FROM positions "
        f"WHERE accession IN ({marks}) AND put_call = '' AND share_type = 'SH'",
        [f["accession"] for f in used],
    ).fetchone()[0]


def effective_positions(
    conn: sqlite3.Connection,
    cik: str,
    period: date | str,
    as_of: date | str | None = None,
) -> EffectivePortfolio | None:
    """Positions connues à `as_of` (inclus) pour un trimestre.

    Base : dernier 13F-HR ou RESTATEMENT déposé, complété des NEW HOLDINGS déposés ensuite.
    Renvoie None sans rapport de base.
    """
    cik = normalize_cik(cik)
    filings, used = _used_filings(conn, cik, period, as_of)
    if not used:
        return None
    base = used[0]

    # Les rapports écartés qui auraient pu changer le résultat doivent rester visibles.
    ignored = [
        f
        for f in filings
        if (f["status"] != "parsed" and f["filing_date"] >= base["filing_date"])
        or (f["status"] == "parsed" and f["is_amendment"] and f["amendment_type"] is None)
    ]
    warnings = [
        f"{f['accession']} : {message}"
        for f in used + ignored
        for message in json.loads(f["warnings"])
    ]

    accessions = [f["accession"] for f in used]
    marks = ", ".join("?" * len(accessions))
    rows = conn.execute(
        "SELECT p.cusip, p.put_call, p.share_type, s.name, s.ticker, "
        "SUM(p.value) AS value, SUM(p.shares) AS shares "
        "FROM positions p JOIN securities s USING (cusip) "
        f"WHERE p.accession IN ({marks}) "
        "GROUP BY p.cusip, p.put_call, p.share_type "
        "ORDER BY value DESC, p.cusip, p.put_call, p.share_type",
        accessions,
    )
    return EffectivePortfolio(
        cik=cik,
        period=date.fromisoformat(base["period"]),
        filing_date=date.fromisoformat(max(f["filing_date"] for f in used)),
        accessions=accessions,
        positions=[Holding(**dict(row)) for row in rows],
        warnings=warnings,
    )
