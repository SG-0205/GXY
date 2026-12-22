from datetime import date, timedelta

import pytest

from gxy import db, index
from helpers import add_filing

A, B, C = ("000000AA1", "000000BB2", "000000CC3")
TICKERS = {A: "AAA", B: "BBB"}
Q4, Q1, Q2 = "2023-12-31", "2024-03-31", "2024-06-30"


def day(text):
    return date.fromisoformat(text)


class Fake:
    """Cours fournis par paliers : {ticker: {date de début: cours}}, jours ouvrés."""

    def __init__(self, steps, end="2024-09-30", stop=None):
        self.steps, self.end, self.stop = steps, day(end), stop or {}

    def history(self, tickers, start, end):
        result = {}
        for ticker in tickers:
            if ticker not in self.steps:
                continue
            series, price, current = {}, None, day("2023-01-02")
            while current <= min(end, self.end, day(self.stop.get(ticker, "2099-01-01"))):
                price = self.steps[ticker].get(current.isoformat(), price)
                if current >= start and price is not None and current.weekday() < 5:
                    series[current] = price
                current += timedelta(days=1)
            result[ticker] = series
        return result


def flat(**prices):
    return {t: {"2023-01-02": p} for t, p in prices.items()}


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "gxy.db")
    yield connection
    connection.close()


def build(conn, provider, ciks=("42",), **options):
    options.setdefault("end", day("2024-09-30"))
    return index.build_index(conn, provider, list(ciks), **options)


def weights(rebalance):
    return {c.ticker: round(c.weight, 4) for c in rebalance.constituents}


def add(conn, period, filed, rows, **options):
    add_filing(conn, period, filed, rows, tickers=TICKERS, **options)


def test_trades_the_session_after_filing_and_weights_drift(conn):
    add(conn, Q4, "2024-02-09", [(A, 500, 5), (B, 500, 5)])  # vendredi
    add(conn, Q1, "2024-05-10", [(A, 500, 5), (B, 500, 5)])
    steps = flat(AAA=10.0, BBB=10.0, SPY=100.0)
    steps["AAA"] |= {"2024-02-13": 20.0, "2024-05-14": 10.0}
    steps["SPY"] |= {"2024-02-13": 110.0}
    result = build(conn, Fake(steps))

    assert [r.date for r in result.rebalances] == [day("2024-02-12"), day("2024-05-13")]
    values = {p.date: (p.index, p.benchmark) for p in result.series}
    assert min(values) == day("2024-02-12")
    assert values[day("2024-02-12")] == (100, 100)
    assert values[day("2024-02-13")] == pytest.approx((150, 110))
    # Rééquilibré à 50/50 sur 150, puis AAA est divisé par deux : 112,5.
    assert values[day("2024-05-14")][0] == pytest.approx(112.5)
    assert result.benchmark_stats.total_return == pytest.approx(0.1)


def test_amendment_is_its_own_later_event(conn):
    add(conn, Q4, "2024-02-09", [(A, 100, 1)])
    add(conn, Q4, "2024-03-01", [(B, 100, 1)], form="13F-HR/A", kind="RESTATEMENT")
    result = build(conn, Fake(flat(AAA=10.0, BBB=10.0, SPY=1.0)))
    assert [(r.date, weights(r)) for r in result.rebalances] == [
        (day("2024-02-12"), {"AAA": 1.0}),
        (day("2024-03-04"), {"BBB": 1.0}),
    ]


def test_late_old_period_does_not_replace_a_newer_one(conn):
    add(conn, Q1, "2024-05-10", [(A, 100, 1)])
    add(conn, Q4, "2024-06-03", [(B, 100, 1)])
    result = build(conn, Fake(flat(AAA=10.0, BBB=10.0, SPY=1.0)))
    assert [weights(r) for r in result.rebalances] == [{"AAA": 1.0}]


def test_funds_are_averaged_and_index_waits_for_all_of_them(conn):
    add(conn, Q4, "2024-02-09", [(A, 1_000_000, 1)], cik="1")
    add(conn, Q4, "2024-02-14", [(B, 10, 1)], cik="2")
    add(conn, Q1, "2024-05-10", [(A, 3, 1), (B, 1, 1)], cik="1")
    result = build(conn, Fake(flat(AAA=10.0, BBB=10.0, SPY=1.0)), ciks=("1", "2"))
    assert [(r.date, weights(r)) for r in result.rebalances] == [
        (day("2024-02-15"), {"AAA": 0.5, "BBB": 0.5}),
        (day("2024-05-13"), {"AAA": 0.375, "BBB": 0.625}),
    ]
    assert any("démarre" in w and "2024-02-14" in w for w in result.warnings)


def test_top_n_coverage_and_equal_weighting(conn):
    add(conn, Q4, "2024-02-09", [(C, 500, 5), (A, 300, 3), (B, 200, 2)])
    provider = Fake(flat(AAA=10.0, BBB=10.0, SPY=1.0))
    (value,) = build(conn, provider, top_n=2).rebalances
    assert value.coverage == pytest.approx(3 / 8)  # C n'a pas de ticker
    assert weights(value) == {"AAA": 1.0}
    (equal,) = build(conn, provider, weighting="equal").rebalances
    assert equal.coverage == pytest.approx(2 / 3)
    assert weights(equal) == {"AAA": 0.5, "BBB": 0.5}
    assert any("Couverture" in w for w in build(conn, provider).warnings)


def test_options_are_ignored(conn):
    add(conn, Q4, "2024-02-09", [(A, 100, 1), (B, 900, 9, "Put")])
    (only,) = build(conn, Fake(flat(AAA=10.0, BBB=10.0, SPY=1.0))).rebalances
    assert weights(only) == {"AAA": 1.0}


def test_stopped_quote_is_carried_with_a_warning(conn):
    add(conn, Q4, "2024-02-09", [(A, 100, 1), (B, 100, 1)])
    add(conn, Q1, "2024-05-10", [(A, 100, 1), (B, 100, 1)])
    steps = flat(AAA=10.0, BBB=10.0, SPY=1.0)
    steps["AAA"] |= {"2024-03-01": 20.0}
    result = build(conn, Fake(steps, stop={"AAA": "2024-03-04"}))
    values = {p.date: p.index for p in result.series}
    assert values[day("2024-04-01")] == pytest.approx(150)
    assert weights(result.rebalances[1]) == {"BBB": 1.0}
    assert any("AAA" in w and "2024-03-04" in w for w in result.warnings)


def test_offline_cache_end_is_reported_in_the_warnings(conn):
    add(conn, Q4, "2024-02-09", [(A, 100, 1)])
    provider = Fake(flat(AAA=10.0, SPY=1.0), end="2024-03-01")
    provider.stale_until = day("2024-03-01")
    result = build(conn, provider)
    assert result.series[-1].date == day("2024-03-01")
    assert any("injoignable" in w and "2024-03-01" in w for w in result.warnings)


def test_missing_benchmark(conn):
    add(conn, Q4, "2024-02-09", [(A, 100, 1)])
    result = build(conn, Fake(flat(AAA=10.0)))
    assert all(p.benchmark is None for p in result.series)
    assert result.benchmark_stats is None
    assert any("SPY" in w for w in result.warnings)


def test_start_uses_only_what_was_known_before(conn):
    add(conn, Q4, "2024-02-09", [(A, 100, 1)])
    add(conn, Q1, "2024-05-10", [(B, 100, 1)])
    provider = Fake(flat(AAA=10.0, BBB=10.0, SPY=1.0))
    result = build(conn, provider, start=day("2024-05-10"))
    assert result.series[0].date == day("2024-05-10")
    assert [weights(r) for r in result.rebalances] == [{"AAA": 1.0}, {"BBB": 1.0}]


def test_data_warnings_and_stale_funds_surface(conn):
    add(conn, Q4, "2024-02-09", [(A, 100, 1)])
    add(conn, Q4, "2024-03-09", [(B, 100, 1)], form="13F-HR/A")
    result = build(conn, Fake(flat(AAA=10.0, SPY=1.0)), end=day("2024-09-30"))
    assert any("Amendement sans type" in w for w in result.warnings)
    assert any("figé" in w for w in result.warnings)


def test_incoherent_quarter_warns_the_index(conn):
    lines = [(f"0000{i:05d}", 100_000, 1000) for i in range(25)]
    add(conn, Q4, "2024-02-09", lines + [(A, 100_000, 1000)])
    add(conn, Q1, "2024-05-10", [(c, v // 10, n) for c, v, n in lines] + [(A, 10_000, 1000)])
    result = build(conn, Fake(flat(AAA=10.0, SPY=1.0)), top_n=50)
    assert any("incohérent" in w for w in result.warnings)


@pytest.mark.parametrize(
    ("options", "message"),
    [({"ciks": ("9",)}, "Aucun rapport"), ({"ciks": ()}, "fonds"), ({"top_n": 0}, "top_n")],
)
def test_invalid_requests(conn, options, message):
    add(conn, Q4, "2024-02-09", [(A, 100, 1)])
    ciks = options.pop("ciks", ("42",))
    with pytest.raises(index.IndexDataError, match=message):
        build(conn, Fake(flat(AAA=10.0)), ciks=ciks, **options)


def test_no_usable_price_is_an_error_not_an_empty_index(conn):
    add(conn, Q4, "2024-02-09", [(C, 100, 1)])
    with pytest.raises(index.IndexDataError, match="Aucun cours"):
        build(conn, Fake(flat(SPY=1.0)))


def test_metrics():
    dates = [day("2023-01-01"), day("2023-07-02"), day("2024-01-01")]
    stats = index.compute_stats(dates, [100.0, 80.0, 121.0])
    assert stats.total_return == pytest.approx(0.21)
    assert stats.annualized == pytest.approx(1.21 ** (365.25 / 365) - 1)
    assert stats.max_drawdown == pytest.approx(-0.2)
    returns = [-0.2, 121 / 80 - 1]
    mean = sum(returns) / 2
    assert stats.volatility == pytest.approx((sum((r - mean) ** 2 for r in returns) * 252) ** 0.5)
    short = index.compute_stats(dates[:1], [100.0])
    assert (short.total_return, short.annualized, short.volatility, short.max_drawdown) == (
        None,
    ) * 4
    week = index.compute_stats([day("2023-01-02"), day("2023-01-03")], [100.0, 101.0])
    assert (week.annualized, week.volatility) == (None, None)
    assert week.total_return == pytest.approx(0.01)
