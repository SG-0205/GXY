"""Client EDGAR : liste et télécharge les rapports 13F-HR d'un déposant."""

from __future__ import annotations

import os
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import ParseError

import requests
from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from gxy.config import MissingContactError
from gxy.funds import normalize_cik
from gxy.models import normalize_accession

DATA_URL = "https://data.sec.gov/submissions"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data"
FORMS = ("13F-HR", "13F-HR/A")
_XML_BLOCK = re.compile(r"<XML>(.*?)</XML>", re.DOTALL)
_MAX_RETRY_AFTER = 600.0


class EdgarError(Exception):
    """Échec d'une requête ou réponse inexploitable."""


class EdgarForbiddenError(EdgarError):
    """EDGAR refuse l'accès (403) : inutile d'insister."""


class NoXmlError(EdgarError):
    """Le rapport ne contient pas les documents XML attendus."""


@dataclass(frozen=True)
class Filing:
    cik: str
    accession: str
    form: str
    filing_date: date
    period: date | None


@dataclass(frozen=True)
class Document:
    header_xml: str
    table_xml: str


class EdgarClient:
    def __init__(
        self,
        session: requests.Session | None,
        contact: str | None,
        max_rps: float = 5,
        *,
        raw_dir: Path | str = Path("data/raw"),
        timeout: float = 30,
        max_retries: int = 4,
        backoff: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not contact or not contact.strip():
            raise MissingContactError
        self._session = session if session is not None else requests.Session()
        self._headers = {
            "User-Agent": f"GXY {contact.strip()}",
            "Accept-Encoding": "gzip, deflate",
        }
        self._interval = 1 / max_rps
        self._raw_dir = Path(raw_dir)
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff = backoff
        self._clock = clock
        self._sleep = sleep
        self._last_request: float | None = None

    def list_filings(self, cik: str | int) -> list[Filing]:
        """Tous les 13F-HR et 13F-HR/A du CIK, du plus ancien au plus récent."""
        cik = normalize_cik(cik)
        submissions = self._get_json(f"{DATA_URL}/CIK{cik.zfill(10)}.json")
        try:
            filings = submissions["filings"]
            blocks = [filings["recent"]]
            for page in filings.get("files", []):
                blocks.append(self._get_json(f"{DATA_URL}/{page['name']}"))
            found: dict[str, Filing] = {}
            for block in blocks:
                for accession, form, filed, period in zip(
                    block.get("accessionNumber", []),
                    block.get("form", []),
                    block.get("filingDate", []),
                    block.get("reportDate", []),
                    strict=True,
                ):
                    if form not in FORMS:
                        continue
                    accession = normalize_accession(accession)
                    found[accession] = Filing(
                        cik,
                        accession,
                        form,
                        date.fromisoformat(filed),
                        date.fromisoformat(period) if period else None,
                    )
        except (KeyError, TypeError, AttributeError, ValueError) as error:
            raise EdgarError(f"Index EDGAR inattendu pour le CIK {cik} : {error}") from error
        return sorted(found.values(), key=lambda f: (f.filing_date, f.accession))

    def download(self, filing: Filing) -> Document:
        """XML d'en-tête et table d'un rapport, depuis le cache ou une seule requête."""
        cik = normalize_cik(filing.cik)
        accession = normalize_accession(filing.accession)
        cache = self._raw_dir / cik / f"{accession}.txt"
        if cache.exists():
            text = cache.read_text(encoding="utf-8")
        else:
            url = f"{ARCHIVES_URL}/{cik}/{accession.replace('-', '')}/{accession}.txt"
            text = _decode(self._get(url).content)
            if "<SEC-DOCUMENT>" not in text or "</SEC-DOCUMENT>" not in text:
                raise EdgarError(f"Réponse inattendue ou tronquée pour le rapport {accession}.")
            _write_atomic(cache, text)
        return _split(text, accession)

    def _get_json(self, url: str) -> dict:
        response = self._get(url)
        try:
            return response.json()
        except ValueError as error:
            raise EdgarError(f"JSON illisible : {url}") from error

    def _get(self, url: str):
        for attempt in range(self._max_retries + 1):
            self._throttle()
            delay = self._backoff * 2**attempt
            try:
                response = self._session.get(url, headers=self._headers, timeout=self._timeout)
            except requests.RequestException as error:
                failure = f"erreur réseau ({type(error).__name__})"
            else:
                status = response.status_code
                if status == 200:
                    return response
                if status == 403:
                    raise EdgarForbiddenError(
                        f"EDGAR refuse l'accès (403) à {url}. Vérifiez que GXY_SEC_CONTACT "
                        "contient un nom et une adresse valides ; si le débit autorisé a été "
                        "dépassé, patientez une dizaine de minutes."
                    )
                failure = f"HTTP {status}"
                if status != 429 and status < 500:
                    raise EdgarError(f"{failure} : {url}")
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = min(float(retry_after), _MAX_RETRY_AFTER)
            if attempt < self._max_retries:
                self._sleep(delay)
        raise EdgarError(f"Abandon après {self._max_retries + 1} essais, {failure} : {url}")

    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self._last_request + self._interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _root_name(xml: str) -> str | None:
    try:
        _, root = next(SafeET.iterparse(BytesIO(xml.encode()), events=("start",), forbid_dtd=True))
    except (ParseError, DefusedXmlException, StopIteration):
        return None
    return root.tag.rsplit("}", 1)[-1]


def _split(text: str, accession: str) -> Document:
    found: dict[str, list[str]] = {"edgarSubmission": [], "informationTable": []}
    for block in _XML_BLOCK.findall(text):
        block = block.strip()
        name = _root_name(block)
        if name in found:
            found[name].append(block)
    headers, tables = found["edgarSubmission"], found["informationTable"]
    if not headers or not tables:
        raise NoXmlError(f"Rapport {accession} sans en-tête ou table XML exploitable.")
    if len(headers) > 1 or len(tables) > 1:
        raise EdgarError(f"Rapport {accession} : plusieurs en-têtes ou tables XML.")
    return Document(headers[0], tables[0])
