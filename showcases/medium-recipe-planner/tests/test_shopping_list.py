"""Shopping list: scaling, aggregation, manual items, rounding, no tick-off
(REQ-006, 007, 008, 015, 017).

The aggregation-rule tests (REQ-006-AC1/AC2, REQ-007-AC1/AC2/AC3/AC5/AC6,
REQ-015-AC1/AC2/AC3) exercise ``IngredientAggregator.aggregate`` directly with
prepared plan entries, recipes and manual items. The remaining tests go through
the service stack.
"""

import pytest

from ingredient import Ingredient
from ingredient_aggregator import IngredientAggregator
from plan_entry import PlanEntry
from recipe import Recipe
from conftest import (
    MONDAY,
    NEXT_MONDAY,
    build_services,
    line_amount,
    line_keys,
    manual_texts,
)


def _recipe(services, title, servings, ingredients):
    return services.recipe.create_recipe(title, servings, ingredients, ["step"])


def _plan(services, recipe, servings, day="Monday", slot="dinner", week=MONDAY):
    services.plan.assign_recipe(week, day, slot, recipe.id, servings)


# --- helpers for the aggregator-level tests --------------------------------

def _stored_recipe(recipe_id, title, servings, ingredients):
    """A recipe value object as the aggregator receives it from the repository."""
    return Recipe(recipe_id, title, servings, ingredients, ["step"])


def _entry(recipe, servings, day="Monday", slot="dinner"):
    """A plan entry pointing at ``recipe`` with the given servings number."""
    return PlanEntry(None, MONDAY, day, slot, servings, recipe.id)


def _aggregate(entries, recipes, manual_items=None):
    by_id = {recipe.id: recipe for recipe in recipes}
    return IngredientAggregator().aggregate(entries, by_id, manual_items or [])


# --- REQ-006 ---------------------------------------------------------------

def test_uc06_plan_entry_scales_ingredient_amounts():
    """Verifies: REQ-006-AC1"""
    rice = _stored_recipe(1, "Rice dish", 4, [Ingredient("Rice", 200, "g")])
    entry = _entry(rice, 6)

    shopping = _aggregate([entry], [rice])
    assert line_amount(shopping, "Rice", "g") == pytest.approx(300)


def test_uc06_changing_servings_changes_shopping_amounts():
    """Verifies: REQ-006-AC2"""
    rice = _stored_recipe(1, "Rice dish", 4, [Ingredient("Rice", 200, "g")])

    before = _aggregate([_entry(rice, 6)], [rice])
    assert line_amount(before, "Rice", "g") == pytest.approx(300)

    after = _aggregate([_entry(rice, 2)], [rice])
    assert line_amount(after, "Rice", "g") == pytest.approx(100)


def test_uc06_same_servings_keeps_recipe_amounts(services):
    """Verifies: REQ-006-AC3"""
    rice = _recipe(services, "Rice dish", 4, [Ingredient("Rice", 200, "g")])
    _plan(services, rice, 4)

    shopping = services.shopping.get_shopping_list(MONDAY)
    assert line_amount(shopping, "Rice", "g") == pytest.approx(200)


def test_uc06_scaling_does_not_change_stored_recipe(services):
    """Verifies: REQ-006-AC4"""
    rice = _recipe(services, "Rice dish", 4, [Ingredient("Rice", 200, "g")])
    _plan(services, rice, 6)

    services.shopping.get_shopping_list(MONDAY)

    recipe = services.recipe.get_recipe(rice.id)
    assert [(i.name, i.amount, i.unit) for i in recipe.ingredients] == [
        ("Rice", 200, "g")
    ]


# --- REQ-007 ---------------------------------------------------------------

def test_uc06_aggregates_same_ingredient_and_unit():
    """Verifies: REQ-007-AC1"""
    a = _stored_recipe(1, "A", 4, [Ingredient("  Flour ", 200, "g")])
    b = _stored_recipe(2, "B", 4, [Ingredient("Flour", 300, "g")])
    entries = [_entry(a, 4, day="Monday"), _entry(b, 4, day="Tuesday")]

    shopping = _aggregate(entries, [a, b])
    assert len(shopping.lines) == 1
    assert line_amount(shopping, "Flour", "g") == pytest.approx(500)


def test_uc06_same_ingredient_different_units_stay_separate():
    """Verifies: REQ-007-AC2"""
    a = _stored_recipe(1, "A", 4, [Ingredient("Flour", 200, "g")])
    b = _stored_recipe(2, "B", 4, [Ingredient("Flour", 2, "cups")])
    entries = [_entry(a, 4, day="Monday"), _entry(b, 4, day="Tuesday")]

    shopping = _aggregate(entries, [a, b])
    assert len(shopping.lines) == 2
    assert line_amount(shopping, "Flour", "g") == pytest.approx(200)
    assert line_amount(shopping, "Flour", "cups") == pytest.approx(2)


def test_uc06_shopping_list_contains_exactly_three_recipes():
    """Verifies: REQ-007-AC3"""
    a = _stored_recipe(1, "A", 4, [Ingredient("Rice", 100, "g"), Ingredient("Salt", 1, "tsp")])
    b = _stored_recipe(2, "B", 4, [Ingredient("Salt", 2, "tsp"), Ingredient("Milk", 1, "cup")])
    c = _stored_recipe(3, "C", 4, [Ingredient("Rice", 50, "g")])
    entries = [
        _entry(a, 4, day="Monday"),
        _entry(b, 4, day="Tuesday"),
        _entry(c, 4, day="Wednesday"),
    ]

    shopping = _aggregate(entries, [a, b, c])

    assert line_keys(shopping) == {("rice", "g"), ("salt", "tsp"), ("milk", "cup")}
    assert line_amount(shopping, "Rice", "g") == pytest.approx(150)
    assert line_amount(shopping, "Salt", "tsp") == pytest.approx(3)
    assert line_amount(shopping, "Milk", "cup") == pytest.approx(1)


def test_uc06_empty_week_has_no_ingredient_lines(services):
    """Verifies: REQ-007-AC4"""
    shopping = services.shopping.get_shopping_list(MONDAY)
    assert (shopping.lines or []) == []


def test_uc06_unit_matching_is_case_insensitive():
    """Verifies: REQ-007-AC5"""
    a = _stored_recipe(1, "A", 4, [Ingredient("Flour", 200, "g")])
    b = _stored_recipe(2, "B", 4, [Ingredient("Flour", 300, " G ")])
    entries = [_entry(a, 4, day="Monday"), _entry(b, 4, day="Tuesday")]

    shopping = _aggregate(entries, [a, b])
    assert len(shopping.lines) == 1
    assert shopping.lines[0].amount == pytest.approx(500)


def test_uc06_g_and_grams_are_different_units():
    """Verifies: REQ-007-AC6"""
    a = _stored_recipe(1, "A", 4, [Ingredient("Flour", 200, "g")])
    b = _stored_recipe(2, "B", 4, [Ingredient("Flour", 300, "grams")])
    entries = [_entry(a, 4, day="Monday"), _entry(b, 4, day="Tuesday")]

    shopping = _aggregate(entries, [a, b])
    assert len(shopping.lines) == 2
    assert line_amount(shopping, "Flour", "g") == pytest.approx(200)
    assert line_amount(shopping, "Flour", "grams") == pytest.approx(300)


# --- REQ-015 ---------------------------------------------------------------

def test_uc06_scaled_amount_rounded_to_two_decimals():
    """Verifies: REQ-015-AC1"""
    rice = _stored_recipe(1, "Rice dish", 3, [Ingredient("Rice", 200, "g")])
    entry = _entry(rice, 2)

    shopping = _aggregate([entry], [rice])
    assert line_amount(shopping, "Rice", "g") == pytest.approx(133.33)


def test_uc06_whole_amount_has_no_decimals():
    """Verifies: REQ-015-AC2"""
    rice = _stored_recipe(1, "Rice dish", 4, [Ingredient("Rice", 200, "g")])
    entry = _entry(rice, 6)

    shopping = _aggregate([entry], [rice])
    amount = line_amount(shopping, "Rice", "g")
    assert amount == pytest.approx(300)
    assert amount == round(amount)


def test_uc06_no_amount_has_more_than_two_decimals():
    """Verifies: REQ-015-AC3"""
    a = _stored_recipe(1, "A", 3, [Ingredient("Rice", 200, "g")])
    b = _stored_recipe(2, "B", 7, [Ingredient("Sugar", 100, "g")])
    entries = [_entry(a, 2, day="Monday"), _entry(b, 3, day="Tuesday")]

    shopping = _aggregate(entries, [a, b])
    for line in shopping.lines:
        assert abs(line.amount * 100 - round(line.amount * 100)) < 1e-9, (
            f"{line.name} amount {line.amount} has more than 2 decimals"
        )


# --- REQ-008 ---------------------------------------------------------------

def test_uc07_manual_item_only_on_its_own_week(services):
    """Verifies: REQ-008-AC1"""
    services.shopping.add_manual_item(MONDAY, "Paper towels")

    this_week = services.shopping.get_shopping_list(MONDAY)
    other_week = services.shopping.get_shopping_list(NEXT_MONDAY)

    assert "Paper towels" in manual_texts(this_week)
    assert "Paper towels" not in manual_texts(other_week)


def test_uc07_manual_item_survives_plan_changes(services):
    """Verifies: REQ-008-AC2"""
    services.shopping.add_manual_item(MONDAY, "Paper towels")
    recipe = _recipe(services, "Pasta", 4, [Ingredient("Noodles", 200, "g")])

    _plan(services, recipe, 4)
    services.plan.set_servings(MONDAY, "Monday", "dinner", 2)
    services.plan.clear_slot(MONDAY, "Monday", "dinner")

    shopping = services.shopping.get_shopping_list(MONDAY)
    assert "Paper towels" in manual_texts(shopping)


def test_uc07_deleted_manual_item_stays_deleted_after_restart(services, db_path):
    """Verifies: REQ-008-AC3"""
    item = services.shopping.add_manual_item(MONDAY, "Paper towels")
    services.shopping.delete_manual_item(MONDAY, item.id)

    restarted = build_services(db_path)
    shopping = restarted.shopping.get_shopping_list(MONDAY)
    assert "Paper towels" not in manual_texts(shopping)


# --- REQ-017 ---------------------------------------------------------------

def test_uc06_shopping_list_items_have_no_tick_state(services):
    """Verifies: REQ-017-AC1"""
    recipe = _recipe(services, "Pasta", 4, [Ingredient("Noodles", 200, "g")])
    _plan(services, recipe, 4)
    services.shopping.add_manual_item(MONDAY, "Paper towels")

    shopping = services.shopping.get_shopping_list(MONDAY)

    for line in shopping.lines:
        for attr in ("bought", "checked", "done", "ticked", "completed"):
            assert not hasattr(line, attr)
    for item in shopping.manual_items:
        for attr in ("bought", "checked", "done", "ticked", "completed"):
            assert not hasattr(item, attr)
