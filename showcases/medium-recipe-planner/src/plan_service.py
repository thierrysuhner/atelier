"""Plan use cases: read a week, fill, change and empty a slot."""

from plan_entry import PlanEntry
from plan_repository import EntryNotFound, PlanRepository
from recipe_repository import RecipeRepository
from recipe_service import RecipeNotFound
from week_calendar import DAYS, SLOTS, WeekCalendar
from week_plan import WeekPlan


class InvalidSlot(Exception):
    """Raised when the day or the meal slot is not one of the allowed values."""


class PlanService:
    """Implements: UC-04, UC-05"""

    def __init__(
        self,
        plan_repository: PlanRepository,
        recipe_repository: RecipeRepository,
        week_calendar: WeekCalendar,
    ):
        """Wire the plan store, the recipe store and the calendar."""
        self.plan_repository = plan_repository
        self.recipe_repository = recipe_repository
        self.week_calendar = week_calendar

    def get_week(self, week_start: str) -> WeekPlan:
        """Implements: UC-05, UC-04, UC-06, SC-05, REQ-004-AC1, REQ-004-AC3, REQ-005-AC1, REQ-005-AC2, REQ-005-AC3, REQ-013-AC1, REQ-016-AC1"""
        monday = self.week_calendar.week_start_of(week_start)
        next_monday = self.week_calendar.next_week(monday)
        previous_monday = self.week_calendar.previous_week(monday)
        days = self.week_calendar.days()
        entries = self.plan_repository.find_by_week(monday)
        return WeekPlan(
            week_start=monday,
            previous_week_start=previous_monday,
            next_week_start=next_monday,
            days=days,
            entry_count=len(entries),
            entries=entries,
        )

    def assign_recipe(
        self,
        week_start: str,
        day: str,
        slot: str,
        recipe_id: int,
        servings: int,
    ) -> PlanEntry:
        """Implements: UC-04, UC-06, SC-04, REQ-004-AC2, REQ-006-AC4, REQ-016-AC2, REQ-016-AC4, REQ-016-AC5"""
        monday = self.week_calendar.week_start_of(week_start)
        self._validate_slot(day, slot)
        recipe = self.recipe_repository.find_by_id(recipe_id)
        if recipe is None:
            raise RecipeNotFound(f"No recipe with id {recipe_id}")
        saved = self.plan_repository.upsert_entry(
            PlanEntry(
                week_start=monday,
                day=day,
                slot=slot,
                servings=servings,
                recipe_id=recipe_id,
            )
        )
        return self._entry_of_slot(monday, day, slot, saved)

    def set_servings(
        self,
        week_start: str,
        day: str,
        slot: str,
        servings: int,
    ) -> PlanEntry:
        """Implements: UC-04, UC-06, SC-09, REQ-006-AC2"""
        monday = self.week_calendar.week_start_of(week_start)
        self._validate_slot(day, slot)
        updated = self.plan_repository.update_servings(monday, day, slot, servings)
        return self._entry_of_slot(monday, day, slot, updated)

    def clear_slot(self, week_start: str, day: str, slot: str) -> None:
        """Implements: UC-04, UC-03, UC-06, SC-08, REQ-003-AC3, REQ-016-AC5"""
        monday = self.week_calendar.week_start_of(week_start)
        self._validate_slot(day, slot)
        self.plan_repository.delete_entry(monday, day, slot)

    def _validate_slot(self, day: str, slot: str) -> None:
        """Refuse a day or a meal slot that is not one of the allowed values."""
        if day not in DAYS or slot not in SLOTS:
            raise InvalidSlot(
                f"Unknown day or meal slot: {day!r} / {slot!r}"
            )

    def _entry_of_slot(
        self,
        week_start: str,
        day: str,
        slot: str,
        fallback: PlanEntry,
    ) -> PlanEntry:
        """Return the stored entry of the slot, read back from the week's entries."""
        for entry in self.plan_repository.find_by_week(week_start):
            if entry.day == day and entry.slot == slot:
                return entry
        return fallback
