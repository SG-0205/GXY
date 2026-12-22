"""Fabrique de petits rapports 13F pour les tests."""

from datetime import date, timedelta
from pathlib import Path

from gxy import db
from gxy.edgar import Document, Filing, NoXmlError
from gxy.funds import Fund
from gxy.parser import parse_filing

FIXTURES = Path(__file__).parent / "fixtures"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def make_header(
    *,
    cik="42",
    period="03-31-2024",
    form="13F-HR",
    entries=None,
    total=None,
    amendment_type=None,
    amendment_no=None,
    name="DEMO CAPITAL",
) -> str:
    amendment = f"<isAmendment>{'true' if form.endswith('/A') else 'false'}</isAmendment>"
    if amendment_no is not None:
        amendment += f"<amendmentNo>{amendment_no}</amendmentNo>"
    if amendment_type:
        amendment += (
            f"<amendmentInfo><amendmentType>{amendment_type}</amendmentType></amendmentInfo>"
        )
    summary = ""
    if entries is not None:
        summary += f"<tableEntryTotal>{entries}</tableEntryTotal>"
    if total is not None:
        summary += f"<tableValueTotal>{total}</tableValueTotal>"
    return (
        '<edgarSubmission xmlns="http://www.sec.gov/edgar/thirteenffiler">'
        f"<headerData><submissionType>{form}</submissionType><filerInfo>"
        f"<filer><credentials><cik>{cik.zfill(10)}</cik></credentials></filer>"
        f"<periodOfReport>{period}</periodOfReport></filerInfo></headerData>"
        f"<formData><coverPage>{amendment}<filingManager><name>{name}</name></filingManager>"
        f"</coverPage><summaryPage>{summary}</summaryPage></formData></edgarSubmission>"
    )


def make_table(*rows) -> str:
    """Chaque ligne : (cusip, value, shares[, put_call[, share_type]])."""
    body = ""
    for row in rows:
        cusip, value, shares, put_call, share_type = (*row, *(None, "SH")[len(row) - 3 :])
        option = f"<putCall>{put_call}</putCall>" if put_call else ""
        body += (
            f"<infoTable><nameOfIssuer>ISSUER {cusip}</nameOfIssuer>"
            f"<titleOfClass>COM</titleOfClass><cusip>{cusip}</cusip><value>{value}</value>"
            f"<shrsOrPrnAmt><sshPrnamt>{shares}</sshPrnamt>"
            f"<sshPrnamtType>{share_type}</sshPrnamtType></shrsOrPrnAmt>{option}</infoTable>"
        )
    return (
        '<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">'
        f"{body}</informationTable>"
    )


def add_filing(
    conn, period, filed, rows, *, cik="42", tickers=None, form="13F-HR", kind=None, number=None
):
    """Importe un rapport de test ; `period` et `filed` au format ISO."""
    year, month, day = period.split("-")
    header = make_header(
        cik=cik,
        period=f"{month}-{day}-{year}",
        form=form,
        amendment_type=kind,
        entries=len(rows),
        total=sum(r[1] for r in rows),
    )
    if number is None:
        number = conn.execute("SELECT COUNT(*) FROM filings").fetchone()[0] + 1
    parsed = parse_filing(
        header,
        make_table(*rows),
        accession=f"{int(cik):010d}-24-{number:06d}",
        filing_date=filed,
    )
    if db.get_fund(conn, cik) is None:
        db.upsert_fund(conn, Fund(cik, f"Fonds {cik}"))
    db.save_filing(conn, parsed, fund_cik=cik, tickers=tickers)
    return parsed


class FakeClient:
    """Faux EdgarClient : `filings` associe un CIK à une liste de (accession n°, période, valeur).

    Une valeur `None` donne un rapport sans XML ; une exception est levée au téléchargement.
    """

    def __init__(self, filings, *, list_error=None, gate=None):
        self.filings, self.list_error, self.gate = filings, list_error, gate
        self.listed, self.values = [], {}

    def list_filings(self, cik):
        self.listed.append(cik)
        if self.list_error:
            raise self.list_error
        found = []
        for number, period, value in self.filings.get(cik, []):
            accession = f"{int(cik):010d}-24-{number:06d}"
            day = date.fromisoformat(period)
            self.values[accession] = (day, value)
            found.append(Filing(cik, accession, "13F-HR", day + timedelta(days=40), day))
        return found

    def download(self, filing):
        if self.gate:
            assert self.gate.wait(5)
        period, value = self.values[filing.accession]
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise NoXmlError("pas de XML")
        header = make_header(
            cik=filing.cik, period=period.strftime("%m-%d-%Y"), entries=1, total=value
        )
        return Document(header, make_table(("000000AA1", value, 10)))
