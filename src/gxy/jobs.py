"""Collectes lancées par l'API : une à la fois, dans un thread, suivies dans la table `jobs`."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime

from gxy import db
from gxy.config import Settings
from gxy.edgar import EdgarClient, Filing
from gxy.ingest import IngestReport, ingest_fund
from gxy.tickers import load_tickers

MAX_LOG_LINES = 500
MAX_LINE_LENGTH = 500
_TRUNCATED = "… lignes plus anciennes retirées du journal."
_ACTIVE = "status IN ('queued', 'running')"

logger = logging.getLogger(__name__)

ClientFactory = Callable[[Settings], EdgarClient]


class JobActiveError(RuntimeError):
    """Une collecte est déjà en attente ou en cours."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def append_log(log: list[str], line: str) -> None:
    """Ajoute une ligne sans dépasser la taille maximale du journal."""
    log.append(line[:MAX_LINE_LENGTH])
    if len(log) > MAX_LOG_LINES:
        log[:] = [_TRUNCATED, *log[-(MAX_LOG_LINES - 1) :]]


def _job(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "status": row["status"],
        "ciks": json.loads(row["ciks"]),
        "done": row["done"],
        "total": row["total"],
        "message": row["message"],
        "log": json.loads(row["log"]),
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
    }


def get_job(conn: sqlite3.Connection, job_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _job(row) if row else None


def list_jobs(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    """Les plus récents d'abord."""
    rows = conn.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))
    return [_job(row) for row in rows]


def fail_interrupted(conn: sqlite3.Connection) -> None:
    """Au démarrage, aucun thread ne porte plus les jobs restés actifs."""
    with conn:
        conn.execute(
            f"UPDATE jobs SET status = 'error', message = ?, finished_at = ? WHERE {_ACTIVE}",
            ("Collecte interrompue par l'arrêt du serveur.", _now()),
        )


def _save(conn: sqlite3.Connection, job: dict) -> None:
    with conn:
        conn.execute(
            "UPDATE jobs SET status = ?, done = ?, total = ?, message = ?, log = ?, "
            "finished_at = ? WHERE id = ?",
            (
                job["status"],
                job["done"],
                job["total"],
                job["message"],
                json.dumps(job["log"], ensure_ascii=False),
                job["finished_at"],
                job["id"],
            ),
        )


class _Listed:
    """Client dont les listes de rapports, demandées d'avance, ne sont pas redemandées."""

    def __init__(self, client: EdgarClient) -> None:
        self._client = client
        self._lists: dict[str, list[Filing]] = {}

    def list_filings(self, cik: str) -> list[Filing]:
        if cik not in self._lists:
            self._lists[cik] = self._client.list_filings(cik)
        return self._lists[cik]

    def download(self, filing: Filing):
        return self._client.download(filing)


def _default_client(settings: Settings) -> EdgarClient:
    return EdgarClient(None, settings.require_contact(), raw_dir=settings.raw_dir)


class JobManager:
    def __init__(self, settings: Settings, client_factory: ClientFactory | None = None) -> None:
        self._settings = settings
        self._client_factory = client_factory or _default_client
        self._thread: threading.Thread | None = None

    def start(self, conn: sqlite3.Connection, ciks: list[str], limit: int | None) -> dict:
        """Crée le job et lance son thread ; lève `JobActiveError` si un autre est actif."""
        # BEGIN IMMEDIATE : vérification et insertion sous le même verrou d'écriture.
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute(f"SELECT 1 FROM jobs WHERE {_ACTIVE}").fetchone():
                raise JobActiveError("Une collecte est déjà en cours : attendez sa fin.")
            job_id = conn.execute(
                "INSERT INTO jobs (status, ciks, filing_limit, message, created_at) "
                "VALUES ('queued', ?, ?, 'En attente', ?)",
                (json.dumps(ciks), limit, _now()),
            ).lastrowid
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        job = get_job(conn, job_id)
        thread = threading.Thread(
            target=self._run, args=(dict(job, log=[]), limit), name="gxy-collecte", daemon=True
        )
        try:
            thread.start()
        except RuntimeError:
            _save(conn, dict(job, status="error", message="Impossible de lancer la collecte."))
            raise
        self._thread = thread
        return job

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _scrub(self, text: str) -> str:
        """Le contact SEC ne doit apparaître ni dans la base ni dans les journaux."""
        contact = self._settings.sec_contact
        return text.replace(contact, "[contact]") if contact else text

    def _run(self, job: dict, limit: int | None) -> None:
        conn = None
        try:
            conn = db.connect(self._settings.db_path)
            job.update(status="running", message="Lecture des listes de rapports…")
            _save(conn, job)
            self._collect(conn, job, limit)
        except BaseException as error:  # le job ne doit jamais rester « running »
            reason = self._scrub(str(error) or type(error).__name__)
            job.update(status="error", message=f"La collecte a échoué : {reason}"[:1000])
            append_log(job["log"], job["message"])
            logger.error("Collecte %s : %s (%s)", job["id"], reason, type(error).__name__)
        finally:
            job["finished_at"] = _now()
            try:
                conn = conn or db.connect(self._settings.db_path)
                _save(conn, job)
            except Exception as error:  # base inaccessible : le prochain démarrage corrigera
                logger.error("Collecte %s non enregistrée (%s)", job["id"], type(error).__name__)
            finally:
                if conn:
                    conn.close()

    def _collect(self, conn: sqlite3.Connection, job: dict, limit: int | None) -> None:
        client = _Listed(self._client_factory(self._settings))
        tickers = load_tickers(self._settings.ftd_path)
        funds = []
        total = 0
        for cik in job["ciks"]:
            fund = db.get_fund(conn, cik)
            if fund is None:
                raise ValueError(f"Fonds non suivi : CIK {cik}")
            funds.append(fund)
            # Tout lister d'abord donne un total stable à la barre de progression.
            count = len({f.accession for c in fund.all_ciks for f in client.list_filings(c)})
            total += count if limit is None else min(count, limit)
        job["total"] = total
        _save(conn, job)

        totals = IngestReport()
        offset = 0
        for fund in funds:

            def progress(done: int, size: int, message: str, offset: int = offset) -> None:
                message = self._scrub(message)
                job.update(done=offset + done, message=message[:1000])
                append_log(job["log"], message)
                _save(conn, job)

            report = ingest_fund(
                conn, client, fund, limit=limit, tickers=tickers, on_progress=progress
            )
            totals.parsed += report.parsed
            totals.skipped += report.skipped
            totals.errors += report.errors
            offset += report.parsed + report.skipped + report.errors

        failed = totals.errors and not totals.parsed
        summary = (
            f"{totals.parsed} rapport(s) importé(s), {totals.skipped} ignoré(s), "
            f"{totals.errors} en échec."
        )
        job.update(
            status="error" if failed else "done",
            message=f"Collecte {'en échec' if failed else 'terminée'} : {summary}",
        )
        append_log(job["log"], job["message"])
