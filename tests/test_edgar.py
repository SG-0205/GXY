from datetime import date

import pytest
import requests

from gxy.config import MissingContactError
from gxy.edgar import EdgarClient, EdgarError, EdgarForbiddenError, Filing, NoXmlError
from helpers import make_header, make_table

CONTACT = "Demo demo@example.org"


class FakeResponse:
    def __init__(self, status=200, *, json=None, text="", headers=None):
        self.status_code = status
        self.headers = headers or {}
        self.content = text.encode()
        self._json = json

    def json(self):
        if self._json is None:
            raise ValueError("pas de JSON")
        return self._json


class FakeSession:
    """Sert des réponses par URL ; une liste est consommée dans l'ordre."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, *, headers, timeout):
        self.calls.append((url, headers, timeout))
        answer = self.routes[url]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeClock:
    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def client(routes, tmp_path, **kwargs):
    clock = FakeClock()
    session = FakeSession(routes)
    edgar = EdgarClient(
        session, CONTACT, raw_dir=tmp_path, clock=clock, sleep=clock.sleep, **kwargs
    )
    return edgar, session, clock


SUBMISSIONS = "https://data.sec.gov/submissions/CIK0000000042.json"
PAGE = "https://data.sec.gov/submissions/CIK0000000042-submissions-001.json"
ACC = "0000000042-24-000001"
TXT = f"https://www.sec.gov/Archives/edgar/data/42/000000004224000001/{ACC}.txt"
FILING = Filing("42", ACC, "13F-HR", date(2024, 5, 10), date(2024, 3, 31))


def block(*rows):
    accessions, forms, dates, reports = zip(*rows, strict=True)
    return {
        "accessionNumber": list(accessions),
        "form": list(forms),
        "filingDate": list(dates),
        "reportDate": list(reports),
    }


def full_text(*xml_documents):
    documents = "".join(
        f"<DOCUMENT>\n<TEXT>\n<XML>\n{xml}\n</XML>\n</TEXT>\n</DOCUMENT>\n" for xml in xml_documents
    )
    return f"<SEC-DOCUMENT>{ACC}.txt\n<SEC-HEADER>x</SEC-HEADER>\n{documents}</SEC-DOCUMENT>\n"


@pytest.mark.parametrize("contact", [None, "", "  "])
def test_missing_contact_fails_before_any_request(contact):
    session = FakeSession({})
    with pytest.raises(MissingContactError):
        EdgarClient(session, contact)
    assert session.calls == []


def test_list_filings_merges_all_pages(tmp_path):
    recent = block(
        (ACC, "13F-HR", "2024-05-10", "2024-03-31"),
        ("0000000042-24-000002", "10-K", "2024-03-01", "2023-12-31"),
        ("0000000042-24-000003", "13F-HR/A", "2024-06-01", "2024-03-31"),
        ("0000000042-24-000004", "13F-NT", "2024-06-01", "2024-03-31"),
    )
    page = block(
        (ACC, "13F-HR", "2024-05-10", "2024-03-31"),
        ("0000000042-14-000009", "13F-HR", "2014-05-10", "2014-03-31"),
    )
    routes = {
        SUBMISSIONS: FakeResponse(
            json={"filings": {"recent": recent, "files": [{"name": PAGE.rsplit("/", 1)[1]}]}}
        ),
        PAGE: FakeResponse(json=page),
    }
    edgar, session, _ = client(routes, tmp_path)
    filings = edgar.list_filings("0000000042")
    assert [f.accession for f in filings] == [
        "0000000042-14-000009",
        ACC,
        "0000000042-24-000003",
    ]
    assert filings[1] == FILING
    assert len(session.calls) == 2
    url, headers, timeout = session.calls[0]
    assert headers["User-Agent"] == f"GXY {CONTACT}"
    assert timeout > 0


def test_download_selects_documents_by_root_and_caches(tmp_path):
    header, table = make_header(), make_table(("000000AA1", 1, 1))
    text = full_text(
        '<?xml version="1.0"?>\n<ns1:informationTable xmlns:ns1="urn:x"/>',
        "<!-- outil -->\n" + header,
    )
    edgar, session, _ = client({TXT: FakeResponse(text=text)}, tmp_path)
    document = edgar.download(FILING)
    assert document.header_xml.endswith(header)
    assert "informationTable" in document.table_xml
    assert table not in document.header_xml
    cache = tmp_path / "42" / f"{ACC}.txt"
    assert cache.read_text(encoding="utf-8") == text
    assert list(cache.parent.iterdir()) == [cache]
    assert edgar.download(FILING) == document
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    "text", [full_text(), full_text(make_header())], ids=["sans-xml", "sans-table"]
)
def test_download_without_xml(tmp_path, text):
    edgar, _, _ = client({TXT: FakeResponse(text=text)}, tmp_path)
    with pytest.raises(NoXmlError):
        edgar.download(FILING)


@pytest.mark.parametrize(
    "text", ["<html>maintenance</html>", full_text().replace("</SEC-DOCUMENT>", "")]
)
def test_unexpected_or_truncated_response_is_not_cached(tmp_path, text):
    edgar, _, _ = client({TXT: FakeResponse(text=text)}, tmp_path)
    with pytest.raises(EdgarError):
        edgar.download(FILING)
    assert not (tmp_path / "42" / f"{ACC}.txt").exists()


def test_rate_limit(tmp_path):
    empty = FakeResponse(json={"filings": {"recent": {}, "files": []}})
    edgar, _, clock = client({SUBMISSIONS: empty}, tmp_path, max_rps=4)
    edgar.list_filings("42")
    assert clock.sleeps == []
    clock.now += 0.1
    edgar.list_filings("42")
    assert clock.sleeps == [pytest.approx(0.15)]


def test_retries_with_backoff(tmp_path):
    routes = {
        SUBMISSIONS: [
            FakeResponse(429, headers={"Retry-After": "7"}),
            FakeResponse(503),
            requests.ConnectionError("coupé"),
            FakeResponse(json={"filings": {"recent": {}}}),
        ]
    }
    edgar, session, clock = client(routes, tmp_path)
    assert edgar.list_filings("42") == []
    assert len(session.calls) == 4
    assert clock.sleeps == [7, 2, 4]


def test_retries_are_bounded(tmp_path):
    edgar, session, _ = client({SUBMISSIONS: FakeResponse(500)}, tmp_path, max_retries=2)
    with pytest.raises(EdgarError, match="500"):
        edgar.list_filings("42")
    assert len(session.calls) == 3


@pytest.mark.parametrize(
    ("status", "error", "message"),
    [(403, EdgarForbiddenError, "GXY_SEC_CONTACT"), (404, EdgarError, "404")],
)
def test_client_errors_are_not_retried(tmp_path, status, error, message):
    edgar, session, _ = client({SUBMISSIONS: FakeResponse(status)}, tmp_path)
    with pytest.raises(error, match=message) as raised:
        edgar.list_filings("42")
    assert CONTACT not in str(raised.value)
    assert len(session.calls) == 1
