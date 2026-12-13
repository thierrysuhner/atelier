"""Wiring and entry point of the household recipe planner."""

import os

from fastapi import FastAPI

from api_controller import ApiController
from database import Database
from ingredient_aggregator import IngredientAggregator
from manual_item_repository import ManualItemRepository
from plan_repository import PlanRepository
from plan_service import PlanService
from recipe_repository import RecipeRepository
from recipe_service import RecipeService
from shopping_list_service import ShoppingListService
from week_calendar import WeekCalendar

DATABASE_PATH = os.environ.get(
    "RECIPE_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "planner.db"),
)


def build_controller(database_path: str) -> ApiController:
    """Create the database, the repositories, the services and the controller."""
    database = Database(database_path)
    database.initialize()

    week_calendar = WeekCalendar()
    recipe_repository = RecipeRepository(database)
    plan_repository = PlanRepository(database)
    manual_item_repository = ManualItemRepository(database)

    recipe_service = RecipeService(recipe_repository, plan_repository, week_calendar)
    plan_service = PlanService(plan_repository, recipe_repository, week_calendar)
    shopping_list_service = ShoppingListService(
        plan_repository,
        recipe_repository,
        manual_item_repository,
        week_calendar,
        IngredientAggregator(),
    )
    return ApiController(recipe_service, plan_service, shopping_list_service)


def create_app(database_path: str | None = None) -> FastAPI:
    """Connect the classes and expose the ApiController operations as routes (D-014)."""
    controller = build_controller(database_path or DATABASE_PATH)
    app = FastAPI(title="Household recipe planner")

    # API-01
    @app.get("/api/recipes")
    def list_recipes():
        """Implements: UC-01, UC-05, UC-02, UC-03, UC-04, UC-06, UC-07, REQ-010-AC1, REQ-010-AC2, REQ-011-AC1, REQ-012-AC1"""
        return controller.list_recipes()

    # API-02
    @app.post("/api/recipes")
    def create_recipe(payload: dict):
        """Implements: UC-01, UC-05, SC-01, REQ-012-AC1, REQ-012-AC2"""
        return controller.create_recipe(payload)

    # API-03
    @app.get("/api/recipes/{recipe_id}")
    def get_recipe(recipe_id: int):
        """Implements: UC-02, UC-01, SC-02, REQ-001-AC2"""
        return controller.get_recipe(recipe_id)

    # API-04
    @app.put("/api/recipes/{recipe_id}")
    def update_recipe(recipe_id: int, payload: dict):
        """Implements: UC-02, SC-02, REQ-002-AC1, REQ-002-AC2"""
        return controller.update_recipe(recipe_id, payload)

    # API-05
    @app.delete("/api/recipes/{recipe_id}")
    def delete_recipe(recipe_id: int):
        """Implements: UC-03, UC-04, SC-03, SC-08, REQ-003-AC1, REQ-003-AC2"""
        return controller.delete_recipe(recipe_id)

    # API-06
    @app.get("/api/weeks/{week_start}/plan")
    def get_week_plan(week_start: str):
        """Implements: UC-05, UC-01, UC-02, UC-03, UC-04, UC-06, UC-07, SC-05, SC-10, REQ-005-AC1, REQ-005-AC2, REQ-005-AC3, REQ-011-AC3, REQ-012-AC1, REQ-013-AC1"""
        return controller.get_week_plan(week_start)

    # API-07
    @app.put("/api/weeks/{week_start}/plan/{day}/{slot}")
    def assign_recipe(week_start: str, day: str, slot: str, payload: dict):
        """Implements: UC-04, UC-06, SC-04, SC-09, REQ-004-AC2, REQ-016-AC4, REQ-006-AC2"""
        return controller.assign_recipe(week_start, day, slot, payload)

    # API-08
    @app.get("/api/weeks/{week_start}/shopping-list")
    def get_shopping_list(week_start: str):
        """Implements: UC-06, UC-01, UC-02, UC-03, UC-04, UC-05, UC-07, SC-06, REQ-011-AC2, REQ-012-AC2, REQ-017-AC1, REQ-017-AC2"""
        return controller.get_shopping_list(week_start)

    # API-09
    @app.post("/api/weeks/{week_start}/shopping-list/items")
    def add_manual_item(week_start: str, payload: dict):
        """Implements: UC-07, UC-06, SC-07, REQ-008-AC1, REQ-017-AC3"""
        return controller.add_manual_item(week_start, payload)

    # API-10
    @app.delete("/api/weeks/{week_start}/shopping-list/items/{item_id}")
    def delete_manual_item(week_start: str, item_id: int):
        """Implements: UC-07, UC-06, SC-07, REQ-008-AC3, REQ-008-AC1, REQ-017-AC3"""
        return controller.delete_manual_item(week_start, item_id)

    # The two operations the design states on the controller itself (D-011, D-014)
    # are wired from the controller method objects, so the route table follows the
    # designed ApiController operations instead of a copy of them.
    extra_routes = [
        ("/", ["GET"], controller.index_page),
        (
            "/api/weeks/{week_start}/plan/{day}/{slot}",
            ["DELETE"],
            controller.clear_slot,
        ),
    ]
    for path, methods, handler in extra_routes:
        app.add_api_route(path, handler, methods=methods, response_model=None)

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="127.0.0.1", port=8000)
