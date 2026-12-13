"""Shared helpers and fixtures for the system tests.

The tests talk to the deployed household planner over HTTP only: no import of
the application code, no database access. The address of the running app is
read from the environment and every created value carries a random suffix so
the tests can share one deployment.
"""

import itertools
import json
import os
import random
import urllib.error
import urllib.request
import uuid
from datetime import date, timedelta

import pytest

BASE_URL = (
    os.environ.get("SYSTEM_BASE_URL")
    or os.environ["SYSTEM_URL_HOUSEHOLD_WEB_SERVER"]
).rstrip("/")

DAY_NAMES = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def parse(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def unique(prefix="Recipe"):
    return "{} {}".format(prefix, uuid.uuid4().hex[:10])


def pick_object(payload, key):
    """The object the API wraps in an envelope, or the payload itself."""
    if isinstance(payload, dict) and isinstance(payload.get(key), dict):
        return payload[key]
    return payload


def items(payload, *keys):
    """The list of records in a payload, envelope key first, else any list."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            if isinstance(payload.get(key), list):
                return payload[key]
        for value in payload.values():
            if isinstance(value, list):
                return value
    return []


def field(record, *names):
    if isinstance(record, dict):
        for name in names:
            if name in record:
                return record[name]
    return None


def normalized(value):
    return str(value if value is not None else "").strip().lower()


def week_start(weeks_from_now):
    """The ISO date of a Monday, a whole number of weeks from this week."""
    day = date.today() + timedelta(weeks=weeks_from_now)
    return (day - timedelta(days=day.weekday())).isoformat()


def a_fresh_week():
    """A Monday far away that no other test (and no earlier run) plans on."""
    return week_start(random.randint(600, 2000))


def as_number(value):
    if isinstance(value, (int, float)):
        return float(value)
    return float(str(value).strip())


def step_texts(steps):
    texts = []
    for step in steps or []:
        if isinstance(step, dict):
            text = field(step, "text", "instruction", "description", "step", "content")
            texts.append(None if text is None else str(text))
        else:
            texts.append(None if step is None else str(step))
    return texts


def ingredient_triples(ingredients):
    triples = []
    for ingredient in ingredients or []:
        if not isinstance(ingredient, dict):
            continue
        triples.append(
            (
                field(ingredient, "name"),
                as_number(field(ingredient, "amount", "quantity")),
                field(ingredient, "unit"),
            )
        )
    return triples


def entry_day(entry):
    return normalized(field(entry, "day", "weekday", "day_of_week"))


def entry_slot(entry):
    return normalized(field(entry, "slot", "meal", "meal_slot"))


def entry_recipe_id(entry):
    value = field(entry, "recipe_id", "recipe")
    if isinstance(value, dict):
        return value.get("id")
    return value


def entry_servings(entry):
    value = field(entry, "servings", "portions")
    return None if value is None else as_number(value)


def manual_text(item):
    return field(item, "text", "label", "name", "title")


def manual_id(item):
    return field(item, "id", "item_id")


def split_shopping(payload):
    """Return (aggregated lines, manual items) of a shopping list answer."""
    lines = []
    manual = []
    records = payload if isinstance(payload, list) else None
    if records is None and isinstance(payload, dict):
        collected = []
        for key, value in payload.items():
            if key in ("week_start", "previous_week_start", "next_week_start"):
                continue
            if isinstance(value, list):
                collected.extend(value)
        records = collected
    for record in records or []:
        if not isinstance(record, dict):
            continue
        if field(record, "amount", "quantity") is not None:
            lines.append(record)
        else:
            manual.append(record)
    return lines, manual


# ---------------------------------------------------------------------------
# the API client used by the tests
# ---------------------------------------------------------------------------

class Api:
    def __init__(self, base):
        self.base = base

    # -- transport ---------------------------------------------------------
    def request(self, method, path, body=None, raw=None):
        headers = {"Accept": "application/json"}
        data = None
        if raw is not None:
            data = raw.encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8")

    def page(self, path="/"):
        headers = {"Accept": "text/html"}
        request = urllib.request.Request(self.base + path, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return (
                    response.status,
                    response.headers.get("Content-Type", ""),
                    response.read().decode("utf-8"),
                )
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get("Content-Type", ""), error.read().decode("utf-8")

    # -- recipes -----------------------------------------------------------
    def post_recipe(self, title, servings=4, ingredients=None, steps=None):
        body = {
            "title": title,
            "servings": servings,
            "ingredients": list(
                ingredients
                if ingredients is not None
                else [{"name": "Rice", "amount": 200, "unit": "g"}]
            ),
            "steps": list(steps if steps is not None else ["Cook the rice"]),
        }
        return self.request("POST", "/api/recipes", body)

    def create_recipe(self, title=None, servings=4, ingredients=None, steps=None):
        status, text = self.post_recipe(title or unique(), servings, ingredients, steps)
        assert status in (200, 201), "creating a recipe failed: {} {}".format(status, text)
        recipe = pick_object(parse(text), "recipe")
        assert isinstance(recipe, dict) and recipe.get("id") is not None, text
        return recipe

    def recipes(self):
        status, text = self.request("GET", "/api/recipes")
        assert status == 200, "GET /api/recipes -> {} {}".format(status, text)
        return items(parse(text), "recipes")

    def recipe_by_id(self, recipe_id):
        for recipe in self.recipes():
            if recipe.get("id") == recipe_id:
                return recipe
        return None

    def get_recipe(self, recipe_id):
        return self.request("GET", "/api/recipes/{}".format(recipe_id))

    def recipe(self, recipe_id):
        status, text = self.get_recipe(recipe_id)
        assert status == 200, "GET /api/recipes/{} -> {} {}".format(recipe_id, status, text)
        recipe = pick_object(parse(text), "recipe")
        assert isinstance(recipe, dict), text
        return recipe

    def put_recipe(self, recipe_id, title, servings=4, ingredients=None, steps=None):
        body = {
            "title": title,
            "servings": servings,
            "ingredients": list(
                ingredients
                if ingredients is not None
                else [{"name": "Rice", "amount": 200, "unit": "g"}]
            ),
            "steps": list(steps if steps is not None else ["Cook the rice"]),
        }
        return self.request("PUT", "/api/recipes/{}".format(recipe_id), body)

    def update_recipe(self, recipe_id, title, servings=4, ingredients=None, steps=None):
        status, text = self.put_recipe(recipe_id, title, servings, ingredients, steps)
        assert status in (200, 201), "updating recipe {} failed: {} {}".format(
            recipe_id, status, text
        )
        recipe = pick_object(parse(text), "recipe")
        assert isinstance(recipe, dict), text
        return recipe

    def delete_recipe(self, recipe_id):
        return self.request("DELETE", "/api/recipes/{}".format(recipe_id))

    # -- week plan ---------------------------------------------------------
    def plan(self, week):
        return self.request("GET", "/api/weeks/{}/plan".format(week))

    def plan_payload(self, week):
        status, text = self.plan(week)
        assert status == 200, "GET plan of {} -> {} {}".format(week, status, text)
        return parse(text)

    def entries(self, week):
        return items(self.plan_payload(week), "entries", "plan", "plan_entries")

    def put_slot(self, week, day, slot, recipe_id=None, servings=4):
        body = {}
        if recipe_id is not None:
            body["recipe_id"] = recipe_id
        if servings is not None:
            body["servings"] = servings
        return self.request(
            "PUT", "/api/weeks/{}/plan/{}/{}".format(week, day, slot), body
        )

    def assign(self, week, day, slot, recipe_id, servings=4):
        """Assign a recipe to a slot, tolerating the day/slot text format."""
        last = (None, "")
        for day_text in self.variants(day):
            for slot_text in self.variants(slot):
                status, text = self.put_slot(week, day_text, slot_text, recipe_id, servings)
                if status in (200, 201):
                    return parse(text)
                last = (status, text)
        raise AssertionError(
            "assigning {} to {}/{} failed: {} {}".format(
                recipe_id, day, slot, last[0], last[1]
            )
        )

    @staticmethod
    def variants(name):
        seen = []
        for candidate in (name, name.lower(), name.strip().capitalize(), name.upper()):
            if candidate not in seen:
                seen.append(candidate)
        return seen

    def clear_slot(self, week, day, slot):
        last = (None, "")
        for day_text in self.variants(day):
            for slot_text in self.variants(slot):
                status, text = self.request(
                    "DELETE",
                    "/api/weeks/{}/plan/{}/{}".format(week, day_text, slot_text),
                )
                if status in (200, 204):
                    return status, text
                last = (status, text)
        raise AssertionError(
            "clearing {}/{} of {} failed: {} {}".format(day, slot, week, last[0], last[1])
        )

    def entry(self, week, day, slot):
        for entry in self.entries(week):
            if entry_day(entry) == normalized(day) and entry_slot(entry) == normalized(slot):
                return entry
        return None

    # -- shopping list -----------------------------------------------------
    def shopping(self, week):
        return self.request("GET", "/api/weeks/{}/shopping-list".format(week))

    def shopping_payload(self, week):
        status, text = self.shopping(week)
        assert status == 200, "GET shopping list of {} -> {} {}".format(week, status, text)
        return parse(text)

    def shopping_parts(self, week):
        return split_shopping(self.shopping_payload(week))

    def add_manual(self, week, text):
        return self.request(
            "POST", "/api/weeks/{}/shopping-list/items".format(week), {"text": text}
        )

    def add_manual_item(self, week, text):
        status, body = self.add_manual(week, text)
        assert status in (200, 201), "adding manual item failed: {} {}".format(status, body)
        item = pick_object(parse(body), "item")
        assert isinstance(item, dict) and manual_id(item) is not None, body
        return item

    def delete_manual(self, week, item_id):
        return self.request(
            "DELETE", "/api/weeks/{}/shopping-list/items/{}".format(week, item_id)
        )


# The small pure helpers are also reachable from the fixture, so the test
# modules need no imports at all.
for _helper in (
    "parse",
    "unique",
    "pick_object",
    "items",
    "field",
    "normalized",
    "week_start",
    "a_fresh_week",
    "as_number",
    "step_texts",
    "ingredient_triples",
    "entry_day",
    "entry_slot",
    "entry_recipe_id",
    "entry_servings",
    "manual_text",
    "manual_id",
    "split_shopping",
):
    setattr(Api, _helper, staticmethod(globals()[_helper]))


@pytest.fixture(scope="session")
def api():
    return Api(BASE_URL)


@pytest.fixture(scope="session")
def fresh_week():
    """Factory: Mondays far away and three weeks apart, unused by other tests."""
    base = random.randint(700, 20000)
    counter = itertools.count()

    def make():
        return week_start(base + 3 * next(counter))

    return make
