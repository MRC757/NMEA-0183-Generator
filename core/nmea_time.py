"""
core/nmea_time.py
Fills NMEA time/date fields from the computer's clock.

Any standard sentence with a ``utc_time`` field gets the current UTC time.
Date-bearing fields are filled too:
    RMC  ``date``                       -> ddmmyy
    ZDA  ``day`` / ``month`` / ``year``  -> dd / mm / yyyy
    ZDA  ``local_tz_hr`` / ``local_tz_min`` -> computer's time zone, using the
         IEC 61162-1 sign (UTC minus local: EST -> 05,00)
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

# Field names that are overridden by the clock when present in a sentence.
CLOCK_FIELDS = frozenset({
    "utc_time", "date", "day", "month", "year", "local_tz_hr", "local_tz_min",
})


def format_utc_time(now: datetime) -> str:
    """hhmmss.ss"""
    return f"{now:%H%M%S}.{now.microsecond // 10000:02d}"


def sentence_uses_clock(field_names) -> bool:
    """True if any of the given field names would be filled from the clock."""
    return any(name in CLOCK_FIELDS for name in field_names)


def apply_system_time(
    sentence_id: str,
    fields: Dict[str, str],
    now: Optional[datetime] = None,
    local_offset: Optional[timedelta] = None,
) -> Dict[str, str]:
    """
    Return a copy of ``fields`` with time/date fields replaced by the clock.

    ``now`` (timezone-aware) and ``local_offset`` are for tests; they default
    to the computer clock and the computer's local UTC offset.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    utc = now.astimezone(timezone.utc)

    out = dict(fields)
    if "utc_time" in out:
        out["utc_time"] = format_utc_time(utc)

    sid = sentence_id.upper()
    if sid == "RMC" and "date" in out:
        out["date"] = f"{utc:%d%m%y}"
    elif sid == "ZDA":
        out["day"] = f"{utc:%d}"
        out["month"] = f"{utc:%m}"
        out["year"] = f"{utc:%Y}"
        # IEC 61162-1: local zone is the value *added to local time to obtain
        # UTC*, so it is UTC minus local time: positive for the Americas
        # (EST -> 05,00), negative for East longitudes (IST -> -05,30).
        # The minutes field takes the sign of the hours field.
        if local_offset is None:
            local_offset = utc.astimezone().utcoffset() or timedelta(0)
        total_min = -int(local_offset.total_seconds() // 60)
        sign = "-" if total_min < 0 else ""
        hours, minutes = divmod(abs(total_min), 60)
        out["local_tz_hr"] = f"{sign}{hours:02d}"
        out["local_tz_min"] = f"{minutes:02d}"
    return out
