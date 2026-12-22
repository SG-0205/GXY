"""Correspondance CUSIP -> ticker à partir de la liste des « fails-to-deliver » de la SEC."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=4)
def load_tickers(path: Path | str) -> dict[str, str]:
    """Table `{cusip: ticker}`, lue une seule fois par chemin. Ne pas modifier le résultat."""
    tickers: dict[str, str] = {}
    with open(path, encoding="utf-8", errors="replace") as lines:
        next(lines, None)  # en-tête
        for line in lines:
            fields = line.split("|")
            if len(fields) > 1 and fields[1].strip():
                tickers[fields[0].strip().upper()] = fields[1].strip().upper()
    return tickers
