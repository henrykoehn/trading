"""Copycat live paper trading: one check per trading day.

The check rebalances only when a new 13F has been filed since the last one
applied. Every plan is computed from the account's current holdings, so a
check that stopped halfway (unfilled order, error, crash) is simply finished
by the next day's check.
"""

import json
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

from qqqbot.copycat.config import CopycatConfig
from qqqbot.copycat.holdings import Snapshot
from qqqbot.copycat.rebalance import PlannedOrder, plan_rebalance
from qqqbot.eventlog import EventLog
from qqqbot.live import _seconds_until

COPYCAT_FIELDS = ["timestamp", "event", "symbol", "side", "notional", "qty", "price",
                  "order_id", "accession", "reason"]
CHECK_AT = time(10, 0)   # after the opening rush (default C5)
CUTOFF = time(15, 30)    # don't start a rebalance this close to the close
POLL_S = 2.0


@dataclass
class CopycatState:
    applied: str | None = None       # accession of the last 13F fully applied
    applied_on: date | None = None


class CopycatStateStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    def load(self) -> CopycatState:
        if not self.path.exists():
            return CopycatState()
        try:
            raw = json.loads(self.path.read_text())
        except json.JSONDecodeError as e:
            raise ValueError(f"corrupt state file {self.path}: {e}") from e
        on = raw.get("applied_on")
        return CopycatState(raw.get("applied"), date.fromisoformat(on) if on else None)

    def save(self, state: CopycatState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"applied": state.applied,
                "applied_on": state.applied_on.isoformat() if state.applied_on else None}
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.path)


Blocked = Callable[[list[str]], dict[str, str]]


def run_check(today: date, broker, latest_snapshot: Callable[[date], Snapshot | None],
              cfg: CopycatConfig, store: CopycatStateStore, log: EventLog,
              sleep: Callable[[float], None], blocked: Blocked | None = None,
              fill_timeout: float = 60.0) -> str:
    held = broker.positions()
    foreign = [h for h in held if h.asset_class != "us_equity"]
    if foreign:
        log.log("wrong_account", symbol=foreign[0].symbol,
                reason=f"account holds {foreign[0].asset_class}; the copycat bot needs its own paper account")
        return "wrong_account"
    snap = latest_snapshot(today)
    if snap is None:
        log.log("no_filing", reason="no 13F filed yet")
        return "no_filing"
    acc = snap.filing.accession
    if store.load().applied == acc:
        return "up_to_date"
    log.log("new_filing", accession=acc,
            reason=f"quarter {snap.filing.period}, filed {snap.filing.filed}, {len(snap.weights)} stocks")
    if cfg.kill_switch:
        log.log("rebalance_skipped", accession=acc, reason="kill_switch")
        return "kill_switch"

    weights = dict(snap.weights)
    assets = {}
    for sym in sorted(weights):
        try:
            info = broker.asset(sym)
        except Exception as e:
            info, why = None, f"{type(e).__name__}: {e}"[:200]
        else:
            why = "Alpaca says not tradable"
        if info is None or not info.tradable:
            log.log("not_tradable", symbol=sym, accession=acc, reason=why)
            del weights[sym]
        else:
            assets[sym] = info
    frozen: dict[str, str] = {}
    if blocked is not None:
        frozen = blocked(sorted(set(weights) | {h.symbol for h in held}))
        for sym, why in sorted(frozen.items()):
            weights.pop(sym, None)
            log.log("buy_blocked", symbol=sym, accession=acc, reason=why)
    if not weights:
        log.log("rebalance_skipped", accession=acc, reason="nothing tradable to buy")
        return "incomplete"

    run = _Runner(broker, assets, log, acc, sleep, fill_timeout)
    ok = all([run.execute(o) for o in _plan(broker, weights, cfg, frozen) if o.side == "sell"])
    # buys are planned again with the cash the sells actually raised (never on margin)
    ok = all([run.execute(o) for o in _plan(broker, weights, cfg, frozen) if o.side == "buy"]) and ok
    if ok:
        store.save(CopycatState(acc, today))
        log.log("rebalance_done", accession=acc, reason=f"{run.filled} orders filled")
        return "rebalanced"
    log.log("rebalance_incomplete", accession=acc, reason="will finish on the next trading day")
    return "incomplete"


def _plan(broker, weights, cfg: CopycatConfig, frozen) -> list[PlannedOrder]:
    acct = broker.account()
    positions = broker.positions()
    holdings = {h.symbol: h.market_value for h in positions if h.symbol not in frozen}
    frozen_value = sum(h.market_value for h in positions if h.symbol in frozen)
    return plan_rebalance(weights, holdings, acct.equity - frozen_value, acct.cash,
                          cfg.invest_fraction, cfg.min_trade)


class _Runner:
    def __init__(self, broker, assets, log: EventLog, acc: str, sleep, fill_timeout: float):
        self.broker, self.assets, self.log, self.acc = broker, assets, log, acc
        self.sleep, self.fill_timeout = sleep, fill_timeout
        self.filled = 0

    def execute(self, o: PlannedOrder) -> bool:
        b = self.broker
        try:
            if o.close:
                oid = b.close_position(o.symbol)
            else:
                info = self.assets.get(o.symbol) or b.asset(o.symbol)
                if info.fractionable:
                    oid = (b.buy_notional if o.side == "buy" else b.sell_notional)(o.symbol, o.notional)
                else:
                    qty = math.floor(o.notional / b.latest_price(o.symbol))
                    if qty < 1:
                        self.log.log("order_skipped", symbol=o.symbol, side=o.side, notional=o.notional,
                                     accession=self.acc, reason="less than one whole share")
                        return True
                    oid = (b.buy_qty if o.side == "buy" else b.sell_qty)(o.symbol, qty)
        except Exception as e:
            self.log.log("order_error", symbol=o.symbol, side=o.side, notional=o.notional,
                         accession=self.acc, reason=f"{type(e).__name__}: {e}"[:300])
            return False
        st = b.order(oid)
        for _ in range(max(1, int(self.fill_timeout // POLL_S))):
            if st.done:
                break
            self.sleep(POLL_S)
            st = b.order(oid)
        if st.status == "filled":
            self.filled += 1
            self.log.log("order_filled", symbol=o.symbol, side=o.side, notional=o.notional,
                         qty=round(st.filled_qty, 6), price=st.filled_avg_price, order_id=oid,
                         accession=self.acc, reason="close" if o.close else "")
            return True
        if not st.done:
            try:
                b.cancel(oid)
            except Exception:
                pass
        self.log.log("order_unfilled", symbol=o.symbol, side=o.side, notional=o.notional,
                     order_id=oid, accession=self.acc, reason=st.status)
        return False


def run_copycat_day(today: date, broker, check: Callable[[], str], clock: Callable[[], datetime],
                    sleep: Callable[[float], None], log: EventLog) -> str:
    """On a trading day: wait until 10:00 ET, then run `check` while the market is open."""
    if not broker.trading_days(today, today):
        return "closed"
    now = clock()
    start = datetime.combine(today, CHECK_AT, tzinfo=now.tzinfo)
    if now < start:
        sleep(_seconds_until(start, now))
    if clock().time() >= CUTOFF:
        log.log("too_late", reason=f"started after {CUTOFF:%H:%M} ET; checking tomorrow")
        return "too_late"
    if not broker.market_open():
        return "closed"
    return check()
