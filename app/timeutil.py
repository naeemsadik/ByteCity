"""Timestamp helpers. All timestamps are 'YYYY-MM-DDTHH:MM:SS+06:00' (Dhaka time)."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

_TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\+06:00$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
DHAKA = timezone(timedelta(hours=6))


def parse_ts(value) -> int | None:
    """Return epoch seconds for a valid Dhaka timestamp string, else None."""
    if not isinstance(value, str):
        return None
    m = _TS_RE.match(value)
    if not m:
        return None
    try:
        y, mo, d, h, mi, s = (int(x) for x in m.groups())
        return int(datetime(y, mo, d, h, mi, s, tzinfo=DHAKA).timestamp())
    except ValueError:
        return None


def parse_date(value) -> date | None:
    """Parse a 'YYYY-MM-DD' date (a full timestamp is also accepted; its date part is used)."""
    if not isinstance(value, str):
        return None
    m = _DATE_RE.match(value)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def dhaka_hour(ts: str) -> int:
    """Hour (0-23) on a Dhaka clock. Timestamps are already +06:00, so the written hour is it."""
    return int(ts[11:13])


def hour_bucket(ts: str) -> str:
    """Key of the Dhaka clock hour an event happened in (date + hour)."""
    return ts[:13]


def ts_date(ts: str) -> date:
    return date(int(ts[0:4]), int(ts[5:7]), int(ts[8:10]))
