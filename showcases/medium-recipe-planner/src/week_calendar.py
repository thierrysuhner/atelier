"""Monday-to-Sunday week arithmetic."""

from datetime import date, timedelta

DAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

SLOTS = ("breakfast", "lunch", "dinner")


class WeekCalendar:
    """Implements: UC-04, UC-05, UC-06"""

    def __init__(self):
        """No state: every answer is derived from the given date."""
        pass

    def days(self) -> list[str]:
        """Implements: UC-05, UC-04, UC-06, SC-05, REQ-004-AC1, REQ-013-AC1"""
        return list(DAYS)

    def week_start_of(self, day: str) -> str:
        """Implements: UC-04, UC-05, UC-06, SC-04, SC-05, REQ-013-AC2, REQ-013-AC3"""
        current = date.fromisoformat(day)
        return (current - timedelta(days=current.weekday())).isoformat()

    def next_week(self, week_start: str) -> str:
        """Implements: UC-05, SC-05, REQ-005-AC1"""
        return (date.fromisoformat(week_start) + timedelta(days=7)).isoformat()

    def previous_week(self, week_start: str) -> str:
        """Implements: UC-05, SC-05, REQ-005-AC2"""
        return (date.fromisoformat(week_start) - timedelta(days=7)).isoformat()
