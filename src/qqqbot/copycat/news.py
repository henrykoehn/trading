"""Daily news digest on the copycat's holdings, and the bankruptcy/delisting buy filter.

Information only: headlines never trigger trades. The one rule that uses the
news is `blocked_by_filings`: a stock whose company told the SEC (8-K) about
a bankruptcy or a delisting notice in the last 30 days is not bought.
"""

import csv
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from qqqbot.copycat import trader_news as tn
from qqqbot.eventlog import EventLog

NEWS_FIELDS = ["fetched", "time", "ticker", "source", "kind", "title", "link", "tags", "items", "important"]
BLOCKING_ITEMS = {"1.03": "bankruptcy", "3.01": "delisting notice"}
BLOCK_DAYS = 30


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}  # news state is a convenience; start over if it's missing or damaged


def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    os.replace(tmp, path)


def news_digest(fetcher, tickers, state_path: Path | str, news_csv: Path | str, log: EventLog,
                now: datetime, hours: float = 72) -> list[dict]:
    """Append headlines and 8-Ks not seen before to news_csv; flag serious 8-Ks in the log."""
    watch = {t.upper(): None for t in tickers}  # the reader's format: {ticker: company name or None}
    if not watch:
        return []
    state_path, news_csv = Path(state_path), Path(news_csv)
    state = _load(state_path)
    if state.get("ciks") and not set(watch) <= set(state["ciks"]):
        state["ciks"] = {}  # a new ticker: refresh SEC's ticker -> CIK list
    errors: list[str] = []
    items = tn.collect(fetcher, watch, state, sec=bool(fetcher.sec_ua), errors=errors)
    new = tn.select(tn.dedupe(tn.tag(items, watch)), state, now, hours=hours)

    if new:
        news_csv.parent.mkdir(parents=True, exist_ok=True)
        fresh = not news_csv.exists() or news_csv.stat().st_size == 0
        with news_csv.open("a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=NEWS_FIELDS)
            if fresh:
                w.writeheader()
            for it in new:
                w.writerow({
                    "fetched": now.isoformat(), "time": it["time"].isoformat() if it["time"] else "",
                    "ticker": it["ticker"], "source": it["source"], "kind": it["kind"],
                    "title": it["title"], "link": it["link"], "tags": " ".join(it.get("tags", [])),
                    "items": " ".join(it.get("items", [])), "important": "yes" if it.get("important") else "",
                })
    for it in new:
        if it.get("important"):
            log.log("news_alert", symbol=it["ticker"], reason=f"{it['title']} {it['link']}"[:300])
    for e in errors:
        log.log("news_error", reason=e[:300])
    tn.remember(new, state, now)
    _save(state_path, state)
    return new


def blocked_by_filings(fetcher, tickers, now: datetime, days: int = BLOCK_DAYS,
                       errors: list[str] | None = None) -> dict[str, str]:
    """Tickers with an 8-K bankruptcy (1.03) or delisting notice (3.01) in the last `days` days.

    Fails open: a feed that can't be read blocks nothing (the problem is added
    to `errors`), so a network hiccup never stalls the bot."""
    errors = [] if errors is None else errors
    try:
        ciks = tn.cik_map(fetcher, {})
    except tn.NewsError as e:
        errors.append(f"SEC ticker list: {e}")
        return {}
    cutoff = now - timedelta(days=days)
    out: dict[str, str] = {}
    for t in sorted(set(tickers)):
        cik = ciks.get(t)
        if not cik:
            errors.append(f"no SEC CIK for {t}")
            continue
        try:
            data = fetcher.get(tn.SEC_FEED % (cik, "8-K", 10), f"sec-8-K-{cik}.xml", sec=True)
            filings = tn.parse_sec_atom(data, t)
        except tn.NewsError as e:
            errors.append(f"SEC 8-K for {t}: {e}")
            continue
        for it in filings:
            hits = [BLOCKING_ITEMS[i] for i in it["items"] if i in BLOCKING_ITEMS]
            if hits and it["time"] and it["time"] >= cutoff:
                out[t] = f"8-K {', '.join(hits)} filed {it['time'].date()}"
                break
    return out
