"""Recipe use cases: create, edit, delete, list and read."""

from ingredient import Ingredient
from plan_repository import PlanRepository
from recipe import Recipe
from recipe_repository import RecipeRepository
from step import Step
from week_calendar import WeekCalendar


class RecipeNotFound(Exception):
    """Raised when no recipe with the given id exists."""


class RecipeInUse(Exception):
    """Raised when a recipe is still used by at least one plan entry."""


class RecipeService:
    """Implements: UC-01, UC-02, UC-03"""

    def __init__(
        self,
        recipe_repository: RecipeRepository,
        plan_repository: PlanRepository,
        week_calendar: WeekCalendar,
    ):
        """Wire the recipe store, the plan store used for the usage check and the calendar."""
        self.recipe_repository = recipe_repository
        self.plan_repository = plan_repository
        self.week_calendar = week_calendar

    def create_recipe(
        self,
        title: str,
        servings: int,
        ingredients: list[Ingredient],
        steps: list[str],
    ) -> Recipe:
        """Implements: UC-01, UC-02, SC-01, REQ-001-AC1, REQ-014-AC1"""
        recipe = Recipe(title=title, servings=servings)
        recipe.ingredients = [
            Ingredient(name=ingredient.name, amount=ingredient.amount, unit=ingredient.unit)
            for ingredient in ingredients
        ]
        recipe.steps = [
            Step(position=position, text=text)
            for position, text in enumerate(steps, start=1)
        ]
        return self.recipe_repository.save(recipe)

    def update_recipe(
        self,
        recipe_id: int,
        title: str,
        servings: int,
        ingredients: list[Ingredient],
        steps: list[str],
    ) -> Recipe:
        """Implements: UC-02, UC-01, SC-02, REQ-002-AC1, REQ-002-AC2, REQ-002-AC3, REQ-014-AC2"""
        recipe = self.recipe_repository.find_by_id(recipe_id)
        if recipe is None:
            raise RecipeNotFound(f"No recipe with id {recipe_id}")
        recipe.title = title
        recipe.servings = servings
        recipe.ingredients = [
            Ingredient(name=ingredient.name, amount=ingredient.amount, unit=ingredient.unit)
            for ingredient in ingredients
        ]
        recipe.steps = [
            Step(position=position, text=text)
            for position, text in enumerate(steps, start=1)
        ]
        return self.recipe_repository.update(recipe)

    def delete_recipe(self, recipe_id: int) -> None:
        """Implements: UC-03, UC-04, SC-03, SC-08, REQ-003-AC1, REQ-003-AC2, REQ-003-AC3"""
        recipe = self.recipe_repository.find_by_id(recipe_id)
        if recipe is None:
            raise RecipeNotFound(f"No recipe with id {recipe_id}")
        if self.plan_repository.is_recipe_planned(recipe_id):
            raise RecipeInUse(
                f"Recipe {recipe_id} is still used in a plan and cannot be deleted"
            )
        self.recipe_repository.delete(recipe_id)

    def list_recipes(self) -> list[Recipe]:
        """Implements: UC-01, UC-02, UC-04, UC-06, SC-01, REQ-001-AC1, REQ-002-AC1, REQ-006-AC4"""
        return self.recipe_repository.find_all()

    def get_recipe(self, recipe_id: int) -> Recipe:
        """Implements: UC-02, UC-01, SC-02, REQ-001-AC2, REQ-001-AC3"""
        recipe = self.recipe_repository.find_by_id(recipe_id)
        if recipe is None:
            raise RecipeNotFound(f"No recipe with id {recipe_id}")
        return recipe
