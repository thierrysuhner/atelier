"""A stored recipe with its ingredients and its ordered steps."""

from fractions import Fraction

from ingredient import Ingredient


class Recipe:
    """Implements: UC-01, UC-02, UC-06"""

    def __init__(
        self,
        id: int | None = None,
        title: str = "",
        servings: int = 0,
        ingredients: list[Ingredient] | None = None,
        steps: list | None = None,
    ):
        """Hold the recipe's own stored values; nothing is scaled here."""
        self.id = id
        self.title = title
        self.servings = servings
        self.ingredients = list(ingredients) if ingredients is not None else []
        self.steps = list(steps) if steps is not None else []

    def scaled_ingredients(self, entry_servings: int) -> list[Ingredient]:
        """Implements: UC-06, UC-04, SC-06, REQ-006-AC1, REQ-006-AC3, REQ-006-AC4"""
        factor = Fraction(entry_servings, self.servings)
        scaled = []
        for ingredient in self.ingredients:
            exact_amount = Fraction(str(ingredient.amount)) * factor
            scaled.append(
                Ingredient(
                    name=ingredient.name,
                    amount=float(exact_amount),
                    unit=ingredient.unit,
                )
            )
        return scaled
