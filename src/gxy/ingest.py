"""Collecte depuis EDGAR et import hors ligne de rapports XML."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from gxy import db
from gxy.edgar import EdgarClient, EdgarForbiddenError, NoXmlError
from gxy.funds import DEFAULT_FUNDS, Fund, normalize_cik
from gxy.models import normalize_accession
from gxy.parser import parse_filing

# (rapports traités, total, message)
ProgressCallback = Callable[[int, int, str], None]
_XML_NAME = re.compile(r"(\d{18})(-header)?\.xml")


@dataclass
class IngestReport:
    parsed: int = 0
    skipped: int = 0
    errors: int = 0
    messages: list[str] = field(default_factory=list)


def seed_default_funds(conn: sqlite3.Connection) -> None:
    """Inscrit les fonds par défaut absents de la base."""
    for fund in DEFAULT_FUNDS:
        if db.get_fund(conn, fund.cik) is None:
            db.upsert_fund(conn, fund)


def ingest_fund(
    conn: sqlite3.Connection,
    client: EdgarClient,
    fund: Fund,
    *,
    limit: int | None = None,
    tickers: Mapping[str, str] | None = None,
    on_progress: ProgressCallback | None = None,
) -> IngestReport:
    """Collecte les rapports d'un fonds et de ses successeurs (`limit` : les plus récents).

    Un rapport en erreur n'arrête pas les autres. Un refus 403 ou un échec de la liste
    des rapports est propagé à l'appelant.
    """
    if limit is not None and limit < 1:
        raise ValueError("La limite doit être un entier positif.")
    db.upsert_fund(conn, fund)
    found = {f.accession: f for cik in fund.all_ciks for f in client.list_filings(cik)}
    filings = sorted(found.values(), key=lambda f: (f.filing_date, f.accession))
    if limit is not None:
        filings = filings[-limit:]

    report = IngestReport()
    progress = on_progress or (lambda done, total, message: None)
    progress(0, len(filings), f"{fund.name} : {len(filings)} rapport(s) à traiter")
    for done, filing in enumerate(filings, start=1):
        label = f"{fund.name} {filing.accession} ({filing.form}, {filing.filing_date})"
        try:
            document = client.download(filing)
            parsed = parse_filing(
                document.header_xml,
                document.table_xml,
                accession=filing.accession,
                filing_date=filing.filing_date,
            )
            if parsed.cik != filing.cik:
                raise ValueError(f"l'en-tête porte le CIK {parsed.cik}, attendu {filing.cik}")
            db.save_filing(conn, parsed, fund_cik=fund.cik, tickers=tickers)
        except EdgarForbiddenError:
            raise
        except Exception as error:
            status = "skipped" if isinstance(error, NoXmlError) else "error"
            db.record_filing_status(
                conn,
                accession=filing.accession,
                fund_cik=fund.cik,
                cik=filing.cik,
                form=filing.form,
                filing_date=filing.filing_date,
                period=filing.period,
                status=status,
                warnings=[str(error)],
            )
            if status == "skipped":
                report.skipped += 1
                message = f"{label} : ignoré, {error}"
            else:
                report.errors += 1
                message = f"{label} : erreur, {error}"
        else:
            report.parsed += 1
            message = f"{label} : importé, {len(parsed.positions)} position(s)"
            if parsed.warnings:
                message += f", {len(parsed.warnings)} avertissement(s)"
        report.messages.append(message)
        progress(done, len(filings), message)
    return report


@dataclass(frozen=True)
class _Entry:
    cik: str
    name: str
    form: str
    filing_date: str
    period: str | None


def _read_index(json_dir: Path, report: IngestReport) -> dict[str, _Entry]:
    """Dates de dépôt tirées des réponses « submissions » (une par ligne)."""
    index: dict[str, _Entry] = {}
    for path in sorted(json_dir.glob("*.json")):
        with open(path, encoding="utf-8") as lines:
            for number, line in enumerate(lines, start=1):
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                    recent = data["filings"]["recent"]
                    cik = normalize_cik(data["cik"])
                    size = len(recent["accessionNumber"])
                    for accession, filed, form, period in zip(
                        recent["accessionNumber"],
                        recent["filingDate"],
                        recent["form"],
                        recent.get("reportDate") or [None] * size,
                        strict=True,
                    ):
                        index[normalize_accession(accession)] = _Entry(
                            cik, data.get("name") or f"CIK {cik}", form, filed, period or None
                        )
                except (ValueError, KeyError, TypeError, AttributeError) as error:
                    report.messages.append(f"{path.name}, ligne {number} illisible : {error}")
    return index


def _resolve_fund(conn: sqlite3.Connection, cik: str, name: str) -> Fund:
    """Fonds suivi auquel rattacher un déposant, créé au besoin."""
    known = db.list_funds(conn)
    for fund in (*known, *DEFAULT_FUNDS):
        if fund.cik == cik:
            break
    else:
        fund = next(
            (f for f in (*known, *DEFAULT_FUNDS) if cik in f.successor_ciks), Fund(cik, name)
        )
    if db.get_fund(conn, fund.cik) is None:
        db.upsert_fund(conn, fund)
    return fund


def import_directory(
    conn: sqlite3.Connection,
    directory: Path | str,
    *,
    json_dir: Path | str = Path("json_data"),
    tickers: Mapping[str, str] | None = None,
    on_progress: ProgressCallback | None = None,
) -> IngestReport:
    """Importe les couples `<accession18>.xml` + `<accession18>-header.xml` d'un dossier."""
    directory = Path(directory)
    if not directory.is_dir():
        raise NotADirectoryError(f"Dossier introuvable : {directory}")
    report = IngestReport()
    index = _read_index(Path(json_dir), report)

    pairs: dict[tuple[Path, str], dict[bool, Path]] = {}
    for path in sorted(directory.rglob("*.xml")):
        if match := _XML_NAME.fullmatch(path.name):
            pairs.setdefault((path.parent, match[1]), {})[bool(match[2])] = path

    progress = on_progress or (lambda done, total, message: None)
    progress(0, len(pairs), f"{len(pairs)} rapport(s) à importer")
    for done, ((_, stem), files) in enumerate(pairs.items(), start=1):
        message = _import_pair(conn, normalize_accession(stem), files, index, tickers, report)
        report.messages.append(message)
        progress(done, len(pairs), message)
    return report


def _import_pair(
    conn: sqlite3.Connection,
    accession: str,
    files: dict[bool, Path],
    index: dict[str, _Entry],
    tickers: Mapping[str, str] | None,
    report: IngestReport,
) -> str:
    entry = index.get(accession)
    refusal = None
    if True not in files:
        refusal = "fichier d'en-tête (-header.xml) absent"
    elif False not in files:
        refusal = "table des positions absente"
    elif entry is None:
        refusal = "date de dépôt introuvable dans les fichiers JSON"
    if refusal:
        report.errors += 1
        return f"{accession} : refusé, {refusal}"

    try:
        parsed = parse_filing(
            files[True].read_bytes(),
            files[False].read_bytes(),
            accession=accession,
            filing_date=entry.filing_date,
        )
        if parsed.cik != entry.cik:
            raise ValueError(f"l'en-tête porte le CIK {parsed.cik}, l'index le CIK {entry.cik}")
        fund = _resolve_fund(conn, parsed.cik, parsed.manager_name or entry.name)
        db.save_filing(conn, parsed, fund_cik=fund.cik, tickers=tickers)
    except Exception as error:
        fund = _resolve_fund(conn, entry.cik, entry.name)
        db.record_filing_status(
            conn,
            accession=accession,
            fund_cik=fund.cik,
            cik=entry.cik,
            form=entry.form,
            filing_date=entry.filing_date,
            period=entry.period,
            status="error",
            warnings=[str(error)],
        )
        report.errors += 1
        return f"{accession} : erreur, {error}"
    report.parsed += 1
    message = f"{fund.name} {accession} : importé, {len(parsed.positions)} position(s)"
    if parsed.warnings:
        message += f", {len(parsed.warnings)} avertissement(s)"
    return message
