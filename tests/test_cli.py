import socket

import pytest

from gxy import cli, db
from gxy.funds import Fund
from helpers import FakeClient, add_filing, make_header, make_table


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # les chemins par défaut sont relatifs
    directory = tmp_path / "CIK_LIST_FULL.txt"
    directory.write_text("DEMO CAPITAL:0000000042:\n", encoding="utf-8")
    ftd = tmp_path / "ftd.txt"
    ftd.write_text("CUSIP|SYMBOL\n000000AA1|AAA\n", encoding="utf-8")
    return {
        "GXY_DB": str(tmp_path / "gxy.db"),
        "GXY_FTD": str(ftd),
    }


def run(env, capsys, *arguments):
    code = cli.main(list(arguments), env=env)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_search_funds_and_show(env, capsys):
    assert "42  DEMO CAPITAL" in run(env, capsys, "search", "demo")[1]
    code, _, err = run(env, capsys, "show", "42")
    assert code == 1 and "Fonds inconnu" in err
    conn = db.connect(env["GXY_DB"])
    db.upsert_fund(conn, Fund("42", "Demo Capital"))
    add_filing(conn, "2023-12-31", "2024-02-09", [("000000AA1", 100, 1)])
    conn.close()
    assert "Demo Capital" in run(env, capsys, "funds")[1]
    code, out, _ = run(env, capsys, "show", "42")
    assert code == 0 and "2023-12-31" in out and "ISSUER 000000AA1" in out


def test_ingest_needs_the_contact_first(env, capsys):
    code, _, err = run(env, capsys, "ingest", "42")
    assert code == 1 and "GXY_SEC_CONTACT" in err


def test_ingest(env, capsys, monkeypatch):
    fake = FakeClient({"42": [(1, "2023-12-31", 100), (2, "2024-03-31", 200)]})
    monkeypatch.setattr(cli, "_client", lambda settings: fake)
    env = env | {"GXY_SEC_CONTACT": "Demo contact@exemple.invalid"}
    code, out, _ = run(env, capsys, "ingest", "42", "--limit", "1")
    assert code == 0 and "1 rapport(s) importé(s)" in out
    assert "Berkshire Hathaway" in run(env, capsys, "funds")[1]
    code, _, err = run(env, capsys, "ingest", "77")
    assert code == 1 and "annuaire" in err


def test_import_dir_and_index(env, capsys, tmp_path, monkeypatch):
    source = tmp_path / "xml"
    source.mkdir()
    (source / "000000004224000001-header.xml").write_text(
        make_header(entries=1, total=100), encoding="utf-8"
    )
    (source / "000000004224000001.xml").write_text(
        make_table(("000000AA1", 100, 1)), encoding="utf-8"
    )
    code, out, _ = run(env, capsys, "import-dir", str(source))
    assert code == 1 and "refusé" in out  # aucune date de dépôt connue

    code, _, err = run(env, capsys, "index", "42")
    assert code == 1 and err.startswith("Erreur")


@pytest.mark.parametrize(
    "arguments", [["ingest", "42", "--limit", "0"], ["index", "42", "--top", "0"], ["index"]]
)
def test_bad_arguments(env, capsys, arguments):
    with pytest.raises(SystemExit):
        cli.main(arguments, env=env)


def test_serve_on_a_busy_port_is_explained_without_touching_the_base(env, capsys):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        code, _, err = run(env, capsys, "serve", "--port", str(busy.getsockname()[1]))
    assert code == 1 and "occupé" in err
