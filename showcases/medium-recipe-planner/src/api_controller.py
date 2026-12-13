"""JSON API of the household recipe planner."""

import os
from datetime import date, timedelta

from fastapi import HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response

from ingredient import Ingredient
from manual_item_repository import ItemNotFound
from plan_repository import EntryNotFound
from plan_service import InvalidSlot, PlanService
from recipe_service import RecipeInUse, RecipeNotFound, RecipeService
from shopping_list_service import ShoppingListService
from week_calendar import SLOTS

INDEX_PAGE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "index.html"
)


class ValidationError(Exception):
    """Raised when a request payload is missing or carries an unusable value."""


def _number(value) -> float | int:
    """Show a whole number without decimal places, keep the rest as a float."""
    number = float(value)
    if number.is_integer():
        return int(number)
    return number


def _recipe_json(recipe) -> dict:
    """Serialise one recipe with its ingredients and ordered steps."""
    return {
        "id": recipe.id,
        "title": recipe.title,
        "servings": recipe.servings,
        "ingredients": [
            {
                "name": ingredient.name,
                "amount": _number(ingredient.amount),
                "unit": ingredient.unit,
            }
            for ingredient in recipe.ingredients
        ],
        "steps": [
            {"position": step.position, "text": step.text}
            for step in recipe.steps
        ],
    }


def _plan_entry_json(entry) -> dict | None:
    """Serialise one plan entry, or None for an empty slot."""
    if entry is None:
        return None
    return {
        "id": entry.id,
        "week_start": entry.week_start,
        "day": entry.day,
        "slot": entry.slot,
        "servings": entry.servings,
        "recipe_id": entry.recipe_id,
    }


def _manual_item_json(item) -> dict:
    """Serialise one manual shopping-list item."""
    return {"id": item.id, "week_start": item.week_start, "text": item.text}


class ApiController:
    """Implements: UC-01, UC-02, UC-03, UC-04, UC-05, UC-06, UC-07"""

    def __init__(
        self,
        recipe_service: RecipeService,
        plan_service: PlanService,
        shopping_list_service: ShoppingListService,
    ):
        """Wire the three services behind the JSON API."""
        self.recipe_service = recipe_service
        self.plan_service = plan_service
        self.shopping_list_service = shopping_list_service

    def index_page(self) -> HTMLResponse:
        """Implements: UC-01, UC-05, UC-02, UC-03, UC-04, UC-06, UC-07, SC-01, SC-10, REQ-010-AC1, REQ-012-AC1, REQ-011-AC1"""
        with open(INDEX_PAGE_PATH, encoding="utf-8") as page:
            shell = page.read()
        return HTMLResponse(content=shell, status_code=200)

    def list_recipes(self) -> JSONResponse:
        """Implements: UC-01, UC-02, UC-03, UC-04, UC-05, UC-06, UC-07, REQ-010-AC1, REQ-010-AC2, REQ-011-AC1, REQ-012-AC1"""
        recipes = self.recipe_service.list_recipes()
        return JSONResponse(
            status_code=200,
            content={"recipes": [_recipe_json(recipe) for recipe in recipes]},
        )

    def create_recipe(self, payload: dict) -> JSONResponse:
        """Implements: UC-01, UC-05, SC-01, REQ-012-AC1, REQ-012-AC2"""
        try:
            title, servings, ingredients, steps = self._parse_recipe_payload(payload)
        except ValidationError as error:
            raise HTTPException(status_code=400, detail=str(error))
        recipe = self.recipe_service.create_recipe(title, servings, ingredients, steps)
        recipes = self.recipe_service.list_recipes()
        return JSONResponse(
            status_code=201,
            content={
                "recipe": _recipe_json(recipe),
                "recipes": [_recipe_json(item) for item in recipes],
            },
        )

    def get_recipe(self, recipe_id: int) -> JSONResponse:
        """Implements: UC-02, UC-01, SC-02, REQ-001-AC2"""
        try:
            recipe = self.recipe_service.get_recipe(recipe_id)
        except RecipeNotFound as error:
            raise HTTPException(status_code=404, detail=str(error))
        return JSONResponse(status_code=200, content=_recipe_json(recipe))

    def update_recipe(self, recipe_id: int, payload: dict) -> JSONResponse:
        """Implements: UC-02, SC-02, REQ-002-AC1, REQ-002-AC2"""
        try:
            title, servings, ingredients, steps = self._parse_recipe_payload(payload)
        except ValidationError as error:
            raise HTTPException(status_code=400, detail=str(error))
        try:
            recipe = self.recipe_service.update_recipe(
                recipe_id, title, servings, ingredients, steps
            )
        except RecipeNotFound as error:
            raise HTTPException(status_code=404, detail=str(error))
        return JSONResponse(status_code=200, content=_recipe_json(recipe))

    def delete_recipe(self, recipe_id: int) -> JSONResponse:
        """Implements: UC-03, UC-04, SC-03, SC-08, REQ-003-AC1, REQ-003-AC2"""
        try:
            self.recipe_service.delete_recipe(recipe_id)
        except RecipeNotFound as error:
            raise HTTPException(status_code=404, detail=str(error))
        except RecipeInUse as error:
            raise HTTPException(status_code=409, detail=str(error))
        return Response(status_code=204)

    def get_week_plan(self, week_start: str) -> JSONResponse:
        """Implements: UC-05, UC-01, UC-02, UC-03, UC-04, UC-06, UC-07, SC-05, SC-10, REQ-005-AC1, REQ-005-AC2, REQ-005-AC3, REQ-011-AC3, REQ-012-AC1, REQ-013-AC1"""
        monday = self._normalise_week_start(week_start)
        week = self.plan_service.get_week(monday)
        days = []
        for day in week.days:
            slots = []
            for slot in SLOTS:
                entry = None
                for candidate in week.entries:
                    if candidate.day == day and candidate.slot == slot:
                        entry = candidate
                        break
                slots.append({"slot": slot, "entry": _plan_entry_json(entry)})
            days.append({"day": day, "slots": slots})
        return JSONResponse(
            status_code=200,
            content={
                "week_start": week.week_start,
                "previous_week_start": week.previous_week_start,
                "next_week_start": week.next_week_start,
                "entry_count": week.entry_count,
                "entries": [
                    _plan_entry_json(entry) for entry in week.entries
                ],
                "days": days,
            },
        )

    def assign_recipe(
        self,
        week_start: str,
        day: str,
        slot: str,
        payload: dict,
    ) -> JSONResponse:
        """Implements: UC-04, UC-06, SC-04, SC-09, REQ-004-AC2, REQ-016-AC4, REQ-006-AC2"""
        monday = self._normalise_week_start(week_start)
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="the body must be a JSON object")
        try:
            servings = self._positive_int(payload.get("servings"), "servings")
        except ValidationError as error:
            raise HTTPException(status_code=400, detail=str(error))
        recipe_id = payload.get("recipe_id")
        try:
            if recipe_id is None:
                entry = self.plan_service.set_servings(monday, day, slot, servings)
            else:
                try:
                    recipe_key = int(recipe_id)
                except (TypeError, ValueError):
                    raise RecipeNotFound(f"No recipe with id {recipe_id}")
                entry = self.plan_service.assign_recipe(
                    monday, day, slot, recipe_key, servings
                )
        except RecipeNotFound as error:
            raise HTTPException(status_code=404, detail=str(error))
        except InvalidSlot as error:
            raise HTTPException(status_code=400, detail=str(error))
        except EntryNotFound as error:
            raise HTTPException(
                status_code=400,
                detail=f"No recipe_id was given and the slot is empty: {error}",
            )
        return JSONResponse(status_code=200, content=_plan_entry_json(entry))

    def clear_slot(self, week_start: str, day: str, slot: str) -> JSONResponse:
        """Implements: UC-04, UC-03, UC-06, SC-08, REQ-003-AC3, REQ-016-AC5"""
        monday = self._normalise_week_start(week_start)
        try:
            self.plan_service.clear_slot(monday, day, slot)
        except InvalidSlot as error:
            raise HTTPException(status_code=400, detail=str(error))
        return Response(status_code=204)

    def get_shopping_list(self, week_start: str) -> JSONResponse:
        """Implements: UC-06, UC-01, UC-02, UC-03, UC-04, UC-05, UC-07, SC-06, REQ-011-AC2, REQ-012-AC2, REQ-017-AC1, REQ-017-AC2"""
        monday = self._normalise_week_start(week_start)
        shopping_list = self.shopping_list_service.get_shopping_list(monday)
        return JSONResponse(
            status_code=200,
            content={
                "week_start": shopping_list.week_start,
                "lines": [
                    {
                        "name": line.name,
                        "unit": line.unit,
                        "amount": _number(line.amount),
                    }
                    for line in shopping_list.lines
                ],
                "manual_items": [
                    _manual_item_json(item) for item in shopping_list.manual_items
                ],
            },
        )

    def add_manual_item(self, week_start: str, payload: dict) -> JSONResponse:
        """Implements: UC-07, UC-06, SC-07, REQ-008-AC1, REQ-017-AC3"""
        monday = self._normalise_week_start(week_start)
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="the body must be a JSON object")
        text = payload.get("text")
        if text is None or not str(text).strip():
            raise HTTPException(status_code=400, detail="the item text must not be empty")
        item = self.shopping_list_service.add_manual_item(monday, str(text))
        return JSONResponse(status_code=201, content=_manual_item_json(item))

    def delete_manual_item(self, week_start: str, item_id: int) -> JSONResponse:
        """Implements: UC-07, UC-06, SC-07, REQ-008-AC3, REQ-008-AC1, REQ-017-AC3"""
        monday = self._normalise_week_start(week_start)
        try:
            self.shopping_list_service.delete_manual_item(monday, item_id)
        except ItemNotFound as error:
            raise HTTPException(status_code=404, detail=str(error))
        return Response(status_code=204)

    def _normalise_week_start(self, week_start: str) -> str:
        """Return the ISO date of the Monday of the week, or 400 for a bad date."""
        try:
            day = date.fromisoformat(str(week_start))
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400,
                detail=f"{week_start!r} is not a valid ISO date",
            )
        return (day - timedelta(days=day.weekday())).isoformat()

    def _parse_recipe_payload(self, payload: dict):
        """Read title, servings, ingredients and steps out of a request body."""
        if not isinstance(payload, dict):
            raise ValidationError("the request body must be a JSON object")
        title = payload.get("title")
        if title is None:
            raise ValidationError("title is required")
        if not str(title).strip():
            raise ValidationError("the title must not be empty")
        if "servings" not in payload or payload.get("servings") is None:
            raise ValidationError("servings is required")
        servings = self._positive_int(payload.get("servings"), "servings")
        raw_ingredients = payload.get("ingredients") or []
        if not isinstance(raw_ingredients, list):
            raise ValidationError("ingredients must be a list")
        ingredients = []
        for raw in raw_ingredients:
            if not isinstance(raw, dict):
                raise ValidationError(
                    "each ingredient must be an object with name, amount and unit"
                )
            try:
                amount = float(raw.get("amount", 0))
            except (TypeError, ValueError):
                raise ValidationError("each ingredient amount must be a number")
            ingredients.append(
                Ingredient(
                    name=str(raw.get("name", "")),
                    amount=amount,
                    unit=str(raw.get("unit", "")),
                )
            )
        raw_steps = payload.get("steps") or []
        if not isinstance(raw_steps, list):
            raise ValidationError("steps must be a list")
        steps = [str(text) for text in raw_steps]
        return str(title), servings, ingredients, steps

    def _positive_int(self, value, field: str) -> int:
        """Read a positive whole number out of a payload value."""
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValidationError(f"the {field} number must be a positive number")
        if number <= 0:
            raise ValidationError(f"the {field} number must be a positive number")
        return number
