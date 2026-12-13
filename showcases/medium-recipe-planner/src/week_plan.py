"""The plan of one Monday-to-Sunday week together with its neighbours."""

from plan_entry import PlanEntry


class WeekPlan:
    """Implements: UC-04, UC-05, UC-06"""

    def __init__(
        self,
        week_start: str = "",
        previous_week_start: str = "",
        next_week_start: str = "",
        days: list[str] | None = None,
        entry_count: int = 0,
        entries: list[PlanEntry] | None = None,
    ):
        """Store the week's Monday, the neighbouring Mondays and the week's entries."""
        self.week_start = week_start
        self.previous_week_start = previous_week_start
        self.next_week_start = next_week_start
        self.days = list(days) if days is not None else []
        self.entry_count = entry_count
        self.entries = list(entries) if entries is not None else []
