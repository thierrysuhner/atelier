"""The shopping list of one week: aggregated lines plus manual items."""

from manual_item import ManualItem
from shopping_line import ShoppingLine


class ShoppingList:
    """Implements: UC-06, UC-07"""

    def __init__(
        self,
        week_start: str = "",
        lines: list[ShoppingLine] | None = None,
        manual_items: list[ManualItem] | None = None,
    ):
        """Store the week's Monday, its aggregated lines and its manual items."""
        self.week_start = week_start
        self.lines = list(lines) if lines is not None else []
        self.manual_items = list(manual_items) if manual_items is not None else []
