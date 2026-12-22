import math
import sys
from datetime import date

import pytest

from gxy import db, prices

D1, D2, D3, D4 = (date(2024, 1, n) for n in (2, 3, 4, 5))
TODAY = date(2024, 6, 1)


class Source:
    def __init__(self, data=None, error=None):
        self.data, self.error, self.calls = data or {}, error, []

    def history(self, tickers, start, end):
        self.calls.append((sorted(tickers), start, end))
        if self.error:
            raise self.error
        return {
            t: {d: p for d, p in self.data[t].items() if start <= d <= end}
            for t in tickers
            if t in self.data
        }


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "gxy.db")
    yield connection
    connection.close()


def cached(conn, source, today=TODAY):
    return prices.CachedPriceProvider(conn, source, today=lambda: today)


def test_cache_serves_covered_requests(conn):
    source = Source({"AAA": {D1: 10.0, D2: 11.0}})
    first = cached(conn, source).history(["AAA"], D1, D2)
    assert first == {"AAA": {D1: 10.0, D2: 11.0}}
    assert cached(conn, source).history(["AAA"], D1, D2) == first
    assert len(source.calls) == 1


def test_uncovered_range_is_refetched_whole_and_replaced(conn):
    cached(conn, Source({"AAA": {D1: 10.0, D2: 11.0}})).history(["AAA"], D1, D2)
    adjusted = Source({"AAA": {D1: 5.0, D2: 5.5, D3: 6.0}})  # division entre-temps
    result = cached(conn, adjusted).history(["AAA"], D2, D3)
    assert adjusted.calls == [(["AAA"], D1, D3)]
    assert result == {"AAA": {D2: 5.5, D3: 6.0}}
    assert cached(conn, Source()).history(["AAA"], D1, D3)["AAA"] == {D1: 5.0, D2: 5.5, D3: 6.0}


def test_today_is_never_cached(conn):
    source = Source({"AAA": {D1: 10.0, D2: 11.0}})
    assert cached(conn, source, today=D2).history(["AAA"], D1, D2) == {"AAA": {D1: 10.0}}
    assert source.calls == [(["AAA"], D1, D1)]


def test_bad_prices_are_dropped(conn):
    source = Source({"AAA": {D1: 10.0, D2: math.nan, D3: 0.0, D4: None}})
    assert cached(conn, source).history(["AAA"], D1, D4) == {"AAA": {D1: 10.0}}
    assert conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 1


def test_missing_ticker_is_not_refetched_in_a_run_nor_needed_offline(conn):
    source = Source({"AAA": {D1: 10.0}})
    provider = cached(conn, source)
    assert provider.history(["AAA", "GONE"], D1, D1) == {"AAA": {D1: 10.0}}
    provider.history(["AAA", "GONE"], D1, D1)
    assert len(source.calls) == 1
    offline = Source(error=prices.PriceError("hors ligne"))
    assert cached(conn, offline).history(["AAA", "GONE"], D1, D1) == {"AAA": {D1: 10.0}}
    # Plus tard, l'absence est revérifiée ; hors ligne elle reste admise.
    later = cached(conn, offline, today=date(2024, 6, 9))
    assert later.history(["AAA", "GONE"], D1, D1) == {"AAA": {D1: 10.0}}
    assert offline.calls == [(["GONE"], D1, D1)]


def test_network_failure_without_cache_is_a_typed_error_and_keeps_the_cache(conn):
    cached(conn, Source({"AAA": {D2: 10.0}})).history(["AAA"], D2, D2)
    offline = Source(error=prices.PriceError("hors ligne"))
    with pytest.raises(prices.PriceError):
        cached(conn, offline).history(["AAA", "NEVER"], D2, D3)
    with pytest.raises(prices.PriceError):  # début non couvert
        cached(conn, offline).history(["AAA"], D1, D2)
    assert cached(conn, offline).history(["AAA"], D2, D2) == {"AAA": {D2: 10.0}}


def test_offline_serves_whole_cached_series_truncated_to_the_common_end(conn):
    cached(conn, Source({"AAA": {D1: 1.0, D2: 2.0, D3: 3.0}})).history(["AAA"], D1, D3)
    cached(conn, Source({"BBB": {D1: 4.0, D2: 5.0}})).history(["BBB"], D1, D2)
    offline = cached(conn, Source(error=prices.PriceError("hors ligne")))
    assert offline.history(["AAA", "BBB"], D1, D4) == {
        "AAA": {D1: 1.0, D2: 2.0},
        "BBB": {D1: 4.0, D2: 5.0},
    }
    assert offline.stale_until == D2
    offline.history(["AAA"], D1, D3)
    assert offline.stale_until is None  # plage couverte : rien de périmé


def test_offline_accepts_known_missing_tickers_whose_range_grew(conn):
    cached(conn, Source({"AAA": {D1: 10.0}})).history(["AAA", "GONE"], D1, D1)
    offline = cached(conn, Source(error=prices.PriceError("hors ligne")))
    assert offline.history(["AAA", "GONE"], D1, D2) == {"AAA": {D1: 10.0}}
    assert offline.stale_until == D1


def test_offline_start_after_the_cache_end_still_fails(conn):
    cached(conn, Source({"AAA": {D1: 10.0}})).history(["AAA"], D1, D1)
    offline = cached(conn, Source(error=prices.PriceError("hors ligne")))
    with pytest.raises(prices.PriceError):
        offline.history(["AAA"], D2, D3)


def test_yahoo_symbols():
    assert prices.yahoo_symbol("BRKB") == "BRK-B"
    assert prices.yahoo_symbol("BF.B") == "BF-B"
    assert prices.yahoo_symbol("FB") == "META"
    assert prices.yahoo_symbol("AAPL") == "AAPL"


def frame(columns):
    pandas = pytest.importorskip("pandas")
    index = pandas.to_datetime(["2024-01-02", "2024-01-03"])
    return pandas.DataFrame({("Close", t): v for t, v in columns.items()}, index=index)


def test_yfinance_provider_batches_and_maps_symbols():
    calls = []

    def download(symbols, start, end):
        calls.append((symbols, start, end))
        return frame({s: [1.0, math.nan] for s in symbols})

    provider = prices.YFinanceProvider(download=download, batch_size=2)
    result = provider.history(["BRKB", "AAA", "CCC"], D1, D2)
    assert result == {t: {D1: 1.0} for t in ("BRKB", "AAA", "CCC")}
    assert [c[0] for c in calls] == [["AAA", "BRK-B"], ["CCC"]]
    assert calls[0][1:] == (D1, D3)  # fin exclusive chez yfinance


def test_yfinance_empty_batch_probes_the_network():
    def download(symbols, start, end):
        return frame({"SPY": [1.0, 2.0]} if symbols == ["SPY"] else {})

    assert prices.YFinanceProvider(download=download).history(["GONE"], D1, D2) == {}

    def nothing(symbols, start, end):
        return frame({})

    with pytest.raises(prices.PriceError):
        prices.YFinanceProvider(download=nothing).history(["AAA"], D1, D2)

    def boom(symbols, start, end):
        raise OSError("réseau")

    with pytest.raises(prices.PriceError):
        prices.YFinanceProvider(download=boom).history(["AAA"], D1, D2)


def test_import_is_lazy():
    assert "yfinance" not in sys.modules
