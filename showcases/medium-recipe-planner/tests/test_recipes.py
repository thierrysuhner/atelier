"""Recipe create / edit / delete / free-text units (REQ-001, 002, 003, 014)."""

import pytest

from ingredient import Ingredient
from recipe_service import RecipeInUse, RecipeNotFound
from conftest import (
    MONDAY,
    PREV_MONDAY,
    ingredient_tuples,
    step_texts,
    build_services,
)


def _cake_ingredients():
    return [
        Ingredient("Flour", 200, "g"),
        Ingredient("Eggs", 2, "pcs"),
        Ingredient("Milk", 100, "ml"),
        Ingredient("Sugar", 50, "g"),
        Ingredient("Butter", 30, "g"),
    ]


CAKE_STEPS = ["Mix the batter", "Bake for 30 minutes", "Let it cool"]


# --- REQ-001 ---------------------------------------------------------------

def test_uc01_create_recipe_appears_in_list(services):
    """Verifies: REQ-001-AC1"""
    services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)

    listed = [r for r in services.recipe.list_recipes() if r.title == "Cake"]

    assert len(listed) == 1
    recipe = listed[0]
    assert recipe.servings == 4
    assert ingredient_tuples(recipe) == [
        ("Flour", 200, "g"),
        ("Eggs", 2, "pcs"),
        ("Milk", 100, "ml"),
        ("Sugar", 50, "g"),
        ("Butter", 30, "g"),
    ]
    assert step_texts(recipe) == CAKE_STEPS


def test_uc01_recipe_detail_shows_ingredients_and_ordered_steps(services):
    """Verifies: REQ-001-AC2"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)

    recipe = services.recipe.get_recipe(created.id)

    assert ingredient_tuples(recipe) == [
        ("Flour", 200, "g"),
        ("Eggs", 2, "pcs"),
        ("Milk", 100, "ml"),
        ("Sugar", 50, "g"),
        ("Butter", 30, "g"),
    ]
    assert step_texts(recipe) == CAKE_STEPS


def test_uc01_recipe_survives_restart(services, db_path):
    """Verifies: REQ-001-AC3"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)

    restarted = build_services(db_path)
    recipe = restarted.recipe.get_recipe(created.id)

    assert recipe.title == "Cake"
    assert recipe.servings == 4
    assert ingredient_tuples(recipe) == [
        ("Flour", 200, "g"),
        ("Eggs", 2, "pcs"),
        ("Milk", 100, "ml"),
        ("Sugar", 50, "g"),
        ("Butter", 30, "g"),
    ]
    assert step_texts(recipe) == CAKE_STEPS


# --- REQ-002 ---------------------------------------------------------------

def test_uc02_change_servings_shows_in_list_and_detail(services):
    """Verifies: REQ-002-AC1"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)

    services.recipe.update_recipe(
        created.id, "Cake", 6, _cake_ingredients(), CAKE_STEPS
    )

    listed = [r for r in services.recipe.list_recipes() if r.id == created.id]
    assert len(listed) == 1
    assert listed[0].servings == 6
    assert services.recipe.get_recipe(created.id).servings == 6


def test_uc02_add_ingredient_and_remove_step(services):
    """Verifies: REQ-002-AC2"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)

    new_ingredients = _cake_ingredients() + [Ingredient("Salt", 1, "pinch")]
    new_steps = ["Mix the batter", "Let it cool"]  # removed the baking step
    services.recipe.update_recipe(created.id, "Cake", 4, new_ingredients, new_steps)

    recipe = services.recipe.get_recipe(created.id)
    assert ingredient_tuples(recipe) == [
        ("Flour", 200, "g"),
        ("Eggs", 2, "pcs"),
        ("Milk", 100, "ml"),
        ("Sugar", 50, "g"),
        ("Butter", 30, "g"),
        ("Salt", 1, "pinch"),
    ]
    assert step_texts(recipe) == ["Mix the batter", "Let it cool"]


def test_uc02_edit_survives_restart(services, db_path):
    """Verifies: REQ-002-AC3"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)
    services.recipe.update_recipe(
        created.id,
        "Chocolate Cake",
        8,
        [Ingredient("Cocoa", 40, "g")],
        ["Melt", "Mix"],
    )

    restarted = build_services(db_path)
    recipe = restarted.recipe.get_recipe(created.id)

    assert recipe.title == "Chocolate Cake"
    assert recipe.servings == 8
    assert ingredient_tuples(recipe) == [("Cocoa", 40, "g")]
    assert step_texts(recipe) == ["Melt", "Mix"]


# --- REQ-003 ---------------------------------------------------------------

def test_uc03_delete_unplanned_recipe(services):
    """Verifies: REQ-003-AC1"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)

    services.recipe.delete_recipe(created.id)

    assert all(r.id != created.id for r in services.recipe.list_recipes())


def test_uc03_delete_planned_recipe_is_refused(services):
    """Verifies: REQ-003-AC2"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)
    services.plan.assign_recipe(MONDAY, "Monday", "dinner", created.id, 4)

    with pytest.raises(RecipeInUse) as excinfo:
        services.recipe.delete_recipe(created.id)

    assert "plan" in str(excinfo.value).lower()
    # still present
    assert services.recipe.get_recipe(created.id).id == created.id


def test_uc03_delete_after_plan_entries_removed(services):
    """Verifies: REQ-003-AC3"""
    created = services.recipe.create_recipe("Cake", 4, _cake_ingredients(), CAKE_STEPS)
    services.plan.assign_recipe(MONDAY, "Monday", "dinner", created.id, 4)
    services.plan.assign_recipe(PREV_MONDAY, "Tuesday", "lunch", created.id, 4)

    services.plan.clear_slot(MONDAY, "Monday", "dinner")
    services.plan.clear_slot(PREV_MONDAY, "Tuesday", "lunch")

    services.recipe.delete_recipe(created.id)
    assert all(r.id != created.id for r in services.recipe.list_recipes())


# --- REQ-014 ---------------------------------------------------------------

def test_uc01_free_text_unit_is_stored_and_displayed(services):
    """Verifies: REQ-014-AC1"""
    created = services.recipe.create_recipe(
        "Pancakes", 2, [Ingredient("Berries", 2, "handful")], ["Serve"]
    )

    recipe = services.recipe.get_recipe(created.id)
    assert ingredient_tuples(recipe) == [("Berries", 2, "handful")]


def test_uc02_free_text_unit_can_be_edited(services):
    """Verifies: REQ-014-AC2"""
    created = services.recipe.create_recipe(
        "Pancakes", 2, [Ingredient("Flour", 100, "g")], ["Mix"]
    )

    services.recipe.update_recipe(
        created.id, "Pancakes", 2, [Ingredient("Flour", 100, "grams")], ["Mix"]
    )

    recipe = services.recipe.get_recipe(created.id)
    assert ingredient_tuples(recipe) == [("Flour", 100, "grams")]
