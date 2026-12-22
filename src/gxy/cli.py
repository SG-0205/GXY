"""Ligne de commande `gxy`."""

from __future__ import annotations

import argparse
import socket
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import date
from pathlib import Path

from gxy import analysis, db
from gxy.config import Settings
from gxy.demo import load_demo
from gxy.edgar import EdgarClient, EdgarError
from gxy.funds import DEFAULT_FUNDS, Fund, load_cik_directory, normalize_cik
from gxy.index import build_index
from gxy.ingest import IngestReport, import_directory, ingest_fund, seed_default_funds
from gxy.prices import CachedPriceProvider, YFinanceProvider
from gxy.tickers import load_tickers


def _positive(text: str) -> int:
    if not (text.isascii() and text.isdigit()) or int(text) < 1:
        raise argparse.ArgumentTypeError(f"entier positif attendu, reçu {text!r}")
    return int(text)


def _port(text: str) -> int:
    number = _positive(text)
    if number > 65535:
        raise argparse.ArgumentTypeError(f"port invalide : {text}")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gxy", description="Suivi des 13F-HR des grands fonds.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMANDE")

    def command(name: str, run, help: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help, description=help)
        sub.set_defaults(run=run)
        return sub

    command("funds", _funds, "Liste les fonds suivis.")
    command("search", _search, "Cherche un déposant par son nom.").add_argument("name")
    ingest = command("ingest", _ingest, "Collecte les rapports sur EDGAR.")
    ingest.add_argument("ciks", nargs="+", metavar="CIK")
    ingest.add_argument("--limit", type=_positive, help="rapports les plus récents par fonds")
    command("import-dir", _import_dir, "Importe des XML locaux.").add_argument(
        "directory", type=Path
    )
    show = command("show", _show, "Affiche le portefeuille d'un fonds.")
    show.add_argument("cik", metavar="CIK")
    show.add_argument("--period", type=date.fromisoformat, help="fin de trimestre AAAA-MM-JJ")
    index = command("index", _index, "Calcule un indice synthétique (cours via Yahoo).")
    index.add_argument("ciks", nargs="+", metavar="CIK")
    index.add_argument("--top", type=_positive, default=20)
    index.add_argument("--weighting", choices=("value", "equal"), default="value")
    index.add_argument("--start", type=date.fromisoformat)
    serve = command("serve", _serve, "Lance l'API et l'interface sur 127.0.0.1.")
    serve.add_argument("--port", type=_port, default=8000)
    command("demo", _demo, "Charge des données d'exemple hors ligne.")
    return parser


def _funds(args: argparse.Namespace, settings: Settings) -> int:
    with closing(db.connect(settings.db_path)) as conn:
        known = {f.cik: f for f in DEFAULT_FUNDS} | {f.cik: f for f in db.list_funds(conn)}
        for fund in sorted(known.values(), key=lambda f: f.name):
            periods = db.list_periods(conn, fund.cik)
            state = f"{len(periods)} trimestre(s), dernier {periods[-1]}" if periods else "vide"
            print(f"{fund.cik:>10}  {fund.name}  ({state})")
    return 0


def _search(args: argparse.Namespace, settings: Settings) -> int:
    found = load_cik_directory(settings.cik_list_path).search(args.name, 20)
    for cik, name in found:
        print(f"{cik:>10}  {name}")
    if not found:
        print("Aucun déposant trouvé.")
    return 0


def _client(settings: Settings) -> EdgarClient:
    return EdgarClient(None, settings.require_contact(), raw_dir=settings.raw_dir)


def _summary(report: IngestReport) -> str:
    return (
        f"{report.parsed} rapport(s) importé(s), {report.skipped} ignoré(s), "
        f"{report.errors} en échec."
    )


def _exit_code(report: IngestReport) -> int:
    return 1 if report.errors and not report.parsed else 0


def _ingest(args: argparse.Namespace, settings: Settings) -> int:
    settings.require_contact()
    client = _client(settings)
    tickers = load_tickers(settings.ftd_path)
    total = IngestReport()
    with closing(db.connect(settings.db_path)) as conn:
        seed_default_funds(conn)
        funds = [_tracked_or_listed(conn, settings, cik) for cik in args.ciks]
        for fund in funds:
            report = ingest_fund(
                conn,
                client,
                fund,
                limit=args.limit,
                tickers=tickers,
                on_progress=lambda done, size, message: print(f"[{done}/{size}] {message}"),
            )
            total.parsed += report.parsed
            total.skipped += report.skipped
            total.errors += report.errors
    print(_summary(total))
    return _exit_code(total)


def _tracked_or_listed(conn: sqlite3.Connection, settings: Settings, cik: str) -> Fund:
    """Fonds suivi, sinon déposant de l'annuaire."""
    cik = normalize_cik(cik)
    if fund := db.get_fund(conn, cik):
        return fund
    if names := load_cik_directory(settings.cik_list_path).names(cik):
        return Fund(cik, names[0])
    raise ValueError(f"CIK {cik} absent de l'annuaire des déposants.")


def _import_dir(args: argparse.Namespace, settings: Settings) -> int:
    with closing(db.connect(settings.db_path)) as conn:
        report = import_directory(
            conn,
            args.directory,
            json_dir=settings.json_dir,
            tickers=load_tickers(settings.ftd_path),
        )
    print(*report.messages, _summary(report), sep="\n")
    return _exit_code(report)


def _dollars(value: int) -> str:
    return f"{value:,} $".replace(",", " ")


def _show(args: argparse.Namespace, settings: Settings) -> int:
    with closing(db.connect(settings.db_path)) as conn:
        fund = db.get_fund(conn, args.cik)
        if fund is None:
            raise ValueError(f"Fonds inconnu : CIK {args.cik}. Voir `gxy funds`.")
        summaries = analysis.period_summaries(conn, fund.cik)
        page = analysis.holdings(conn, fund.cik, args.period, limit=10)
    print(f"{fund.name} (CIK {fund.cik})")
    if not summaries or page is None:
        print("Aucune donnée pour ce fonds ou ce trimestre.")
        return 1
    for summary in summaries:
        print(f"  {summary.period}  {_dollars(summary.value):>24}  {summary.positions} ligne(s)")
    print(f"\n10 premières lignes au {page.period} :")
    for item in page.items:
        print(f"  {item.weight:6.1%}  {item.ticker or item.cusip:<10} {item.name}")
    selected = next(s for s in summaries if s.period == page.period)
    for warning in selected.warnings:
        print(f"Avertissement : {warning}")
    return 0


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:+.2%}"


def _index(args: argparse.Namespace, settings: Settings) -> int:
    with closing(db.connect(settings.db_path)) as conn:
        result = build_index(
            conn,
            CachedPriceProvider(conn, YFinanceProvider()),
            args.ciks,
            top_n=args.top,
            weighting=args.weighting,
            start=args.start,
        )
    print(f"Du {result.series[0].date} au {result.series[-1].date}")
    for label, stats in (("Indice", result.stats), ("SPY", result.benchmark_stats)):
        if stats:
            print(
                f"  {label:<7} total {_percent(stats.total_return)}, "
                f"annualisé {_percent(stats.annualized)}, repli max {_percent(stats.max_drawdown)}"
            )
    last = result.rebalances[-1]
    print(f"Composition du {last.date} (couverture {last.coverage:.0%}) :")
    for item in last.constituents:
        print(f"  {item.weight:6.1%}  {item.ticker:<8} {item.name}")
    for warning in result.warnings:
        print(f"Avertissement : {warning}")
    return 0


def _serve(args: argparse.Namespace, settings: Settings) -> int:
    import uvicorn

    from gxy.api import create_app

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Réserver le port d'abord : un second serveur ne doit pas toucher aux jobs du premier.
        try:
            listener.bind(("127.0.0.1", args.port))
        except OSError:
            raise RuntimeError(
                f"Le port {args.port} est occupé : GXY tourne déjà, ou choisissez --port."
            ) from None
        app = create_app(settings, port=args.port)
        print(f"GXY : http://127.0.0.1:{args.port}  (Ctrl+C pour arrêter)", flush=True)
        uvicorn.Server(uvicorn.Config(app, port=args.port)).run(sockets=[listener])
    return 0


def _demo(args: argparse.Namespace, settings: Settings) -> int:
    with closing(db.connect(settings.db_path)) as conn:
        report = load_demo(conn, settings, Path.cwd())
    if report.errors:
        print(*report.messages, sep="\n")
    print(f"Démonstration : {_summary(report)}")
    if report.parsed:
        print("Lancez maintenant `uv run gxy serve`.")
    return 0 if report.parsed else 1


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.run(args, Settings.from_env(env))
    except (OSError, ValueError, RuntimeError, EdgarError, sqlite3.Error) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
