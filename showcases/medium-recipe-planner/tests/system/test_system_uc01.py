"""System tests for UC-01 (create a recipe) against the deployed web app.

Everything goes through the HTTP routes the browser uses; nothing is imported
from the application and the database is never opened.
"""

INGREDIENTS = [
    {"name": "Rice", "amount": 200, "unit": "g"},
    {"name": "Onion", "amount": 2, "unit": "pieces"},
    {"name": "Olive oil", "amount": 1.5, "unit": "tbsp"},
    {"name": "Salt", "amount": 1, "unit": "pinch"},
    {"name": "Tomato", "amount": 3, "unit": "pieces"},
]

STEPS = ["Cook the rice", "Fry the onion", "Mix everything and season"]


def test_system_uc01_created_recipe_appears_in_list_with_its_ingredients_and_steps(api):
    """Verifies: UC-01, SC-01, REQ-001-AC1, REQ-010-AC2"""
    title = api.unique("Created recipe")

    status, body = api.post_recipe(
        title, servings=4, ingredients=INGREDIENTS, steps=STEPS
    )
    assert status in (200, 201), "creating a recipe failed: {} {}".format(status, body)

    created = api.pick_object(api.parse(body), "recipe")
    assert isinstance(created, dict), body
    assert created.get("title") == title
    assert created.get("servings") == 4

    # A second, independent visitor sees the same recipe in the recipe list.
    listed = api.recipe_by_id(created["id"])
    assert listed is not None, "the created recipe is not in GET /api/recipes"
    assert listed.get("title") == title
    assert listed.get("servings") == 4
    assert api.ingredient_triples(listed.get("ingredients")) == [
        ("Rice", 200.0, "g"),
        ("Onion", 2.0, "pieces"),
        ("Olive oil", 1.5, "tbsp"),
        ("Salt", 1.0, "pinch"),
        ("Tomato", 3.0, "pieces"),
    ], "the listed recipe does not hold exactly the 5 entered ingredients"
    assert api.step_texts(listed.get("steps")) == STEPS, (
        "the listed recipe does not hold the 3 entered steps"
    )


def test_system_uc01_detail_view_shows_every_ingredient_and_steps_in_order(api):
    """Verifies: UC-01, SC-01, REQ-001-AC2, REQ-014-AC1"""
    ingredients = list(INGREDIENTS) + [{"name": "Basil", "amount": 2, "unit": "handful"}]
    recipe = api.create_recipe(
        title=api.unique("Detail recipe"),
        servings=4,
        ingredients=ingredients,
        steps=STEPS,
    )

    status, body = api.get_recipe(recipe["id"])
    assert status == 200, "GET /api/recipes/{} -> {} {}".format(
        recipe["id"], status, body
    )

    detail = api.pick_object(api.parse(body), "recipe")
    assert detail.get("title") == recipe["title"]
    assert detail.get("servings") == 4

    # every ingredient with name, amount and unit - including the free-text unit
    assert api.ingredient_triples(detail.get("ingredients")) == [
        ("Rice", 200.0, "g"),
        ("Onion", 2.0, "pieces"),
        ("Olive oil", 1.5, "tbsp"),
        ("Salt", 1.0, "pinch"),
        ("Tomato", 3.0, "pieces"),
        ("Basil", 2.0, "handful"),
    ], "the detail view does not show every ingredient with name, amount and unit"

    # the steps keep the order they were entered in
    assert api.step_texts(detail.get("steps")) == STEPS, (
        "the steps are not shown in the order they were entered"
    )


def test_system_uc01_recipe_is_listed_for_another_visitor_without_login(api):
    """Verifies: UC-01, REQ-010-AC1, REQ-010-AC2, REQ-012-AC1"""
    recipe = api.create_recipe(title=api.unique("Shared recipe"))

    status, content_type, html = api.page("/")
    assert status == 200, "GET / -> {}".format(status)
    assert "text/html" in content_type.lower(), content_type
    assert "password" not in html.lower(), "the page asks for a password"
    for label in ("Recipes", "Week plan", "Shopping list"):
        assert label in html, "the app page has no '{}' view".format(label)

    # a different browser session (a plain GET, no shared state) sees the recipe
    assert api.recipe_by_id(recipe["id"]) is not None


def test_system_uc01_empty_title_is_rejected(api):
    """Verifies: UC-01. POST /api/recipes refuses a title that is empty with 400."""
    status, body = api.post_recipe("", servings=4)
    assert status == 400, "an empty title must be refused with 400: {} {}".format(
        status, body
    )


def test_system_uc01_blank_title_is_rejected(api):
    """Verifies: UC-01. POST /api/recipes refuses a whitespace-only title with 400."""
    status, body = api.post_recipe("   ", servings=4)
    assert status == 400, "a blank title must be refused with 400: {} {}".format(
        status, body
    )


def test_system_uc01_non_positive_servings_is_rejected(api):
    """Verifies: UC-01. POST /api/recipes refuses a servings number that is not positive with 400."""
    for servings in (0, -3):
        status, body = api.post_recipe(api.unique("Bad servings"), servings=servings)
        assert status == 400, "servings {} must be refused with 400: {} {}".format(
            servings, status, body
        )


def test_system_uc01_malformed_body_is_rejected(api):
    """Verifies: UC-01. POST /api/recipes answers 422 for a malformed JSON body."""
    status, body = api.request("POST", "/api/recipes", raw='{"title": ')
    assert status == 422, "a malformed body must be refused with 422: {} {}".format(
        status, body
    )
