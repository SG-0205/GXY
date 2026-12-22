import subprocess
from pathlib import Path

import pytest

from gxy import db, demo
from gxy.config import Settings
from helpers import make_header, make_table

ROOT = Path(__file__).resolve().parent.parent


def git(repo, *arguments):
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    subprocess.run(["git", "-C", repo, *identity, *arguments], check=True, capture_output=True)


def put(repo, folder, accession18, cik):
    directory = repo / "xml_forms13f" / folder
    directory.mkdir(parents=True, exist_ok=True)
    header = make_header(cik=cik, period="03-31-2024", entries=1, total=100)
    (directory / f"{accession18}-header.xml").write_text(header, encoding="utf-8")
    table = make_table(("000000AA1", 100, 1))
    (directory / f"{accession18}.xml").write_text(table, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "mon dépôt: démo"
    path.mkdir()
    git(path, "init", "-q")
    put(path, "VANGUARD/BOWES J:0001102909:", "000000000124000001", "102909")
    put(path, "BLACKROCK/NA /CA/:0001006249:", "000000000124000002", "1006249")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "ajout")
    git(path, "rm", "-rq", "xml_forms13f")
    git(path, "commit", "-qm", "retrait")
    return path


def test_extraction_identifies_filers_by_header_cik(repo, tmp_path):
    out = tmp_path / "out"
    assert demo.extract_filings(repo, out, commits=("HEAD^",)) == 1
    assert sorted(p.name for p in out.rglob("*.xml")) == [
        "000000000124000001-header.xml",
        "000000000124000001.xml",
    ]


@pytest.mark.parametrize("commits", [("deadbee^",), ("HEAD",)])
def test_missing_history_is_explained(repo, tmp_path, commits):
    with pytest.raises(demo.DemoError, match="historique"):
        demo.extract_filings(repo, tmp_path / "out", commits=commits)


def test_outside_a_repository_or_without_git(tmp_path, monkeypatch):
    with pytest.raises(demo.DemoError, match="historique"):
        demo.extract_filings(tmp_path, tmp_path / "out")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(demo.DemoError, match="git"):
        demo.extract_filings(tmp_path, tmp_path / "out")


def test_demo_from_this_repository_is_idempotent(tmp_path):
    if subprocess.run(
        ["git", "-C", ROOT, "cat-file", "-e", "9ce55f6^{commit}"], capture_output=True
    ).returncode:
        pytest.skip("historique git incomplet")
    settings = Settings(
        db_path=tmp_path / "gxy.db",
        ftd_path=ROOT / "FTD_LIST_UNIQUE.txt",
        json_dir=ROOT / "json_data",
    )
    conn = db.connect(settings.db_path)
    for _ in range(2):
        report = demo.load_demo(conn, settings, ROOT)
        assert (report.parsed, report.errors) == (25, 0)
    counts = dict(conn.execute("SELECT fund_cik, COUNT(*) FROM filings GROUP BY fund_cik"))
    assert counts == {"102909": 4, "1364742": 4, "1767306": 17}
    conn.close()
