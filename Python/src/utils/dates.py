from __future__ import annotations

import datetime as dt
from typing import Iterable, List


def to_date_key(d: dt.date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def from_date_key(k: int) -> dt.date:
    y = k // 10000
    m = (k // 100) % 100
    d = k % 100
    return dt.date(y, m, d)


def next_days(start: dt.date, n: int) -> List[dt.date]:
    return [start + dt.timedelta(days=i) for i in range(1, n + 1)]


def week_mondays_between(start: dt.date, end: dt.date) -> List[dt.date]:
    """Return list of Mondays between start and end inclusive of the first Monday >= start."""
    # find next Monday
    offset = (7 - start.weekday()) % 7  # Monday=0
    first_monday = start + dt.timedelta(days=offset)
    res = []
    cur = first_monday
    while cur <= end:
        res.append(cur)
        cur += dt.timedelta(days=7)
    return res


def to_month_id(d: dt.date) -> int:
    """Return YYYYMM int for the given date's month."""
    return d.year * 100 + d.month
