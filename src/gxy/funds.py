"""Registre des fonds suivis et annuaire des CIK."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def normalize_cik(value: str | int) -> str:
    """CIK en chaîne sans zéros de tête ; les CIK se comparent par égalité exacte."""
    text = str(value).strip()
    if not (text.isascii() and text.isdigit()) or len(text) > 10 or int(text) == 0:
        raise ValueError(f"CIK invalide : {value!r}")
    return str(int(text))


@dataclass(frozen=True)
class Fund:
    cik: str
    name: str
    successor_ciks: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "cik", normalize_cik(self.cik))
        successors = tuple(normalize_cik(c) for c in self.successor_ciks)
        object.__setattr__(self, "successor_ciks", successors)

    @property
    def all_ciks(self) -> tuple[str, ...]:
        return (self.cik, *self.successor_ciks)


DEFAULT_FUNDS: tuple[Fund, ...] = (
    Fund("1067983", "Berkshire Hathaway"),
    Fund("102909", "Vanguard Group"),
    # La nouvelle holding BlackRock dépose sous un autre CIK depuis fin 2024.
    Fund("1364742", "BlackRock", ("2012383",)),
    Fund("1350694", "Bridgewater Associates"),
    Fund("1037389", "Renaissance Technologies"),
    Fund("1336528", "Pershing Square"),
    Fund("1649339", "Scion Asset Management"),
    Fund("1767306", "Vanguard Personalized Indexing"),
)


class CikDirectory:
    """Contenu de CIK_LIST_FULL.txt (lignes `NOM:0001102909:`)."""

    def __init__(self, entries: list[tuple[str, str]]) -> None:
        self._entries = entries
        self._names: dict[str, list[str]] = {}
        for cik, name in entries:
            self._names.setdefault(cik, []).append(name)

    @classmethod
    def load(cls, path: Path | str) -> CikDirectory:
        entries = []
        with open(path, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                # Les noms peuvent contenir « : » : on découpe par la droite.
                parts = line.rstrip().rsplit(":", 2)
                if len(parts) == 3 and parts[1].isdigit() and int(parts[1]):
                    entries.append((str(int(parts[1])), parts[0]))
        return cls(entries)

    def __contains__(self, cik: object) -> bool:
        return normalize_cik(str(cik)) in self._names

    def names(self, cik: str | int) -> list[str]:
        return list(self._names.get(normalize_cik(cik), []))

    def search(self, query: str, limit: int = 20) -> list[tuple[str, str]]:
        """Candidats `(cik, nom)` dont le nom contient `query` ; ne choisit jamais seul."""
        needle = query.strip().casefold()
        found: list[tuple[str, str]] = []
        if not needle:
            return found
        seen = set()
        for cik, name in self._entries:
            if needle in name.casefold() and cik not in seen:
                seen.add(cik)
                found.append((cik, name))
                if len(found) >= limit:
                    break
        return found


@lru_cache(maxsize=4)
def load_cik_directory(path: Path | str) -> CikDirectory:
    """Annuaire chargé une seule fois par chemin."""
    return CikDirectory.load(path)
