"""Analyse des deux documents XML d'un rapport 13F : en-tête et table des positions."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from statistics import median
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from gxy.funds import normalize_cik
from gxy.models import ParsedFiling, Position, normalize_accession

# Les dépôts antérieurs à cette date expriment les valeurs en milliers de dollars.
DOLLAR_UNIT_DATE = date(2023, 1, 3)
_CUSIP = re.compile(r"[0-9A-Z*@#]{1,9}")
# Hors de ces bornes, le prix implicite médian trahit probablement une erreur d'unité.
_PRICE_BOUNDS = (1, 2000)
_MIN_PRICED = 3


class FilingParseError(ValueError):
    """Document XML illisible ou incohérent."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(element: Element | None, *path: str) -> Element | None:
    for name in path:
        if element is None:
            return None
        element = next((c for c in element if _local(c.tag) == name), None)
    return element


def _text(element: Element | None, *path: str) -> str:
    found = _child(element, *path)
    return (found.text or "").strip() if found is not None else ""


def _integer(text: str, label: str) -> int:
    try:
        number = Decimal(text.replace(",", ""))
        if number != number.to_integral_value() or number < 0:
            raise InvalidOperation
    except InvalidOperation:
        raise FilingParseError(f"{label} : entier positif attendu, reçu {text!r}") from None
    return int(number)


def _root(xml: str | bytes, expected: str) -> Element:
    xml = (
        xml.lstrip("\ufeff \t\r\n") if isinstance(xml, str) else xml.lstrip(b"\xef\xbb\xbf \t\r\n")
    )
    try:
        root = SafeET.fromstring(xml, forbid_dtd=True)
    except (ParseError, DefusedXmlException) as error:
        raise FilingParseError(f"XML illisible ({expected}) : {error}") from error
    if _local(root.tag) != expected:
        raise FilingParseError(f"Racine XML {expected} attendue, reçu {_local(root.tag)}")
    return root


def header_cik(header_xml: str | bytes) -> str:
    """CIK du déposant tel qu'écrit dans l'en-tête."""
    header = _root(header_xml, "edgarSubmission")
    try:
        return normalize_cik(
            _text(header, "headerData", "filerInfo", "filer", "credentials", "cik")
        )
    except ValueError as error:
        raise FilingParseError(str(error)) from error


def parse_filing(
    header_xml: str | bytes,
    table_xml: str | bytes,
    *,
    accession: str,
    filing_date: date | str,
) -> ParsedFiling:
    """Analyse un rapport ; les anomalies non bloquantes vont dans `warnings`."""
    header = _root(header_xml, "edgarSubmission")
    table = _root(table_xml, "informationTable")
    if isinstance(filing_date, str):
        filing_date = date.fromisoformat(filing_date)
    factor = 1000 if filing_date < DOLLAR_UNIT_DATE else 1

    form = _text(header, "headerData", "submissionType")
    cover = _child(header, "formData", "coverPage")
    filer = _child(header, "headerData", "filerInfo")
    cik = header_cik(header_xml)
    period_text = _text(filer, "periodOfReport") or _text(cover, "reportCalendarOrQuarter")
    try:
        period = datetime.strptime(period_text, "%m-%d-%Y").date()
    except ValueError:
        raise FilingParseError(f"Période illisible : {period_text!r}") from None

    warnings: list[str] = []
    is_amendment = form.endswith("/A") or _text(cover, "isAmendment").lower() == "true"
    amendment_type = None
    amendment_no = None
    if is_amendment:
        declared_type = " ".join(_text(cover, "amendmentInfo", "amendmentType").upper().split())
        if declared_type in ("RESTATEMENT", "NEW HOLDINGS"):
            amendment_type = declared_type
        else:
            warnings.append("Amendement sans type reconnu : ses positions ne sont pas utilisées.")
        number = _text(cover, "amendmentNo")
        amendment_no = int(number) if number.isdigit() else None

    positions, row_count, raw_total = _positions(table, factor, warnings)

    summary = _child(header, "formData", "summaryPage")
    entries_text = _text(summary, "tableEntryTotal")
    total_text = _text(summary, "tableValueTotal")
    declared_entries = _integer(entries_text, "tableEntryTotal") if entries_text else None
    declared_total = _integer(total_text, "tableValueTotal") if total_text else None
    if declared_entries is None or declared_total is None:
        warnings.append("Totaux absents de l'en-tête : contrôle de cohérence incomplet.")
    if declared_entries is not None and declared_entries != row_count:
        warnings.append(
            f"Nombre de lignes : {row_count} dans la table, {declared_entries} dans l'en-tête."
        )
    # Chaque ligne est arrondie : une demi-unité d'écart par ligne reste légitime.
    if declared_total is not None and abs(declared_total - raw_total) > row_count / 2:
        warnings.append(
            f"Valeur totale : {raw_total * factor} $ dans la table, "
            f"{declared_total * factor} $ dans l'en-tête."
        )
    _check_price(positions, warnings)

    return ParsedFiling(
        accession=normalize_accession(accession),
        cik=cik,
        manager_name=_text(cover, "filingManager", "name"),
        form=form,
        period=period,
        filing_date=filing_date,
        is_amendment=is_amendment,
        amendment_type=amendment_type,
        amendment_no=amendment_no,
        positions=positions,
        warnings=warnings,
        declared_entry_total=declared_entries,
        declared_value_total=None if declared_total is None else declared_total * factor,
    )


def _positions(table: Element, factor: int, warnings: list[str]) -> tuple[list[Position], int, int]:
    """Agrège par (cusip, put_call, share_type). Renvoie aussi les totaux bruts de la table."""
    merged: dict[tuple[str, str, str], dict] = {}
    row_count = raw_total = padded = excluded = excluded_value = 0
    for row in table:
        if _local(row.tag) != "infoTable":
            continue
        row_count += 1
        value = _integer(_text(row, "value"), f"Ligne {row_count}, value")
        raw_total += value
        shares = _integer(_text(row, "shrsOrPrnAmt", "sshPrnamt"), f"Ligne {row_count}, sshPrnamt")
        share_type = _text(row, "shrsOrPrnAmt", "sshPrnamtType").upper()
        put_call = _text(row, "putCall").upper()
        if share_type not in ("SH", "PRN") or put_call not in ("", "PUT", "CALL"):
            raise FilingParseError(
                f"Ligne {row_count} : type inconnu ({share_type!r}, {put_call!r})"
            )
        cusip = _text(row, "cusip").upper()
        if not _CUSIP.fullmatch(cusip):
            excluded += 1
            excluded_value += value * factor
            continue
        if len(cusip) < 9:
            padded += 1
            cusip = cusip.zfill(9)
        position = merged.setdefault(
            (cusip, put_call, share_type),
            {
                "cusip": cusip,
                "put_call": put_call,
                "share_type": share_type,
                "name": _text(row, "nameOfIssuer"),
                "title_of_class": _text(row, "titleOfClass"),
                "value": 0,
                "shares": 0,
            },
        )
        position["value"] += value * factor
        position["shares"] += shares
    if padded:
        warnings.append(f"{padded} ligne(s) au CUSIP trop court, complété(s) par des zéros.")
    if excluded:
        warnings.append(f"{excluded} ligne(s) au CUSIP invalide, exclue(s) ({excluded_value} $).")
    return [Position(**p) for p in merged.values()], row_count, raw_total


def _check_price(positions: list[Position], warnings: list[str]) -> None:
    prices = [
        p.value / p.shares
        for p in positions
        if p.share_type == "SH" and not p.put_call and p.shares
    ]
    if len(prices) < _MIN_PRICED:
        return
    middle = median(prices)
    low, high = _PRICE_BOUNDS
    if not low <= middle <= high:
        warnings.append(
            f"Prix implicite médian de {middle:.2f} $ : unité des valeurs probablement fausse."
        )
