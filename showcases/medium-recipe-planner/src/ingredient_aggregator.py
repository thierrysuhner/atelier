"""Pure aggregation of a week's plan entries, their recipes and manual items."""

from manual_item import ManualItem
from plan_entry import PlanEntry
from recipe import Recipe
from shopping_line import ShoppingLine
from shopping_list import ShoppingList


class IngredientAggregator:
    """Implements: UC-06"""

    def aggregate(
        self,
        plan_entries: list[PlanEntry],
        recipes_by_id: dict[int, Recipe],
        manual_items: list[ManualItem],
    ) -> ShoppingList:
        """Implements: UC-06, UC-04, UC-05, UC-07, SC-06, REQ-006-AC1, REQ-006-AC2, REQ-006-AC3, REQ-007-AC1, REQ-007-AC2, REQ-007-AC3, REQ-007-AC4, REQ-007-AC5, REQ-007-AC6, REQ-013-AC3, REQ-015-AC1, REQ-015-AC2, REQ-015-AC3, REQ-016-AC3, REQ-017-AC1"""
        keys: list[tuple[str, str]] = []
        names: dict[tuple[str, str], str] = {}
        units: dict[tuple[str, str], str] = {}
        totals: dict[tuple[str, str], float] = {}

        for entry in plan_entries:
            recipe = recipes_by_id[entry.recipe_id]
            for ingredient in recipe.scaled_ingredients(entry.servings):
                key = (
                    ingredient.name.strip().lower(),
                    ingredient.unit.strip().lower(),
                )
                if key not in totals:
                    totals[key] = 0.0
                    names[key] = ingredient.name.strip()
                    units[key] = ingredient.unit.strip()
                    keys.append(key)
                totals[key] += ingredient.amount

        lines = [
            ShoppingLine(
                name=names[key],
                unit=units[key],
                amount=round(totals[key], 2),
            )
            for key in keys
        ]

        return ShoppingList(
            lines=lines,
            manual_items=list(manual_items),
        )
