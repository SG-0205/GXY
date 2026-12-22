import json
from datetime import date

import pytest

from gxy import db
from gxy.edgar import Document, EdgarError, EdgarForbiddenError, Filing, NoXmlError
from gxy.funds import Fund
from gxy.ingest import import_directory, ingest_fund
from helpers import make_header, make_table

FUND = Fund("42", "Demo", ("43",))


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "gxy.db")
    yield connection
    connection.close()


def filing(number, filed, cik="42", period=date(2024, 3, 31)):
    return Filing(cik, f"0000000042-24-{number:06d}", "13F-HR", date.fromisoformat(filed), period)


def document(cik="42", **kwargs):
    return Document(
        make_header(cik=cik, entries=1, total=100, **kwargs), make_table(("000000AA1", 100, 2))
    )


class FakeClient:
    def __init__(self, filings, documents):
        self.filings = filings
        self.documents = documents
        self.downloaded = []

    def list_filings(self, cik):
        return [f for f in self.filings if f.cik == cik]

    def download(self, item):
        self.downloaded.append(item.accession)
        answer = self.documents.get(item.accession, document(item.cik))
        if isinstance(answer, Exception):
            raise answer
        return answer


def statuses(conn):
    return [r[0] for r in conn.execute("SELECT status FROM filings ORDER BY accession")]


def test_ingest_continues_after_errors(conn):
    filings = [filing(1, "2024-05-01"), filing(2, "2024-05-02"), filing(3, "2024-05-03", "43")]
    client = FakeClient(
        filings,
        {filings[0].accession: EdgarError("panne"), filings[1].accession: NoXmlError("sans XML")},
    )
    progress = []
    report = ingest_fund(
        conn, client, FUND, tickers={"000000AA1": "AAA"}, on_progress=lambda *a: progress.append(a)
    )
    assert (report.parsed, report.skipped, report.errors) == (1, 1, 1)
    assert statuses(conn) == ["error", "skipped", "parsed"]
    assert [p[:2] for p in progress] == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert any("panne" in m for m in report.messages)
    portfolio = db.effective_positions(conn, "42", "2024-03-31")
    assert portfolio.positions[0].ticker == "AAA"
    assert db.get_fund(conn, "42") == FUND


def test_ingest_limit_takes_the_most_recent(conn):
    filings = [filing(1, "2024-05-01"), filing(2, "2024-05-03", "43"), filing(3, "2024-05-02")]
    client = FakeClient(filings, {})
    ingest_fund(conn, client, FUND, limit=2)
    assert client.downloaded == [filings[2].accession, filings[1].accession]


def test_ingest_stops_on_403(conn):
    filings = [filing(1, "2024-05-01"), filing(2, "2024-05-02")]
    client = FakeClient(filings, {filings[0].accession: EdgarForbiddenError("403")})
    with pytest.raises(EdgarForbiddenError):
        ingest_fund(conn, client, FUND)
    assert len(client.downloaded) == 1


def test_ingest_rejects_a_header_of_another_filer(conn):
    filings = [filing(1, "2024-05-01")]
    client = FakeClient(filings, {filings[0].accession: document("999")})
    report = ingest_fund(conn, client, FUND)
    assert report.errors == 1
    assert statuses(conn) == ["error"]


@pytest.fixture
def offline(tmp_path):
    files, index = tmp_path / "xml" / "nested", tmp_path / "json"
    files.mkdir(parents=True)
    index.mkdir()
    recent = {
        "accessionNumber": ["0000000042-24-000001", "0000000042-24-000002"],
        "filingDate": ["2024-05-10", "2024-05-11"],
        "form": ["13F-HR", "13F-HR"],
    }
    line = json.dumps({"cik": "43", "filings": {"recent": recent}})
    (index / "DEMO.json").write_text(line + "\n", encoding="utf-8")

    def write(number, header=None, table=None):
        stem = f"0000000042240000{number:02d}"
        doc = document("43")
        if table is not False:
            (files / f"{stem}.xml").write_text(table or "\n" + doc.table_xml, encoding="utf-8")
        if header is not False:
            (files / f"{stem}-header.xml").write_text(
                header or "\n" + doc.header_xml, encoding="utf-8"
            )

    return tmp_path / "xml", index, write


def test_import_directory(conn, offline):
    root, index, write = offline
    write(1)
    write(2, table="<broken")
    write(3)  # date de dépôt inconnue
    report = import_directory(conn, root, json_dir=index)
    assert (report.parsed, report.skipped, report.errors) == (1, 0, 2)
    assert statuses(conn) == ["parsed", "error"]
    assert any("date de dépôt" in m and "000003" in m for m in report.messages)
    assert db.get_fund(conn, "43").name == "DEMO CAPITAL"
    assert db.effective_positions(conn, "43", "2024-03-31").filing_date == date(2024, 5, 10)


def test_import_attaches_successors_and_reports_incomplete_pairs(conn, offline):
    root, index, write = offline
    db.upsert_fund(conn, FUND)
    write(1)
    write(2, header=False)
    report = import_directory(conn, root, json_dir=index)
    assert (report.parsed, report.errors) == (1, 1)
    assert any("en-tête" in m for m in report.messages)
    assert db.effective_positions(conn, "42", "2024-03-31") is not None
    assert db.list_funds(conn) == [FUND]


def test_import_rejects_filer_mismatch_with_the_index(conn, offline):
    root, index, write = offline
    write(1, header=make_header(cik="7", entries=1, total=100))
    report = import_directory(conn, root, json_dir=index)
    assert (report.parsed, report.errors) == (0, 1)
