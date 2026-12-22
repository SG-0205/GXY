from pathlib import Path

import pytest

from gxy.funds import DEFAULT_FUNDS, CikDirectory, Fund, load_cik_directory, normalize_cik

ROOT = Path(__file__).resolve().parent.parent

LINES = (
    "OTHER FILER:0001102909:\n"
    "VANGUARD GROUP INC:0000102909:\n"
    "VANGUARD GROUP INC:0000735286:\n"
    "NAME: WITH COLONS:0000000042:\n"
    "\n"
)


@pytest.fixture
def directory(tmp_path):
    path = tmp_path / "cik.txt"
    path.write_text(LINES, encoding="utf-8")
    return CikDirectory.load(path)


@pytest.mark.parametrize("raw", ["0000102909", "102909", 102909, " 102909 "])
def test_normalize_cik(raw):
    assert normalize_cik(raw) == "102909"


@pytest.mark.parametrize("raw", ["", "0", "12a", "-3", "12345678901"])
def test_normalize_cik_rejects_invalid(raw):
    with pytest.raises(ValueError):
        normalize_cik(raw)


def test_cik_lookup_is_exact(directory):
    assert directory.names("102909") == ["VANGUARD GROUP INC"]
    assert directory.names("0001102909") == ["OTHER FILER"]
    assert "10290" not in directory
    assert "102909" in directory


def test_names_may_contain_colons(directory):
    assert directory.names("42") == ["NAME: WITH COLONS"]


def test_search_is_case_insensitive_and_returns_candidates(directory):
    assert directory.search("vanguard") == [
        ("102909", "VANGUARD GROUP INC"),
        ("735286", "VANGUARD GROUP INC"),
    ]
    assert directory.search("vanguard", limit=1) == [("102909", "VANGUARD GROUP INC")]
    assert directory.search("  ") == []


def test_fund_normalizes_ciks():
    fund = Fund("0000102909", "V", ("0000000042",))
    assert fund.cik == "102909"
    assert fund.successor_ciks == ("42",)
    assert fund.all_ciks == ("102909", "42")


def test_default_funds_exist_in_the_real_cik_list():
    directory = load_cik_directory(ROOT / "CIK_LIST_FULL.txt")
    assert load_cik_directory(ROOT / "CIK_LIST_FULL.txt") is directory
    by_cik = {fund.cik: fund for fund in DEFAULT_FUNDS}
    assert {"1067983", "102909", "1364742", "1767306"} <= set(by_cik)
    assert len(DEFAULT_FUNDS) == 8
    for fund in DEFAULT_FUNDS:
        for cik in fund.all_ciks:
            assert cik in directory, (fund.name, cik)
