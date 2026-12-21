"""Time in Addis Ababa. Tests and the demo can freeze it."""

from datetime import date, datetime, time, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

ADDIS = ZoneInfo("Africa/Addis_Ababa")


class Clock:
    def __init__(self, frozen: datetime | None = None):
        self.set(frozen)

    def now(self) -> datetime:
        return (self.frozen or datetime.now(ADDIS)).astimezone(ADDIS)

    def today(self) -> date:
        return self.now().date()

    def set(self, when: datetime | None) -> None:
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=ADDIS)
        self.frozen, self._since = when, monotonic()

    def stamp(self) -> datetime | None:
        """For records made while frozen: still in the order they happened."""
        return self.frozen and self.frozen + timedelta(seconds=monotonic() - self._since)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), ADDIS)


def in_quiet_hours(now: datetime, start: time, end: time) -> bool:
    """True outside the window in which customers may be messaged."""
    return not (start <= now.astimezone(ADDIS).time() < end)


__all__ = ["ADDIS", "Clock", "at", "in_quiet_hours", "timedelta"]
