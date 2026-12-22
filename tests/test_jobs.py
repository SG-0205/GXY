import threading
from datetime import datetime, timedelta

import pytest

from gxy import db, jobs
from gxy.config import Settings
from gxy.edgar import EdgarForbiddenError
from gxy.funds import Fund
from helpers import FakeClient

CONTACT = "Demo contact@exemple.invalid"
Q4, Q1 = "2023-12-31", "2024-03-31"


@pytest.fixture
def settings(tmp_path):
    ftd = tmp_path / "ftd.txt"
    ftd.write_text("CUSIP|SYMBOL\n000000AA1|AAA\n", encoding="utf-8")
    return Settings(db_path=tmp_path / "gxy.db", sec_contact=CONTACT, ftd_path=ftd)


@pytest.fixture
def conn(settings):
    connection = db.connect(settings.db_path)
    for cik in ("1", "2"):
        db.upsert_fund(connection, Fund(cik, f"Fonds {cik}"))
    yield connection
    connection.close()


def run(settings, conn, client, ciks=("1",), limit=None):
    manager = jobs.JobManager(settings, lambda _: client)
    job = manager.start(conn, list(ciks), limit)
    manager.wait(5)
    return jobs.get_job(conn, job["id"])


def test_job_collects_and_finishes(settings, conn):
    client = FakeClient({"1": [(1, Q4, 100), (2, Q1, 200)]})
    job = run(settings, conn, client)
    assert (job["status"], job["done"], job["total"], job["ciks"]) == ("done", 2, 2, ["1"])
    assert "2 rapport(s) importé(s)" in job["message"]
    assert any("importé" in line for line in job["log"])
    for key in ("created_at", "finished_at"):
        assert datetime.fromisoformat(job[key]).utcoffset() == timedelta(0)
    assert db.effective_positions(conn, "1", Q1).positions[0].ticker == "AAA"


def test_progress_over_several_funds_is_monotonic_with_a_stable_total(settings, conn, monkeypatch):
    seen = []
    real = jobs._save

    def spy(connection, job):
        seen.append((job["done"], job["total"]))
        real(connection, job)

    monkeypatch.setattr(jobs, "_save", spy)
    client = FakeClient({"1": [(1, Q4, 1), (2, Q1, 1)], "2": [(3, Q4, 1), (4, Q1, 1)]})
    job = run(settings, conn, client, ciks=("1", "2"), limit=1)
    assert (job["status"], job["done"], job["total"]) == ("done", 2, 2)
    assert [d for d, _ in seen] == sorted(d for d, _ in seen)
    assert {t for _, t in seen} <= {0, 2}
    assert client.listed == ["1", "2"]  # chaque liste n'est demandée qu'une fois


def test_partial_failure_is_done_and_counts_failures(settings, conn):
    client = FakeClient({"1": [(1, Q4, 100), (2, Q1, RuntimeError("cassé")), (3, Q1, None)]})
    job = run(settings, conn, client)
    assert job["status"] == "done"
    assert "1 en échec" in job["message"] and "1 ignoré(s)" in job["message"]


def test_total_failure_is_an_error(settings, conn):
    job = run(settings, conn, FakeClient({"1": [(1, Q4, RuntimeError("cassé"))]}))
    assert job["status"] == "error" and "1 en échec" in job["message"]


@pytest.mark.parametrize(
    "error",
    [EdgarForbiddenError("EDGAR refuse l'accès (403)."), KeyError(CONTACT), SystemExit()],
)
def test_crash_ends_the_job_without_leaking_the_contact(settings, conn, error):
    job = run(settings, conn, FakeClient({}, list_error=error))
    assert job["status"] == "error" and job["finished_at"]
    assert "échoué" in job["message"]
    assert CONTACT not in str(job)
    if isinstance(error, EdgarForbiddenError):
        assert "403" in job["message"]


def test_only_one_job_at_a_time_even_concurrently(settings, conn):
    gate = threading.Event()
    manager = jobs.JobManager(settings, lambda _: FakeClient({"1": [(1, Q4, 1)]}, gate=gate))
    results = []
    barrier = threading.Barrier(8)

    def post():
        own = db.connect(settings.db_path)
        barrier.wait()
        try:
            results.append(manager.start(own, ["1"], None)["status"])
        except jobs.JobActiveError:
            results.append("refusé")
        finally:
            own.close()

    threads = [threading.Thread(target=post) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    gate.set()
    manager.wait(5)
    assert sorted(results) == ["queued"] + ["refusé"] * 7
    assert manager.start(conn, ["1"], None)["status"] == "queued"
    manager.wait(5)


def test_interrupted_jobs_fail_at_startup(settings, conn):
    with conn:
        conn.execute(
            "INSERT INTO jobs (status, ciks, created_at) VALUES ('running', '[\"1\"]', ?)",
            ("2024-01-01T00:00:00+00:00",),
        )
    jobs.fail_interrupted(conn)
    (job,) = jobs.list_jobs(conn)
    assert job["status"] == "error" and "interrompue" in job["message"] and job["finished_at"]


def test_log_is_bounded():
    log = []
    for number in range(2000):
        jobs.append_log(log, f"ligne {number} " + "x" * 2000)
    assert len(log) == jobs.MAX_LOG_LINES
    assert "retirées" in log[0] and log[-1].startswith("ligne 1999")
    assert max(map(len, log)) <= jobs.MAX_LINE_LENGTH
