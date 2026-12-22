import sys
import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from gxy import analysis, api, db, prices
from gxy.config import Settings
from gxy.funds import DEFAULT_FUNDS, Fund
from helpers import FakeClient, add_filing

A, B = "000000AA1", "000000BB2"
TICKERS = {A: "AAA", B: "BBB"}
BASE = "http://127.0.0.1:8000"


class Prices:
    error = None

    def history(self, tickers, start, end):
        if self.error:
            raise self.error
        days = [date(2024, 2, 1) + timedelta(days=n) for n in range(60)]
        return {t: {d: 10.0 for d in days if d >= start and d.weekday() < 5} for t in tickers}


@pytest.fixture
def settings(tmp_path):
    directory = tmp_path / "cik.txt"
    directory.write_text(
        "DEMO CAPITAL:0000000042:\nNEWCOMER FUND: A:0000000077:\nBLACKROCK FUNDING:0002012383:\n",
        encoding="utf-8",
    )
    ftd = tmp_path / "ftd.txt"
    ftd.write_text("CUSIP|SYMBOL\n", encoding="utf-8")
    return Settings(
        db_path=tmp_path / "gxy.db",
        sec_contact="Demo contact@exemple.invalid",
        cik_list_path=directory,
        ftd_path=ftd,
    )


@pytest.fixture
def conn(settings):
    connection = db.connect(settings.db_path)
    db.upsert_fund(connection, Fund("42", "Demo Capital"))
    add_filing(connection, "2023-12-31", "2024-02-09", [(A, 100, 1)], tickers=TICKERS)
    add_filing(
        connection,
        "2024-03-31",
        "2024-02-20",
        [(A, 300, 3), (B, 100, 1), (B, 999, 9, "Put")],
        tickers=TICKERS,
    )
    yield connection
    connection.close()


@pytest.fixture
def source():
    return Prices()


def make_client(settings, source, fake=None, **options):
    app = api.create_app(
        settings,
        client_factory=lambda _: fake or FakeClient({}),
        provider_factory=lambda _: source,
        **options,
    )
    return TestClient(app, base_url=BASE, raise_server_exceptions=False)


@pytest.fixture
def client(settings, conn, source):
    return make_client(settings, source)


def detail(response):
    body = response.json()
    assert set(body) == {"detail"} and isinstance(body["detail"], str)
    return body["detail"]


def test_status_and_default_funds(client):
    assert client.get("/api/status").json() == {
        "sec_contact_configured": True,
        "funds": len(DEFAULT_FUNDS) + 1,
        "filings": 2,
    }
    funds = {f["cik"]: f for f in client.get("/api/funds").json()}
    assert funds["42"] == {
        "cik": "42",
        "name": "Demo Capital",
        "filings": 2,
        "latest_period": "2024-03-31",
        "latest_value": 400,
    }
    assert funds["102909"] == {
        "cik": "102909",
        "name": "Vanguard Group",
        "filings": 0,
        "latest_period": None,
        "latest_value": None,
    }


def test_fund_list_value_matches_the_analysis_with_amendments(client, conn):
    rows = [(B, 50, 1)]
    add_filing(conn, "2024-03-31", "2024-03-01", rows, form="13F-HR/A", kind="NEW HOLDINGS")
    listed = next(f for f in client.get("/api/funds").json() if f["cik"] == "42")
    assert listed["latest_value"] == analysis.period_summaries(conn, "42")[-1].value == 450


def test_fund_views(client):
    periods = client.get("/api/funds/42/periods").json()
    assert [p["period"] for p in periods] == ["2023-12-31", "2024-03-31"]
    assert set(periods[1]) == {
        "period",
        "filing_date",
        "value",
        "positions",
        "hhi",
        "top10_weight",
        "options_value",
        "warnings",
    }
    page = client.get("/api/funds/42/holdings?period=2024-03-31&limit=1&offset=1").json()
    assert (page["period"], page["total"]) == ("2024-03-31", 2)
    assert page["items"] == [
        {
            "cusip": B,
            "ticker": "BBB",
            "name": f"ISSUER {B}",
            "shares": 1,
            "value": 100,
            "weight": 0.25,
        }
    ]
    moves = client.get("/api/funds/42/moves?period=2024-03-31").json()
    assert (moves["previous_period"], moves["gap"]) == ("2023-12-31", False)
    assert {m["kind"] for m in moves["items"]} == {"ADD", "NEW"}
    consensus = client.get("/api/consensus").json()
    assert consensus["period"] == "2024-03-31"
    assert consensus["items"][0] == {
        "cusip": A,
        "ticker": "AAA",
        "name": f"ISSUER {A}",
        "funds": 1,
        "value": 300,
    }


def test_consensus_on_an_empty_base(settings, source):
    client = make_client(settings, source)
    assert client.get("/api/consensus").json() == {"period": None, "items": []}


@pytest.mark.parametrize(
    "path",
    [
        "/api/funds/9/periods",
        "/api/funds/abc/holdings",
        "/api/funds/42/holdings?period=2020-03-31",
        "/api/funds/42/moves?period=2020-03-31",
        "/api/consensus?period=2020-03-31",
        "/api/jobs/1",
        "/api/jobs/abc",
        "/api/jobs/99999999999999999999",
        "/api/nothing",
        "/api",
    ],
)
def test_unknown_things_are_json_404(client, path):
    response = client.get(path)
    assert response.status_code == 404 and detail(response)


@pytest.mark.parametrize(
    ("method", "path", "body", "field"),
    [
        ("GET", "/api/funds/42/holdings?limit=0", None, "limit"),
        ("GET", "/api/funds/42/holdings?limit=100000", None, "limit"),
        ("GET", "/api/funds/42/holdings?offset=-1", None, "offset"),
        ("GET", "/api/funds/42/holdings?offset=99999999999999999999", None, "offset"),
        ("GET", "/api/funds/42/holdings?period=hier", None, "period"),
        ("GET", "/api/funds/search?q=" + "x" * 101, None, "q"),
        ("GET", "/api/funds/search", None, "q"),
        ("POST", "/api/index", {"ciks": ["42"], "top_n": 0}, "top_n"),
        ("POST", "/api/index", {"ciks": ["42"], "top_n": 5000}, "top_n"),
        ("POST", "/api/index", {"ciks": ["1"] * 21}, "ciks"),
        ("POST", "/api/index", {"ciks": []}, "ciks"),
        ("POST", "/api/index", {"ciks": ["42"], "weighting": "x"}, "weighting"),
        ("POST", "/api/jobs", {"ciks": ["42"] * 51}, "ciks"),
        ("POST", "/api/jobs", {"ciks": ["42"], "limit": 0}, "limit"),
        ("POST", "/api/funds", {}, "cik"),
    ],
)
def test_validation_errors_are_readable_french(client, method, path, body, field):
    response = client.request(method, path, json=body)
    assert response.status_code == 422
    message = detail(response)
    assert f"« {field} »" in message and "Input" not in message and "should" not in message


@pytest.mark.parametrize("host", ["evil.example:8000", "127.0.0.1:9999", "127.0.0.1", "[::1]:8000"])
def test_foreign_host_is_refused(client, host):
    response = client.get("/api/status", headers={"Host": host})
    assert response.status_code == 403 and "Host" in detail(response)
    assert client.get("/api/status", headers={"Host": "localhost:8000"}).status_code == 200


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://localhost:5173"])
def test_foreign_origin_is_refused(client, origin):
    response = client.post("/api/funds", json={"cik": "77"}, headers={"Origin": origin})
    assert response.status_code == 403 and detail(response)
    assert "access-control-allow-origin" not in response.headers
    assert len(client.get("/api/funds").json()) == len(DEFAULT_FUNDS) + 1


def test_local_origin_is_accepted_without_cors_headers(client):
    for origin in (BASE, "http://localhost:8000"):
        response = client.get("/api/status", headers={"Origin": origin})
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers
        assert response.headers["x-frame-options"] == "DENY"


def test_search_and_add_fund(client):
    assert client.get("/api/funds/search?q=newcomer").json() == [
        {"cik": "77", "name": "NEWCOMER FUND: A"}
    ]
    response = client.post("/api/funds", json={"cik": "0000000077"})
    assert response.status_code == 201
    assert response.json() == {"cik": "77", "name": "NEWCOMER FUND: A"}
    assert client.post("/api/funds", json={"cik": "77"}).status_code == 201
    for cik, status in (("123", 400), ("abc", 400), ("2012383", 409)):
        response = client.post("/api/funds", json={"cik": cik})
        assert response.status_code == status and detail(response)


def test_job_flow(settings, conn, source):
    gate = threading.Event()
    fake = FakeClient({"42": [(7, "2024-06-30", 500)]}, gate=gate)
    client = make_client(settings, source, fake)
    for body in ({"ciks": ["77"]}, {"ciks": ["abc"]}):
        response = client.post("/api/jobs", json=body)
        assert response.status_code == 400 and detail(response)
    response = client.post("/api/jobs", json={"ciks": ["42", "0000000042"], "limit": None})
    assert response.status_code == 202
    job = response.json()
    assert (job["status"], job["ciks"], job["finished_at"]) == ("queued", ["42"], None)
    assert job["created_at"].endswith("+00:00")
    busy = client.post("/api/jobs", json={"ciks": ["42"]})
    assert busy.status_code == 409 and "en cours" in detail(busy)
    gate.set()
    client.app.state.jobs.wait(5)
    finished = client.get(f"/api/jobs/{job['id']}").json()
    assert (finished["status"], finished["done"], finished["total"]) == ("done", 1, 1)
    assert client.get("/api/jobs").json() == [finished]


def test_job_without_contact(settings, conn, source):
    client = make_client(Settings(**{**settings.__dict__, "sec_contact": None}), source)
    response = client.post("/api/jobs", json={"ciks": ["42"]})
    assert response.status_code == 400 and "GXY_SEC_CONTACT" in detail(response)
    assert client.get("/api/status").json()["sec_contact_configured"] is False
    assert client.get("/api/jobs").json() == []


def test_index(client, source):
    response = client.post("/api/index", json={"ciks": ["42"], "start": None})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"series", "stats", "benchmark_stats", "rebalances", "warnings"}
    assert body["series"][0] == {"date": "2024-02-12", "index": 100.0, "benchmark": 100.0}
    assert set(body["stats"]) == {"total_return", "annualized", "volatility", "max_drawdown"}
    assert set(body["rebalances"][0]["constituents"][0]) == {"ticker", "name", "weight"}
    unknown = client.post("/api/index", json={"ciks": ["9"]})
    assert unknown.status_code == 404 and detail(unknown)
    empty = client.post("/api/index", json={"ciks": ["102909"]})
    assert empty.status_code == 400 and "Aucun rapport" in detail(empty)
    source.error = prices.PriceError("Cours indisponibles.")
    down = client.post("/api/index", json={"ciks": ["42"]})
    assert down.status_code == 502 and detail(down) == "Cours indisponibles."
    source.error = RuntimeError("secret interne")
    crash = client.post("/api/index", json={"ciks": ["42"]})
    assert crash.status_code == 500 and "secret" not in detail(crash)


def test_missing_frontend_build_gives_help(settings, source, tmp_path):
    client = make_client(settings, source, dist_dir=tmp_path / "dist")
    response = client.get("/")
    assert response.status_code == 200 and "npm run build" in response.text


def test_static_files_without_traversal(settings, source, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<p>app</p>", encoding="utf-8")
    (dist / "assets" / "a.js").write_text("js", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("SECRET", encoding="utf-8")
    client = make_client(settings, source, dist_dir=dist)
    assert client.get("/").text == client.get("/fonds").text == "<p>app</p>"
    assert client.get("/assets/a.js").text == "js"
    assert client.get("/assets/absent.js").status_code == 404
    for path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt", "/%2f" + str(tmp_path) + "/secret.txt"):
        assert "SECRET" not in client.get(path).text
    assert client.get("/a%00b").status_code == 404
    assert client.get("/api/x").status_code == 404 and client.post("/api/x").status_code == 404


def test_app_does_not_import_yfinance(client):
    assert "yfinance" not in sys.modules
