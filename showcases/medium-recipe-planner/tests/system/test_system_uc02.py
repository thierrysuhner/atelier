"""System tests for UC-02 (edit a recipe) against the deployed web app.

The recipe is loaded through GET, changed through PUT and read again through the
list and the detail route, the way the browser's edit view does it.
"""

INGREDIENTS = [
    {"name": "Rice", "amount": 200, "unit": "g"},
    {"name": "Onion", "amount": 2, "unit": "pieces"},
]

STEPS = ["Cook the rice", "Fry the onion", "Mix everything"]


def test_system_uc02_changed_servings_show_in_list_and_detail(api):
    """Verifies: UC-02, SC-02, REQ-002-AC1"""
    recipe = api.create_recipe(
        title=api.unique("Editable recipe"),
        servings=4,
        ingredients=INGREDIENTS,
        steps=STEPS,
    )
    assert api.recipe(recipe["id"]).get("servings") == 4

    updated = api.update_recipe(
        recipe["id"],
        title=recipe["title"],
        servings=6,
        ingredients=INGREDIENTS,
        steps=STEPS,
    )
    assert updated.get("servings") == 6, "the PUT answer still shows the old servings"

    listed = api.recipe_by_id(recipe["id"])
    assert listed is not None, "the edited recipe vanished from the recipe list"
    assert listed.get("servings") == 6, "the recipe list still shows 4 servings"

    detail = api.recipe(recipe["id"])
    assert detail.get("servings") == 6, "the detail view still shows 4 servings"
    assert detail.get("title") == recipe["title"]


def test_system_uc02_added_ingredient_and_removed_step_are_saved(api):
    """Verifies: UC-02, SC-02, REQ-002-AC2"""
    recipe = api.create_recipe(
        title=api.unique("Changed lists"),
        servings=4,
        ingredients=INGREDIENTS,
        steps=STEPS,
    )

    new_ingredients = list(INGREDIENTS) + [{"name": "Cream", "amount": 100, "unit": "ml"}]
    new_steps = ["Cook the rice", "Fry the onion"]  # the third step was removed

    api.update_recipe(
        recipe["id"],
        title=recipe["title"],
        servings=4,
        ingredients=new_ingredients,
        steps=new_steps,
    )

    detail = api.recipe(recipe["id"])
    assert api.ingredient_triples(detail.get("ingredients")) == [
        ("Rice", 200.0, "g"),
        ("Onion", 2.0, "pieces"),
        ("Cream", 100.0, "ml"),
    ], "the added ingredient is not in the reopened ingredient list"
    assert api.step_texts(detail.get("steps")) == new_steps, (
        "the removed step is still in the reopened step list"
    )

    listed = api.recipe_by_id(recipe["id"])
    assert api.ingredient_triples(listed.get("ingredients")) == [
        ("Rice", 200.0, "g"),
        ("Onion", 2.0, "pieces"),
        ("Cream", 100.0, "ml"),
    ], "the recipe list still shows the old ingredients"
    assert api.step_texts(listed.get("steps")) == new_steps


def test_system_uc02_unit_can_be_changed_to_any_text(api):
    """Verifies: UC-02, REQ-014-AC2"""
    recipe = api.create_recipe(
        title=api.unique("Unit edit"),
        servings=2,
        ingredients=[{"name": "Flour", "amount": 100, "unit": "g"}],
        steps=["Mix"],
    )

    api.update_recipe(
        recipe["id"],
        title=recipe["title"],
        servings=2,
        ingredients=[{"name": "Flour", "amount": 100, "unit": "grams"}],
        steps=["Mix"],
    )

    detail = api.recipe(recipe["id"])
    assert api.ingredient_triples(detail.get("ingredients")) == [
        ("Flour", 100.0, "grams")
    ], "the edited unit was not stored"
    assert api.step_texts(detail.get("steps")) == ["Mix"]


def test_system_uc02_editing_an_unknown_recipe_returns_404(api):
    """Verifies: UC-02. PUT /api/recipes/{recipe_id} answers 404 for a recipe that does not exist."""
    unknown_id = 987654321
    while api.recipe_by_id(unknown_id) is not None:
        unknown_id += 1

    status, body = api.put_recipe(unknown_id, title="Nobody's recipe", servings=4)
    assert status == 404, "editing a nonexistent recipe must answer 404: {} {}".format(
        status, body
    )


def test_system_uc02_empty_title_on_edit_is_rejected(api):
    """Verifies: UC-02. PUT /api/recipes/{recipe_id} refuses an empty title with 400 and keeps the stored recipe."""
    recipe = api.create_recipe(title=api.unique("Keep the title"), servings=4)

    status, body = api.put_recipe(recipe["id"], title="", servings=4)
    assert status == 400, "an empty title must be refused with 400: {} {}".format(
        status, body
    )

    assert api.recipe(recipe["id"]).get("title") == recipe["title"], (
        "the refused edit changed the stored title anyway"
    )


def test_system_uc02_non_positive_servings_on_edit_is_rejected(api):
    """Verifies: UC-02. PUT /api/recipes/{recipe_id} refuses a servings number that is not positive with 400."""
    recipe = api.create_recipe(title=api.unique("Servings check"), servings=4)

    for servings in (0, -1):
        status, body = api.put_recipe(recipe["id"], title=recipe["title"], servings=servings)
        assert status == 400, "servings {} must be refused with 400: {} {}".format(
            servings, status, body
        )

    assert api.recipe(recipe["id"]).get("servings") == 4


def test_system_uc02_malformed_edit_body_is_rejected(api):
    """Verifies: UC-02. PUT /api/recipes/{recipe_id} answers 422 for a malformed JSON body."""
    recipe = api.create_recipe(title=api.unique("Malformed edit"), servings=4)

    status, body = api.request(
        "PUT", "/api/recipes/{}".format(recipe["id"]), raw='{"servings": '
    )
    assert status == 422, "a malformed body must be refused with 422: {} {}".format(
        status, body
    )
