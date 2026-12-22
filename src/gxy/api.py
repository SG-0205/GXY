"""API HTTP locale de GXY et service du frontend construit (contrat : spec 7)."""

import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from gxy import analysis, db, jobs
from gxy.config import MissingContactError, Settings
from gxy.funds import DEFAULT_FUNDS, CikDirectory, Fund, load_cik_directory, normalize_cik
from gxy.index import IndexDataError, build_index
from gxy.ingest import seed_default_funds
from gxy.prices import CachedPriceProvider, PriceError, PriceProvider, YFinanceProvider

logger = logging.getLogger(__name__)

DEFAULT_PORT = 8000
DIST_DIR = Path("frontend/dist")
_NO_BUILD = """<!doctype html><html lang="fr"><meta charset="utf-8"><title>GXY</title>
<h1>Frontend non construit</h1>
<p>L'API répond sur <code>/api</code>. Pour l'interface, lancez
<code>npm install &amp;&amp; npm run build</code> dans <code>frontend/</code>, puis rechargez.</p>
"""
_HEADERS = {
    # Aucune page tierce ne doit pouvoir encadrer l'application et détourner des clics.
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
}
# Type d'erreur pydantic -> message ; les valeurs viennent du contexte de l'erreur.
_ERRORS = {
    "missing": "est obligatoire",
    "greater_than_equal": "doit être supérieur ou égal à {ge}",
    "less_than_equal": "doit être inférieur ou égal à {le}",
    "too_short": "doit contenir au moins {min_length} élément(s)",
    "too_long": "doit contenir au plus {max_length} élément(s)",
    "string_too_short": "doit contenir au moins {min_length} caractère(s)",
    "string_too_long": "doit contenir au plus {max_length} caractère(s)",
    "literal_error": "doit valoir {expected}",
    "json_invalid": "n'est pas un JSON lisible",
}


class FundRequest(BaseModel):
    cik: str = Field(max_length=20)


class JobRequest(BaseModel):
    ciks: list[str] = Field(min_length=1, max_length=50)
    limit: int | None = Field(default=None, ge=1, le=1000)


class IndexRequest(BaseModel):
    ciks: list[str] = Field(min_length=1, max_length=20)
    top_n: int = Field(default=20, ge=1, le=500)
    weighting: Literal["value", "equal"] = "value"
    start: date | None = None


def _french(error: dict) -> str:
    where = [str(part) for part in error["loc"] if part not in ("body", "query", "path")]
    name = next((part for part in where if not part.isdigit()), "requête")
    template = _ERRORS.get(error["type"], "a une valeur invalide")
    context = dict(error.get("ctx") or {})
    if "expected" in context:
        context["expected"] = str(context["expected"]).replace(" or ", " ou ")
    return f"Paramètre « {name} » : {template.format(**context)}."


def _fail(status: int, detail: str) -> HTTPException:
    return HTTPException(status, detail)


def create_app(
    settings: Settings,
    *,
    port: int = DEFAULT_PORT,
    client_factory: jobs.ClientFactory | None = None,
    provider_factory: Callable[[sqlite3.Connection], PriceProvider] | None = None,
    dist_dir: Path = DIST_DIR,
) -> FastAPI:
    """Prépare la base (fonds par défaut, jobs interrompus) et construit l'application."""
    conn = db.connect(settings.db_path)
    try:
        seed_default_funds(conn)
        jobs.fail_interrupted(conn)
    finally:
        conn.close()

    provider_factory = provider_factory or (
        lambda conn: CachedPriceProvider(conn, YFinanceProvider())
    )
    # yfinance partage des tampons globaux : un seul calcul d'indice à la fois.
    index_lock = threading.Lock()
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        hosts |= {"127.0.0.1", "localhost"}
    origins = {f"http://{host}" for host in hosts}

    app = FastAPI(title="GXY", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.jobs = jobs.JobManager(settings, client_factory)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # Contre le « DNS rebinding » (Host) et les requêtes venues d'autres sites (Origin).
        origin = request.headers.get("origin")
        if request.headers.get("host", "").lower() not in hosts:
            response = JSONResponse({"detail": "En-tête Host refusé."}, 403)
        elif origin is not None and origin not in origins:
            response = JSONResponse({"detail": "Origine de la requête refusée."}, 403)
        else:
            response = await call_next(request)
        response.headers.update(_HEADERS)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        messages = dict.fromkeys(_french(e) for e in error.errors())
        return JSONResponse({"detail": " ".join(messages)}, 422)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        translated = {"Not Found": "Ressource introuvable.", "Method Not Allowed": None}
        detail = translated.get(error.detail, error.detail) or "Méthode non autorisée."
        return JSONResponse({"detail": detail}, error.status_code, headers=error.headers)

    @app.exception_handler(Exception)
    async def crash(request: Request, error: Exception):
        logger.error("Erreur sur %s : %s", request.url.path, type(error).__name__)
        return JSONResponse(
            {"detail": "Erreur interne du serveur : voir le terminal de `gxy serve`."},
            500,
            headers=_HEADERS,
        )

    def connection() -> Iterator[sqlite3.Connection]:
        conn = db.connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(connection)]

    def directory() -> CikDirectory:
        try:
            return load_cik_directory(settings.cik_list_path)
        except OSError:
            raise _fail(
                503,
                "Annuaire des CIK introuvable : lancez `gxy serve` depuis la racine du projet.",
            ) from None

    def known_fund(conn: sqlite3.Connection, cik: str) -> Fund:
        try:
            fund = db.get_fund(conn, cik)
        except ValueError:
            fund = None
        if fund is None:
            raise _fail(404, f"Fonds inconnu : CIK {cik[:20]}.")
        return fund

    def found(value, period: date | None):
        if value is None:
            when = f" pour le trimestre {period}" if period else ""
            raise _fail(404, f"Aucune donnée{when}.")
        return asdict(value)

    @app.get("/api/status")
    def status(conn: Conn):
        return {
            "sec_contact_configured": bool(settings.sec_contact),
            "funds": conn.execute("SELECT COUNT(*) FROM funds").fetchone()[0],
            "filings": conn.execute(
                "SELECT COUNT(*) FROM filings WHERE status = 'parsed'"
            ).fetchone()[0],
        }

    @app.get("/api/funds")
    def funds(conn: Conn):
        counts = dict(
            conn.execute(
                "SELECT fund_cik, COUNT(*) FROM filings WHERE status = 'parsed' GROUP BY fund_cik"
            ).fetchall()
        )
        result = []
        for fund in db.list_funds(conn):
            periods = db.list_periods(conn, fund.cik)
            latest = periods[-1] if periods else None
            result.append(
                {
                    "cik": fund.cik,
                    "name": fund.name,
                    "filings": counts.get(fund.cik, 0),
                    "latest_period": latest,
                    "latest_value": db.equity_value(conn, fund.cik, latest) if latest else None,
                }
            )
        return result

    @app.get("/api/funds/search")
    def search(q: Annotated[str, Query(min_length=1, max_length=100)]):
        return [{"cik": cik, "name": name} for cik, name in directory().search(q, 20)]

    @app.post("/api/funds", status_code=201)
    def add_fund(body: FundRequest, conn: Conn):
        try:
            cik = normalize_cik(body.cik)
        except ValueError as error:
            raise _fail(400, str(error)) from None
        if fund := db.get_fund(conn, cik):
            return {"cik": fund.cik, "name": fund.name}
        for tracked in (*db.list_funds(conn), *DEFAULT_FUNDS):
            if cik in tracked.successor_ciks:
                raise _fail(409, f"Ce CIK est déjà rattaché au fonds {tracked.name}.")
        names = directory().names(cik)
        if not names:
            raise _fail(400, f"CIK {cik} absent de l'annuaire des déposants.")
        db.upsert_fund(conn, Fund(cik, names[0]))
        return {"cik": cik, "name": names[0]}

    @app.get("/api/funds/{cik}/periods")
    def periods(cik: str, conn: Conn):
        fund = known_fund(conn, cik)
        return [asdict(s) for s in analysis.period_summaries(conn, fund.cik)]

    @app.get("/api/funds/{cik}/holdings")
    def holdings(
        cik: str,
        conn: Conn,
        period: date | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    ):
        fund = known_fund(conn, cik)
        page = analysis.holdings(conn, fund.cik, period, limit=limit, offset=offset)
        return found(page, period)

    @app.get("/api/funds/{cik}/moves")
    def moves(cik: str, conn: Conn, period: date | None = None):
        fund = known_fund(conn, cik)
        return found(analysis.moves(conn, fund.cik, period), period)

    @app.get("/api/consensus")
    def consensus(conn: Conn, period: date | None = None):
        result = analysis.consensus(conn, period)
        if period is None and result is None:
            return {"period": None, "items": []}
        if result is None or (period is not None and not result.items):
            raise _fail(404, f"Aucune donnée pour le trimestre {period}.")
        return asdict(result)

    @app.post("/api/jobs", status_code=202)
    def create_job(body: JobRequest, conn: Conn):
        try:
            settings.require_contact()
        except MissingContactError as error:
            raise _fail(400, str(error)) from None
        ciks = []
        for raw in body.ciks:
            try:
                fund = db.get_fund(conn, raw)
            except ValueError:
                fund = None
            if fund is None:
                raise _fail(400, f"Fonds non suivi : CIK {raw[:20]}. Ajoutez-le d'abord.")
            ciks.append(fund.cik)
        try:
            return app.state.jobs.start(conn, list(dict.fromkeys(ciks)), body.limit)
        except jobs.JobActiveError as error:
            raise _fail(409, str(error)) from None

    @app.get("/api/jobs")
    def job_list(conn: Conn):
        return jobs.list_jobs(conn)

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str, conn: Conn):
        # Au-delà de 18 chiffres, SQLite ne sait pas représenter l'entier.
        valid = job_id.isascii() and job_id.isdigit() and len(job_id) <= 18
        result = jobs.get_job(conn, int(job_id)) if valid else None
        if result is None:
            raise _fail(404, "Collecte inconnue.")
        return result

    @app.post("/api/index")
    def build(body: IndexRequest, conn: Conn):
        ciks = [known_fund(conn, cik).cik for cik in body.ciks]
        try:
            with index_lock:
                result = build_index(
                    conn,
                    provider_factory(conn),
                    ciks,
                    top_n=body.top_n,
                    weighting=body.weighting,
                    start=body.start,
                )
        except IndexDataError as error:
            raise _fail(400, str(error)) from None
        except PriceError as error:
            raise _fail(502, str(error)) from None
        return asdict(result)

    every = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]

    @app.api_route("/api", methods=every)
    @app.api_route("/api/{path:path}", methods=every)
    def unknown(path: str = ""):
        raise _fail(404, "Ressource introuvable.")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"])
    def frontend(path: str):
        root = dist_dir.resolve()
        index = root / "index.html"
        if not index.is_file():
            return HTMLResponse(_NO_BUILD)
        try:
            target = (root / path).resolve()
            if target.is_relative_to(root) and target.is_file():
                return FileResponse(target)
        except (OSError, ValueError):  # nom impossible (octet nul, trop long…)
            raise _fail(404, "Ressource introuvable.") from None
        if Path(path).suffix:
            raise _fail(404, "Ressource introuvable.")
        return FileResponse(index)

    return app
