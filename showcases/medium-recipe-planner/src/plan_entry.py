"""One recipe placed in one meal slot of one week."""


class PlanEntry:
    """Implements: UC-04, UC-06"""

    def __init__(
        self,
        id: int | None = None,
        week_start: str = "",
        day: str = "",
        slot: str = "",
        servings: int = 0,
        recipe_id: int | None = None,
    ):
        """Store the week, the day, the slot, the servings and the planned recipe."""
        self.id = id
        self.week_start = week_start
        self.day = day
        self.slot = slot
        self.servings = servings
        self.recipe_id = recipe_id
