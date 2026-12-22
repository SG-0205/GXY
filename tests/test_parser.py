from datetime import date

import pytest

from gxy.models import normalize_accession
from gxy.parser import FilingParseError, parse_filing
from helpers import make_header, make_table, read_fixture

ACC = "0000000042-24-000001"


def parse(header, table, filing_date="2024-05-10", accession=ACC):
    return parse_filing(header, table, accession=accession, filing_date=filing_date)


def by_key(parsed):
    return {(p.cusip, p.put_call, p.share_type): p for p in parsed.positions}


def test_fixture_with_prefixed_namespace_is_aggregated():
    parsed = parse(read_fixture("header.xml"), read_fixture("table.xml"))
    assert (parsed.accession, parsed.cik, parsed.form) == (ACC, "42", "13F-HR")
    assert parsed.manager_name == "DEMO CAPITAL"
    assert parsed.period == date(2024, 3, 31)
    assert parsed.filing_date == date(2024, 5, 10)
    assert not parsed.is_amendment and parsed.amendment_type is None
    assert (parsed.declared_entry_total, parsed.declared_value_total) == (5, 2350)
    positions = by_key(parsed)
    assert set(positions) == {
        ("000000AA1", "", "SH"),
        ("000000AA1", "CALL", "SH"),
        ("000000AA1", "PUT", "SH"),
        ("000000BB2", "", "PRN"),
    }
    stock = positions["000000AA1", "", "SH"]
    assert (stock.value, stock.shares, stock.name, stock.title_of_class) == (
        1500,
        30,
        "ALPHA INC",
        "COM",
    )
    assert parsed.warnings == []


def test_leading_blank_lines_and_bytes_are_accepted():
    header = ("\n\n" + read_fixture("header.xml")).encode()
    assert len(parse(header, "\n" + read_fixture("table.xml")).positions) == 4


@pytest.mark.parametrize(("filing_date", "factor"), [("2023-01-02", 1000), ("2023-01-03", 1)])
def test_unit_depends_on_filing_date(filing_date, factor):
    header = make_header(period="09-30-2022", entries=1, total=50)
    parsed = parse(
        header, make_table(("000000AA1", 50, 1000 if factor == 1000 else 1)), filing_date
    )
    assert parsed.positions[0].value == 50 * factor
    assert parsed.declared_value_total == 50 * factor


def test_row_count_and_total_mismatches_warn():
    header = make_header(entries=3, total=999)
    warnings = parse(header, make_table(("000000AA1", 100, 2))).warnings
    assert any("lignes" in w and "3" in w for w in warnings)
    assert any("999" in w for w in warnings)


def test_missing_declared_totals_warn():
    warnings = parse(make_header(), make_table(("000000AA1", 100, 2))).warnings
    assert any("en-tête" in w for w in warnings)


@pytest.mark.parametrize(
    ("value", "filing_date", "suspicious"),
    [
        (50, "2024-05-10", False),
        (50, "2022-05-10", True),  # dollars déclarés avant 2023 : multipliés à tort
        (0, "2024-05-10", True),  # milliers déclarés après 2023
    ],
)
def test_implausible_median_price_warns(value, filing_date, suspicious):
    shares = 1 if value else 1000
    rows = [(f"00000000{i}", value or 1, shares) for i in range(1, 6)]
    total = sum(r[1] for r in rows)
    parsed = parse(make_header(entries=5, total=total), make_table(*rows), filing_date)
    assert any("unité" in w for w in parsed.warnings) is suspicious


def test_short_cusip_is_padded_with_warning_and_bad_cusip_excluded():
    table = make_table(("375204", 100, 2), ("BAD CUSIP!", 100, 2))
    parsed = parse(make_header(entries=2, total=200), table)
    assert [p.cusip for p in parsed.positions] == ["000375204"]
    assert any("complété" in w for w in parsed.warnings)
    assert any("exclue" in w for w in parsed.warnings)


@pytest.mark.parametrize(
    ("declared", "expected"),
    [("RESTATEMENT", "RESTATEMENT"), ("NEW HOLDINGS", "NEW HOLDINGS"), (None, None)],
)
def test_amendments(declared, expected):
    header = make_header(
        form="13F-HR/A", amendment_type=declared, amendment_no=2, entries=1, total=100
    )
    parsed = parse(header, make_table(("000000AA1", 100, 2)))
    assert parsed.is_amendment and parsed.amendment_type == expected
    assert parsed.amendment_no == 2
    assert bool(parsed.warnings) is (declared is None)


@pytest.mark.parametrize(
    ("header", "table"),
    [
        ("<oops", make_table(("000000AA1", 1, 1))),
        (make_header(), "<notATable/>"),
        (make_header(), make_table(("000000AA1", "abc", 1))),
        (make_header(), make_table(("000000AA1", 1, 1, None, "XX"))),
        (make_header(period="31/03/2024"), make_table(("000000AA1", 1, 1))),
        (
            '<!DOCTYPE x [<!ENTITY a "aaaa">]>' + make_header(name="&a;"),
            make_table(("000000AA1", 1, 1)),
        ),
    ],
)
def test_invalid_input_raises(header, table):
    with pytest.raises(FilingParseError):
        parse(header, table)


def test_normalize_accession():
    assert normalize_accession("000110465924059892") == "0001104659-24-059892"
    assert normalize_accession("0001104659-24-059892") == "0001104659-24-059892"
    with pytest.raises(ValueError):
        normalize_accession("123")


@pytest.mark.parametrize(("declared", "warns"), [(201, False), (199, False), (202, True)])
def test_total_tolerates_only_per_row_rounding(declared, warns):
    """Chaque ligne est arrondie : l'écart légitime est d'au plus une demi-unité par ligne."""
    table = make_table(("000000AA1", 100, 2), ("000000BB2", 100, 2))
    warnings = parse(make_header(entries=2, total=declared), table).warnings
    assert any("Valeur totale" in w for w in warnings) is warns
