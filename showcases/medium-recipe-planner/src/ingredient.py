"""A single ingredient line of a recipe."""


class Ingredient:
    """Implements: UC-01, UC-02, UC-06"""

    def __init__(self, name: str = "", amount: float = 0.0, unit: str = ""):
        """Store the name, amount and unit exactly as they were given."""
        self.name = name
        self.amount = amount
        self.unit = unit
