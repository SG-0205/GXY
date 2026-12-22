"""Modèles d'un rapport 13F-HR analysé. Montants en dollars entiers."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

_ACCESSION = re.compile(r"(\d{10})-?(\d{2})-?(\d{6})")


def normalize_accession(value: str) -> str:
    """Forme canonique `0001104659-24-059892`, avec ou sans tirets en entrée."""
    match = _ACCESSION.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Numéro d'accession invalide : {value!r}")
    return "-".join(match.groups())


class Position(BaseModel):
    cusip: str = Field(pattern=r"^[0-9A-Z*@#]{9}$")
    name: str
    title_of_class: str
    put_call: Literal["", "PUT", "CALL"]
    share_type: Literal["SH", "PRN"]
    value: int = Field(ge=0)
    shares: int = Field(ge=0)


class ParsedFiling(BaseModel):
    accession: str
    cik: str
    manager_name: str
    form: str
    period: date
    filing_date: date
    is_amendment: bool
    amendment_type: Literal["RESTATEMENT", "NEW HOLDINGS"] | None = None
    amendment_no: int | None = None
    positions: list[Position]
    warnings: list[str] = []
    declared_entry_total: int | None = None
    declared_value_total: int | None = None
