from gxy.tickers import load_tickers


def test_load_tickers_keeps_leading_zeros_and_loads_once(tmp_path):
    path = tmp_path / "ftd.txt"
    path.write_text(
        "CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE\n"
        "000375204|ABB|10492|ABB LTD|.\n"
        "00106x100|afvs|1|AFV|.\n"
        "999999999||1|NO SYMBOL|.\n",
        encoding="utf-8",
    )
    tickers = load_tickers(path)
    assert tickers == {"000375204": "ABB", "00106X100": "AFVS"}
    assert load_tickers(path) is tickers
