"""An extra shopping-list item typed in by hand for one week."""


class ManualItem:
    """Implements: UC-07"""

    def __init__(self, id: int | None = None, week_start: str = "", text: str = ""):
        """Store the item's id, the Monday of its week and its text."""
        self.id = id
        self.week_start = week_start
        self.text = text
