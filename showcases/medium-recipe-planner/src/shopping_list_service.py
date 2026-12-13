"""Shopping-list use cases: load a week's data, aggregate it, manage manual items."""

from ingredient_aggregator import IngredientAggregator
from manual_item_repository import ManualItemRepository
from plan_repository import PlanRepository
from recipe_repository import RecipeRepository
from shopping_list import ShoppingList
from week_calendar import WeekCalendar


class ShoppingListService:
    """Implements: UC-06, UC-07"""

    def __init__(
        self,
        plan_repository: PlanRepository,
        recipe_repository: RecipeRepository,
        manual_item_repository: ManualItemRepository,
        week_calendar: WeekCalendar,
        ingredient_aggregator: IngredientAggregator,
    ):
        """Wire the stores, the calendar and the pure aggregator."""
        self.plan_repository = plan_repository
        self.recipe_repository = recipe_repository
        self.manual_item_repository = manual_item_repository
        self.week_calendar = week_calendar
        self.ingredient_aggregator: IngredientAggregator = ingredient_aggregator

    def get_shopping_list(self, week_start: str) -> ShoppingList:
        """Implements: UC-06, SC-06"""
        monday = self.week_calendar.week_start_of(week_start)
        plan_entries = self.plan_repository.find_by_week(monday)
        recipes_by_id = {}
        for entry in plan_entries:
            if entry.recipe_id not in recipes_by_id:
                recipe = self.recipe_repository.find_by_id(entry.recipe_id)
                if recipe is not None:
                    recipes_by_id[entry.recipe_id] = recipe
        manual_items = self.manual_item_repository.find_by_week(monday)
        shopping_list = self.ingredient_aggregator.aggregate(
            plan_entries, recipes_by_id, manual_items
        )
        shopping_list.week_start = monday
        return shopping_list

    def add_manual_item(self, week_start: str, text: str):
        """Implements: UC-07, SC-07, REQ-008-AC1, REQ-008-AC2"""
        monday = self.week_calendar.week_start_of(week_start)
        return self.manual_item_repository.add(monday, text)

    def delete_manual_item(self, week_start: str, item_id: int) -> None:
        """Implements: UC-07, SC-07, REQ-008-AC3, REQ-008-AC1"""
        monday = self.week_calendar.week_start_of(week_start)
        self.manual_item_repository.delete(monday, item_id)
