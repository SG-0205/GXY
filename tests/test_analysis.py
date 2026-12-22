from datetime import date

import pytest

from gxy import analysis, db
from helpers import add_filing

A, B, C, D = ("000000AA1", "000000BB2", "000000CC3", "000000DD4")
Q1, Q2, Q3, Q4 = "2023-03-31", "2023-06-30", "2023-09-30", "2023-12-31"


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "gxy.db")
    yield connection
    connection.close()


def test_period_summaries_count_equities_only(conn):
    add_filing(
        conn,
        Q1,
        "2023-05-10",
        [(A, 600, 6), (B, 400, 4), (A, 50, 1, "Put"), (C, 70, 70, None, "PRN")],
    )
    (summary,) = analysis.period_summaries(conn, "42")
    assert summary.period == date(2023, 3, 31)
    assert summary.filing_date == date(2023, 5, 10)
    assert (summary.value, summary.positions, summary.options_value) == (1000, 2, 50)
    assert summary.hhi == pytest.approx(0.52)
    assert summary.top10_weight == pytest.approx(1.0)


def test_missing_and_failed_quarters_are_reported(conn):
    add_filing(conn, Q1, "2023-05-10", [(A, 100, 1)])
    db.record_filing_status(
        conn,
        accession="0000000042-23-000009",
        fund_cik="42",
        cik="42",
        form="13F-HR",
        filing_date="2023-08-10",
        period=Q2,
        status="error",
        warnings=["XML illisible"],
    )
    add_filing(conn, Q3, "2023-11-10", [(A, 100, 1)])
    first, second = analysis.period_summaries(conn, "42")
    assert not first.warnings
    assert any("manquant" in w and Q2 in w for w in second.warnings)
    assert any("XML illisible" in w for w in second.warnings)


def test_holdings_are_paginated_with_weights(conn):
    add_filing(conn, Q1, "2023-05-10", [(A, 300, 3), (B, 600, 6), (C, 100, 1)], tickers={B: "BBB"})
    page = analysis.holdings(conn, "42", limit=2, offset=1)
    assert (page.period, page.total) == (date(2023, 3, 31), 3)
    assert [(i.cusip, i.ticker, i.shares, i.value) for i in page.items] == [
        (A, None, 3, 300),
        (C, None, 1, 100),
    ]
    assert page.items[0].weight == pytest.approx(0.3)
    assert analysis.holdings(conn, "42", "2020-03-31") is None
    assert analysis.holdings(conn, "7") is None


def test_move_kinds_follow_share_counts(conn):
    add_filing(
        conn,
        Q1,
        "2023-05-10",
        [(A, 1000, 10), (B, 1000, 10), (C, 1000, 10), (D, 1000, 10), (A, 5, 5, "Call")],
    )
    add_filing(
        conn,
        Q2,
        "2023-08-10",
        # A : valeur doublée sans achat ; B : achat ; C : vente ; D : sorti ; E : nouveau.
        [(A, 2000, 10), (B, 1100, 12), (C, 900, 8), ("000000EE5", 10, 1), (D, 9, 9, None, "PRN")],
    )
    moves = analysis.moves(conn, "42")
    assert (moves.period, moves.previous_period, moves.gap) == (
        date(2023, 6, 30),
        date(2023, 3, 31),
        False,
    )
    assert {i.cusip: i.kind for i in moves.items} == {
        A: "HOLD",
        B: "ADD",
        C: "REDUCE",
        D: "EXIT",
        "000000EE5": "NEW",
    }
    exit_ = next(i for i in moves.items if i.cusip == D)
    assert (exit_.shares_before, exit_.shares_after, exit_.value_after) == (10, 0, 0)


def test_first_period_has_no_moves_and_gaps_are_flagged(conn):
    add_filing(conn, Q1, "2023-05-10", [(A, 100, 1)])
    first = analysis.moves(conn, "42", Q1)
    assert (first.previous_period, first.gap, first.items) == (None, False, [])
    add_filing(conn, Q3, "2023-11-10", [(A, 100, 1)])
    third = analysis.moves(conn, "42", Q3)
    assert (third.previous_period, third.gap) == (date(2023, 3, 31), True)
    assert analysis.moves(conn, "42", Q2) is None


def kind_of(conn, before, after):
    """`before`/`after` : (valeur, actions) du titre A."""
    add_filing(conn, Q1, "2023-05-10", [(A, *before)])
    add_filing(conn, Q2, "2023-08-10", [(A, *after)])
    return analysis.moves(conn, "42").items[0].kind


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ((400_000, 1000), (400_000, 4000)),  # 4:1, cours stable
        ((1_000_000, 1000), (1_900_000, 5100)),  # 5:1 avec forte hausse (TSLA 2020)
        ((3_200_000, 1000), (2_100_000, 19_700)),  # 20:1 avec forte baisse
        ((300_000, 1000), (305_000, 2000)),  # 2:1 exact
        ((100_000, 8000), (102_000, 1000)),  # regroupement 1:8
    ],
)
def test_splits_are_detected(conn, before, after):
    assert kind_of(conn, before, after) == "SPLIT"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ((100_000, 1000), (200_000, 2000)),  # achat au même cours
        ((100_000, 1000), (101_000, 1510)),  # achat d'environ 50 % après une baisse de 33 %
        ((100_000, 1000), (140_000, 2000)),  # doublement après une baisse de 30 %
        ((100_000, 1000), (100_000, 2150)),  # loin d'un ratio exact
        ((100_000, 1000), (60_000, 500)),  # vente de la moitié après une hausse de 20 %
        ((100_000, 1000), (300_000, 3000)),  # position triplée
        ((300_000, 3000), (100_000, 1000)),  # position divisée par trois
        ((3, 1), (3, 4)),  # montants trop petits pour juger
        # Cas réels pris à tort pour des divisions : un titre bon marché qui s'effondre,
        ((340_000, 10_000), (339_000, 19_940)),
        # un titre cher qui chute de moitié pendant qu'on triple la position,
        ((232_000, 1000), (362_000, 3042)),
        # et un titre bon marché qui double pendant qu'on vend.
        ((40_000, 10_000), (40_000, 5020)),
        ((100_000, 100_000), (67_000, 33_600)),
    ],
)
def test_ordinary_trades_are_not_splits(conn, before, after):
    assert kind_of(conn, before, after) in ("ADD", "REDUCE")


def test_split_detection_allows_for_fund_inflows(conn):
    others = [f"0000{i:05d}" for i in range(25)]
    add_filing(conn, Q1, "2023-05-10", [(A, 1_000_000, 1000)] + [(c, 50_000, 500) for c in others])
    # Le fonds grossit de 30 % sur toutes les lignes ; A est en plus divisé par 4.
    add_filing(conn, Q2, "2023-08-10", [(A, 1_300_000, 5200)] + [(c, 65_000, 650) for c in others])
    kinds = {i.cusip: i.kind for i in analysis.moves(conn, "42").items}
    assert kinds[A] == "SPLIT"
    assert {kinds[c] for c in others} == {"ADD"}


def test_incoherent_quarter_is_reported_and_not_read_as_splits(conn):
    lines = [f"0000{i:05d}" for i in range(25)]
    add_filing(conn, Q1, "2023-05-10", [(c, 100_000, 1000) for c in lines])
    # Valeurs divisées par dix sur tout le portefeuille ; une ligne a en plus quadruplé.
    rows = [(c, 10_000, 1000) for c in lines[1:]] + [(lines[0], 10_000, 4000)]
    add_filing(conn, Q2, "2023-08-10", rows)
    first, second = analysis.period_summaries(conn, "42")
    assert not first.warnings
    assert any("incohérent" in w for w in second.warnings)
    assert "SPLIT" not in {i.kind for i in analysis.moves(conn, "42").items}


def test_consensus(conn):
    add_filing(conn, Q1, "2023-05-10", [(A, 100, 1), (B, 900, 9)], cik="1", tickers={A: "AAA"})
    add_filing(conn, Q1, "2023-05-10", [(A, 200, 2), (C, 5000, 5, "Call")], cik="2")
    add_filing(conn, Q2, "2023-08-10", [(B, 1, 1)], cik="1")
    add_filing(conn, Q1, "2023-05-10", [(B, 1, 1)], cik="3")

    result = analysis.consensus(conn, Q1)
    assert [(i.cusip, i.ticker, i.funds, i.value) for i in result.items] == [
        (B, None, 2, 901),
        (A, "AAA", 2, 300),
    ]
    # Sans période : la plus récente couvrant au moins la moitié des fonds.
    assert analysis.consensus(conn).period == date(2023, 3, 31)
    assert analysis.consensus(conn, Q4).items == []


def test_consensus_on_empty_base(conn):
    assert analysis.consensus(conn) is None
