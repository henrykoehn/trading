"""A filer's 13F history and one quarter's holdings as target weights.

Builds on the vendored `edgar13f` reader. `fetcher` is an `edgar13f.Fetcher`
(or anything with the same `get` / `get_json`).
"""

from dataclasses import dataclass, field
from datetime import date

from qqqbot.copycat import edgar13f as e13

SUBMISSIONS_DIR = "https://data.sec.gov/submissions/"


@dataclass(frozen=True)
class Filing:
    accession: str
    filed: date
    period: date


@dataclass(frozen=True)
class Snapshot:
    filing: Filing
    weights: dict[str, float]          # ticker -> fraction, sums to 1
    skipped: list[dict] = field(default_factory=list)


def _originals(page: dict):
    dates = page.get("reportDate", [])
    for i, form in enumerate(page.get("form", [])):
        if form != "13F-HR":
            continue
        filed = date.fromisoformat(page["filingDate"][i])
        period = dates[i] if i < len(dates) and dates[i] else None
        yield Filing(page["accessionNumber"][i], filed, date.fromisoformat(period) if period else filed)


def all_filings(fetcher, cik) -> list[Filing]:
    """Every original 13F-HR (amendments left out), oldest first.

    SEC keeps only the newest filings in `recent`; busy filers like Berkshire
    (many Form 4s) have older ones on extra pages listed under `files`."""
    sub = fetcher.get_json(e13.SUBMISSIONS % e13.cik10(cik))
    filings = sub.get("filings", {})
    pages = [filings.get("recent", {})]
    pages += [fetcher.get_json(SUBMISSIONS_DIR + f["name"]) for f in filings.get("files", [])]
    seen: dict[str, Filing] = {}
    for page in pages:
        for f in _originals(page):
            seen.setdefault(f.accession, f)
    return sorted(seen.values(), key=lambda f: (f.filed, f.accession))


def latest_filed_before(filings: list[Filing], day: date) -> Filing | None:
    """The newest filing public before `day` (a filing is acted on the next trading day)."""
    known = [f for f in filings if f.filed < day]
    return max(known, key=lambda f: (f.filed, f.accession)) if known else None


def load_snapshot(fetcher, cik, filing: Filing, index=None, overrides=None, figi=None,
                  min_pct: float = 0.5, resolver=None) -> Snapshot:
    """One quarter's stock holdings as weights by reported value.

    Share classes of one company are combined, options and bonds are never
    copied, holdings under `min_pct` percent of the 13F and holdings with no
    ticker are skipped (and listed in `skipped`). `resolver(cusips) -> {cusip:
    ticker}` (e.g. OpenFIGI) is asked only about stocks the name match missed."""
    base = e13.archive_url(cik, filing.accession)
    table = e13.info_table_name(fetcher.get_json(base + "index.json"))
    rows = e13.parse_info_table(fetcher.get(base + table),
                                multiplier=e13.value_multiplier(filing.filed.isoformat()))
    if overrides is None:
        overrides = e13.load_overrides([e13.CLASSES])
    positions, _ = e13.build({}, rows, index, overrides, figi, combine=True)
    if resolver is not None:
        unmatched = [c for p in positions if e13.is_stock(p) and not p.get("ticker") for c in p["cusips"]]
        if unmatched:
            figi = {**(figi or {}), **resolver(unmatched)}
            positions, _ = e13.build({}, rows, index, overrides, figi, combine=True)
    picked, skipped = e13.copy_weights(positions, min_pct=min_pct)
    weights: dict[str, float] = {}
    for w in picked:
        weights[w["ticker"]] = weights.get(w["ticker"], 0.0) + w["weight"]
    total = sum(weights.values())
    return Snapshot(filing, {t: v / total for t, v in weights.items()}, skipped)
