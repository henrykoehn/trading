"""Price bar types.

Convention: a 1-minute bar is labelled by its START time (as Alpaca does).
"The 1-minute close at 10:00" means the close of the bar 09:59-10:00,
i.e. the bar whose `end` is 10:00. All datetimes are US/Eastern-aware.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

ONE_MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Bar:
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def end(self) -> datetime:
        return self.start + ONE_MINUTE


@dataclass(frozen=True)
class DailyBar:
    day: date
    open: float
    high: float
    low: float
    close: float
