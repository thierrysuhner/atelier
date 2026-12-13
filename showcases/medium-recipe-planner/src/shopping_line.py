"""One aggregated ingredient line of a week's shopping list."""


class ShoppingLine:
    """Implements: UC-06"""

    def __init__(self, name: str = "", unit: str = "", amount: float = 0.0):
        """Store the display name, the display unit and the rounded amount."""
        self.name = name
        self.unit = unit
        self.amount = amount
