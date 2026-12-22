import sqlite3
from datetime import date

import pytest

from gxy import db
from gxy.funds import Fund
from gxy.parser import parse_filing
from helpers import make_header, make_table

FUND = Fund("42", "Demo", ("43",))
A, B = ("000000AA1", "000000BB2")


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "sub" / "gxy.db")
    db.upsert_fund(connection, FUND)
    yield connection
    connection.close()


def parsed(number, rows, filed, *, form="13F-HR", kind=None, amendment_no=None, cik="42"):
    header = make_header(
        cik=cik,
        form=form,
        amendment_type=kind,
        amendment_no=amendment_no,
        entries=len(rows),
        total=sum(r[1] for r in rows),
    )
    accession = f"0000000042-24-{number:06d}"
    return parse_filing(header, make_table(*rows), accession=accession, filing_date=filed)


def save(conn, filing, tickers=None):
    db.save_filing(conn, filing, fund_cik="42", tickers=tickers)


def values(portfolio):
    return {(h.cusip, h.put_call): h.value for h in portfolio.positions}


def test_schema(conn):
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    expected = {"funds", "filings", "positions", "securities", "prices", "price_coverage", "jobs"}
    assert expected <= tables
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO positions VALUES ('nope', 'nope', '', 'SH', 1, 1, '')")


def test_reconnect_keeps_data(conn, tmp_path):
    db.connect(tmp_path / "sub" / "gxy.db").close()
    assert db.list_funds(conn) == [FUND]
    assert db.get_fund(conn, "0000000042") == FUND
    assert db.get_fund(conn, "4") is None


def test_save_is_idempotent_and_keeps_known_tickers(conn):
    filing = parsed(1, [(A, 100, 2), (A, 50, 1, "Put")], "2024-05-10")
    save(conn, filing, {A: "AAA"})
    save(conn, filing)
    assert conn.execute("SELECT COUNT(*) FROM filings").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 2
    portfolio = db.effective_positions(conn, "42", "2024-03-31")
    assert values(portfolio) == {(A, ""): 100, (A, "PUT"): 50}
    assert {h.ticker for h in portfolio.positions} == {"AAA"}
    assert portfolio.positions[0].name == f"ISSUER {A}"
    assert db.filing_status(conn, filing.accession) == "parsed"


def test_save_is_transactional(conn):
    filing = parsed(1, [(A, 100, 2)], "2024-05-10")
    save(conn, filing)
    broken = filing.model_copy(update={"positions": filing.positions * 2})
    with pytest.raises(sqlite3.IntegrityError):
        save(conn, broken)
    assert values(db.effective_positions(conn, "42", "2024-03-31")) == {(A, ""): 100}


def test_restatement_replaces_and_new_holdings_add(conn):
    save(conn, parsed(1, [(A, 100, 2)], "2024-05-10"))
    save(conn, parsed(2, [(B, 10, 1)], "2024-05-20", form="13F-HR/A", kind="NEW HOLDINGS"))
    save(conn, parsed(3, [(A, 300, 3)], "2024-06-01", form="13F-HR/A", kind="RESTATEMENT"))
    save(
        conn, parsed(4, [(A, 7, 1), (B, 20, 1)], "2024-07-01", form="13F-HR/A", kind="NEW HOLDINGS")
    )

    latest = db.effective_positions(conn, "42", "2024-03-31")
    assert values(latest) == {(A, ""): 307, (B, ""): 20}
    assert latest.filing_date == date(2024, 7, 1)
    assert latest.accessions == ["0000000042-24-000003", "0000000042-24-000004"]

    early = db.effective_positions(conn, "42", "2024-03-31", as_of="2024-05-20")
    assert values(early) == {(A, ""): 100, (B, ""): 10}
    assert db.effective_positions(conn, "42", "2024-03-31", as_of="2024-05-09") is None
    assert db.effective_positions(conn, "42", "2023-12-31") is None


def test_same_day_restatement_wins_over_original(conn):
    save(conn, parsed(9, [(A, 100, 2)], "2024-05-10"))
    save(
        conn,
        parsed(2, [(A, 300, 3)], "2024-05-10", form="13F-HR/A", kind="RESTATEMENT", amendment_no=1),
    )
    assert values(db.effective_positions(conn, "42", "2024-03-31")) == {(A, ""): 300}


def test_successor_filings_belong_to_the_fund(conn):
    save(conn, parsed(1, [(A, 100, 2)], "2024-05-10", cik="43"))
    assert values(db.effective_positions(conn, "42", "2024-03-31")) == {(A, ""): 100}
    assert db.list_periods(conn, "42") == [date(2024, 3, 31)]


def test_periods_require_a_base_filing(conn):
    save(conn, parsed(1, [(A, 1, 1)], "2024-05-10", form="13F-HR/A", kind="NEW HOLDINGS"))
    assert db.list_periods(conn, "42") == []
    assert db.effective_positions(conn, "42", "2024-03-31") is None


def test_warnings_of_unused_and_failed_filings_surface(conn):
    save(conn, parsed(1, [(A, 100, 2)], "2024-05-10"))
    save(conn, parsed(2, [(B, 1, 1)], "2024-05-11", form="13F-HR/A"))
    db.record_filing_status(
        conn,
        accession="0000000042-24-000003",
        fund_cik="42",
        cik="42",
        form="13F-HR/A",
        filing_date="2024-05-12",
        period="2024-03-31",
        status="error",
        warnings=["XML illisible"],
    )
    portfolio = db.effective_positions(conn, "42", "2024-03-31")
    assert values(portfolio) == {(A, ""): 100}
    assert any("Amendement sans type" in w for w in portfolio.warnings)
    assert any("XML illisible" in w and "000003" in w for w in portfolio.warnings)
    before = db.effective_positions(conn, "42", "2024-03-31", as_of="2024-05-10")
    assert before.warnings == []


def test_a_failure_never_overwrites_a_parsed_filing(conn):
    filing = parsed(1, [(A, 100, 2)], "2024-05-10")
    save(conn, filing)
    db.record_filing_status(
        conn,
        accession=filing.accession,
        fund_cik="42",
        cik="42",
        form="13F-HR",
        filing_date="2024-05-10",
        period=None,
        status="error",
        warnings=["x"],
    )
    assert db.filing_status(conn, filing.accession) == "parsed"
