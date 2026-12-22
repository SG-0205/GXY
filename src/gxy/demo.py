"""Données de démonstration tirées de l'historique git du projet, sans accès à EDGAR."""

from __future__ import annotations

import re
import sqlite3
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from gxy.config import Settings
from gxy.ingest import IngestReport, import_directory, seed_default_funds
from gxy.parser import FilingParseError, header_cik
from gxy.tickers import load_tickers

# Parents des deux commits qui ont retiré les rapports du dépôt.
DEMO_COMMITS = ("1abdce4^", "9ce55f6^")
# Vanguard Group, BlackRock Inc., Vanguard Personalized Indexing.
DEMO_CIKS = frozenset({"102909", "1364742", "1767306"})
_FOLDER = "xml_forms13f"
_FILE = re.compile(r"(\d{18})(-header)?\.xml")
_NO_HISTORY = (
    "Les rapports de démonstration sont dans l'historique git du projet, introuvable ici "
    "(archive ZIP, clone superficiel ou mauvais dossier) : lancez la commande à la racine "
    "d'un clone complet."
)


class DemoError(RuntimeError):
    """La démonstration ne peut pas être préparée."""


def _git(repo: Path, *arguments: str, input: bytes | None = None) -> bytes:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *arguments], input=input, capture_output=True, check=True
        ).stdout
    except FileNotFoundError:
        raise DemoError("La commande git est introuvable : installez git.") from None
    except subprocess.CalledProcessError:
        raise DemoError(_NO_HISTORY) from None


def _list_reports(repo: Path, commits: Sequence[str]) -> list[tuple[str, str, str]]:
    """`(accession à 18 chiffres, objet en-tête, objet table)` de chaque rapport complet."""
    files: dict[tuple[str, bool], str] = {}
    for commit in commits:
        listing = _git(repo, "ls-tree", "-r", "-z", "--full-tree", commit, "--", _FOLDER)
        for entry in listing.split(b"\0"):
            if not entry:
                continue
            meta, path = entry.split(b"\t", 1)
            name = path.rsplit(b"/", 1)[-1].decode("utf-8", "replace")
            if match := _FILE.fullmatch(name):
                files.setdefault((match[1], bool(match[2])), meta.split()[2].decode())
    return [
        (accession, header, files[accession, False])
        for (accession, is_header), header in sorted(files.items())
        if is_header and (accession, False) in files
    ]


def _read_blobs(repo: Path, names: Sequence[str]) -> list[bytes]:
    """Contenu de plusieurs objets git en un seul processus."""
    output = _git(repo, "cat-file", "--batch", input="".join(f"{n}\n" for n in names).encode())
    blobs, position = [], 0
    for _ in names:
        end = output.index(b"\n", position)
        size = int(output[position:end].split()[-1])
        blobs.append(output[end + 1 : end + 1 + size])
        position = end + size + 2
    return blobs


def extract_filings(repo: Path, destination: Path, commits: Sequence[str] = DEMO_COMMITS) -> int:
    """Écrit les rapports des fonds de démonstration et renvoie leur nombre.

    Les noms de dossiers de l'historique sont faux : seul le CIK de l'en-tête fait foi.
    """
    reports = _list_reports(repo, commits)
    headers = _read_blobs(repo, [header for _, header, _ in reports])
    wanted = []
    for (accession, _, table), header in zip(reports, headers, strict=True):
        try:
            cik = header_cik(header)
        except FilingParseError:
            continue
        if cik in DEMO_CIKS:
            wanted.append((cik, accession, header, table))
    if not wanted:
        raise DemoError(_NO_HISTORY)

    tables = _read_blobs(repo, [table for *_, table in wanted])
    for (cik, accession, header, _), table in zip(wanted, tables, strict=True):
        folder = destination / cik
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{accession}-header.xml").write_bytes(header)
        (folder / f"{accession}.xml").write_bytes(table)
    return len(wanted)


def load_demo(conn: sqlite3.Connection, settings: Settings, repo: Path) -> IngestReport:
    """Importe les rapports de démonstration ; un second passage les remplace."""
    seed_default_funds(conn)
    with tempfile.TemporaryDirectory(prefix="gxy-demo-") as folder:
        extract_filings(repo, Path(folder))
        return import_directory(
            conn, folder, json_dir=settings.json_dir, tickers=load_tickers(settings.ftd_path)
        )
