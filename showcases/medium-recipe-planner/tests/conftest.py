"""Shared fixtures and helpers for the household meal-planner tests.

Tests are built from the requirements and the public code signatures only.
Every test gets its own database file via ``tmp_path`` so nothing is shared.
"""

from types import SimpleNamespace

import pytest

from database import Database
from recipe_repository import RecipeRepository
from plan_repository import PlanRepository
from manual_item_repository import ManualItemRepository
from week_calendar import WeekCalendar
from ingredient_aggregator import IngredientAggregator
from recipe_service import RecipeService
from plan_service import PlanService
from shopping_list_service import ShoppingListService


def build_services(db_path):
    """Build a fresh service stack backed by the database at ``db_path``."""
    db = Database(db_path)
    db.initialize()
    cal = WeekCalendar()
    aggregator = IngredientAggregator()
    recipe_repo = RecipeRepository(db)
    plan_repo = PlanRepository(db)
    manual_repo = ManualItemRepository(db)
    return SimpleNamespace(
        database=db,
        recipes=recipe_repo,
        plans=plan_repo,
        manual=manual_repo,
        calendar=cal,
        recipe=RecipeService(recipe_repo, plan_repo, cal),
        plan=PlanService(plan_repo, recipe_repo, cal),
        aggregator=aggregator,
        shopping=ShoppingListService(
            plan_repo, recipe_repo, manual_repo, cal, aggregator
        ),
    )


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "household.db")


@pytest.fixture
def services(db_path):
    return build_services(db_path)


@pytest.fixture
def client(db_path):
    from fastapi.testclient import TestClient
    from main import create_app

    with TestClient(create_app(db_path)) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

MONDAY = "2024-01-01"          # a Monday
NEXT_MONDAY = "2024-01-08"
PREV_MONDAY = "2023-12-25"
SUNDAY = "2024-01-07"
PREV_SUNDAY = "2023-12-31"

WEEK_DAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
SLOTS = ["breakfast", "lunch", "dinner"]


def step_texts(recipe):
    """Return the ordered step texts of a recipe, whatever the step type is."""
    out = []
    for step in recipe.steps or []:
        if isinstance(step, str):
            out.append(step)
        elif hasattr(step, "text"):
            out.append(step.text)
        else:  # pragma: no cover - defensive
            out.append(str(step))
    return out


def ingredient_tuples(recipe):
    return [(i.name, i.amount, i.unit) for i in (recipe.ingredients or [])]


def line_keys(shopping_list):
    return {
        (line.name.strip().lower(), line.unit.strip().lower())
        for line in (shopping_list.lines or [])
    }


def line_amount(shopping_list, name, unit):
    """Amount of the single line matching name/unit (case-insensitive, trimmed)."""
    matches = [
        line
        for line in (shopping_list.lines or [])
        if line.name.strip().lower() == name.strip().lower()
        and line.unit.strip().lower() == unit.strip().lower()
    ]
    assert len(matches) == 1, f"expected exactly one line for {name!r}/{unit!r}, got {matches}"
    return matches[0].amount


def manual_texts(shopping_list):
    out = []
    for item in shopping_list.manual_items or []:
        out.append(getattr(item, "text", item))
    return out


# --- JSON helpers (tolerant to common envelope shapes) ---------------------

def as_list(payload, key):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get(key), list):
            return payload[key]
        for value in payload.values():
            if isinstance(value, list):
                return value
    return []


def as_object(payload, key):
    if isinstance(payload, dict) and isinstance(payload.get(key), dict):
        return payload[key]
    return payload


def json_step_texts(recipe_json):
    out = []
    for step in recipe_json.get("steps") or []:
        if isinstance(step, str):
            out.append(step)
        elif isinstance(step, dict):
            out.append(step.get("text"))
        else:  # pragma: no cover
            out.append(str(step))
    return out


def json_ingredients(recipe_json):
    return [
        (i.get("name"), i.get("amount"), i.get("unit"))
        for i in (recipe_json.get("ingredients") or [])
    ]


def json_entries(plan_json):
    return as_list(plan_json, "entries")


def json_lines(shopping_json):
    return as_list(shopping_json, "lines")


def json_manual(shopping_json):
    return as_list(shopping_json, "manual_items")


def json_manual_text(item):
    if isinstance(item, dict):
        return item.get("text", item.get("name"))
    return item
