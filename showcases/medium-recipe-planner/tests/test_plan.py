"""Weekly meal plan: slots, navigation, week boundaries, one recipe per slot
(REQ-004, 005, 013, 016)."""

import pytest

from ingredient import Ingredient
from conftest import (
    MONDAY,
    NEXT_MONDAY,
    PREV_MONDAY,
    SUNDAY,
    PREV_SUNDAY,
    WEEK_DAYS,
    SLOTS,
    build_services,
)


def _recipe(services, title, servings=4, ingredients=None):
    return services.recipe.create_recipe(
        title,
        servings,
        ingredients or [Ingredient(f"{title} stuff", 100, "g")],
        ["step one"],
    )


def _entries_for(week_plan, day, slot):
    return [
        e
        for e in (week_plan.entries or [])
        if e.day == day and e.slot == slot
    ]


# --- REQ-004 ---------------------------------------------------------------

def test_uc04_week_shows_seven_days_with_three_slots(services):
    """Verifies: REQ-004-AC1"""
    recipe = _recipe(services, "Pasta")

    week = services.plan.get_week(MONDAY)
    assert week.days == WEEK_DAYS

    # Every day accepts exactly the three slots breakfast/lunch/dinner.
    for day in WEEK_DAYS:
        for slot in SLOTS:
            services.plan.assign_recipe(MONDAY, day, slot, recipe.id, 4)

    week = services.plan.get_week(MONDAY)
    assert week.entry_count == 21
    assert len(week.entries) == 21
    assert {(e.day, e.slot) for e in week.entries} == {
        (d, s) for d in WEEK_DAYS for s in SLOTS
    }


def test_uc04_assign_recipe_to_empty_dinner_slot(services):
    """Verifies: REQ-004-AC2"""
    pasta = _recipe(services, "Pasta")

    services.plan.assign_recipe(MONDAY, "Monday", "dinner", pasta.id, 4)

    week = services.plan.get_week(MONDAY)
    entries = _entries_for(week, "Monday", "dinner")
    assert len(entries) == 1
    assert entries[0].recipe_id == pasta.id


def test_uc04_plan_entries_survive_restart(services, db_path):
    """Verifies: REQ-004-AC3"""
    pasta = _recipe(services, "Pasta")
    soup = _recipe(services, "Soup")
    services.plan.assign_recipe(MONDAY, "Monday", "breakfast", pasta.id, 4)
    services.plan.assign_recipe(MONDAY, "Wednesday", "lunch", soup.id, 2)
    services.plan.assign_recipe(MONDAY, "Sunday", "dinner", pasta.id, 6)

    restarted = build_services(db_path)
    week = restarted.plan.get_week(MONDAY)

    by_slot = {(e.day, e.slot): e for e in week.entries}
    assert by_slot[("Monday", "breakfast")].recipe_id == pasta.id
    assert by_slot[("Wednesday", "lunch")].recipe_id == soup.id
    assert by_slot[("Sunday", "dinner")].recipe_id == pasta.id
    assert by_slot[("Sunday", "dinner")].servings == 6


# --- REQ-005 ---------------------------------------------------------------

def test_uc05_navigate_forward_one_week(services):
    """Verifies: REQ-005-AC1"""
    week = services.plan.get_week(MONDAY)
    assert week.next_week_start == NEXT_MONDAY

    following = services.plan.get_week(week.next_week_start)
    assert following.week_start == NEXT_MONDAY


def test_uc05_navigate_backward_one_week(services):
    """Verifies: REQ-005-AC2"""
    week = services.plan.get_week(MONDAY)
    assert week.previous_week_start == PREV_MONDAY

    preceding = services.plan.get_week(week.previous_week_start)
    assert preceding.week_start == PREV_MONDAY


def test_uc05_far_future_empty_week_is_usable(services):
    """Verifies: REQ-005-AC3"""
    far = "2099-06-01"
    week = services.plan.get_week(far)
    assert week.entry_count == 0
    assert (week.entries or []) == []

    recipe = _recipe(services, "Pasta")
    services.plan.assign_recipe(far, "Friday", "dinner", recipe.id, 4)

    week = services.plan.get_week(far)
    assert week.entry_count == 1
    assert _entries_for(week, "Friday", "dinner")[0].recipe_id == recipe.id


# --- REQ-013 ---------------------------------------------------------------

def test_uc04_week_days_are_monday_to_sunday(services):
    """Verifies: REQ-013-AC1"""
    week = services.plan.get_week(MONDAY)
    assert week.days == [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]


def test_uc05_sunday_entry_stays_in_original_week(services):
    """Verifies: REQ-013-AC2"""
    recipe = _recipe(services, "Roast")
    services.plan.assign_recipe(MONDAY, "Sunday", "dinner", recipe.id, 4)

    week = services.plan.get_week(MONDAY)
    following = services.plan.get_week(week.next_week_start)
    back = services.plan.get_week(following.previous_week_start)

    assert back.week_start == MONDAY
    assert _entries_for(back, "Sunday", "dinner")[0].recipe_id == recipe.id
    # never appears in the Monday slot of the next week
    assert _entries_for(following, "Monday", "dinner") == []
    assert all(e.recipe_id != recipe.id for e in (following.entries or []))


def test_uc06_shopping_list_uses_only_this_weeks_days(services):
    """Verifies: REQ-013-AC3"""
    for i, day in enumerate(WEEK_DAYS):
        r = _recipe(services, f"Meal{i}", ingredients=[Ingredient(f"ing-{i}", 10, "g")])
        services.plan.assign_recipe(MONDAY, day, "dinner", r.id, 4)

    prev = _recipe(services, "PrevSunday", ingredients=[Ingredient("prev-ing", 10, "g")])
    services.plan.assign_recipe(PREV_SUNDAY, "Sunday", "dinner", prev.id, 4)
    nxt = _recipe(services, "NextMonday", ingredients=[Ingredient("next-ing", 10, "g")])
    services.plan.assign_recipe(NEXT_MONDAY, "Monday", "dinner", nxt.id, 4)

    shopping = services.shopping.get_shopping_list(MONDAY)
    names = {line.name.strip().lower() for line in (shopping.lines or [])}

    assert names == {f"ing-{i}" for i in range(7)}
    assert "prev-ing" not in names
    assert "next-ing" not in names


# --- REQ-016 ---------------------------------------------------------------

def test_uc04_all_slots_hold_exactly_one_recipe(services):
    """Verifies: REQ-016-AC1"""
    recipe = _recipe(services, "Pasta")
    for day in WEEK_DAYS:
        for slot in SLOTS:
            services.plan.assign_recipe(MONDAY, day, slot, recipe.id, 4)

    week = services.plan.get_week(MONDAY)
    assert week.entry_count == 21
    for day in WEEK_DAYS:
        for slot in SLOTS:
            entries = _entries_for(week, day, slot)
            assert len(entries) == 1
            assert entries[0].recipe_id == recipe.id


def test_uc04_dinner_slot_keeps_only_pasta_after_reopen(services):
    """Verifies: REQ-016-AC2"""
    pasta = _recipe(services, "Pasta")
    services.plan.assign_recipe(MONDAY, "Monday", "dinner", pasta.id, 4)

    week = services.plan.get_week(MONDAY)
    entries = _entries_for(week, "Monday", "dinner")
    assert len(entries) == 1
    assert entries[0].recipe_id == pasta.id


def test_uc06_shopping_list_has_at_most_one_entry_per_slot(services):
    """Verifies: REQ-016-AC3"""
    recipe = _recipe(services, "Pasta")
    for day in WEEK_DAYS:
        for slot in SLOTS:
            services.plan.assign_recipe(MONDAY, day, slot, recipe.id, 4)

    week = services.plan.get_week(MONDAY)
    assert len(week.entries) <= 21
    assert week.entry_count == 21

    # Shopping list is built from those 21 entries: one recipe x 21 entries.
    shopping = services.shopping.get_shopping_list(MONDAY)
    assert len(shopping.lines or []) == 1
    assert shopping.lines[0].amount == pytest.approx(100 * 21)


def test_uc04_assigning_another_recipe_replaces_the_slot(services):
    """Verifies: REQ-016-AC4"""
    pasta = _recipe(services, "Pasta")
    soup = _recipe(services, "Soup")
    services.plan.assign_recipe(MONDAY, "Monday", "dinner", pasta.id, 4)

    services.plan.assign_recipe(MONDAY, "Monday", "dinner", soup.id, 4)

    week = services.plan.get_week(MONDAY)
    entries = _entries_for(week, "Monday", "dinner")
    assert len(entries) == 1
    assert entries[0].recipe_id == soup.id


def test_uc06_replaced_recipe_leaves_shopping_list(services):
    """Verifies: REQ-016-AC5"""
    pasta = _recipe(services, "Pasta", ingredients=[Ingredient("Pasta noodles", 200, "g")])
    soup = _recipe(services, "Soup", ingredients=[Ingredient("Soup stock", 500, "ml")])
    services.plan.assign_recipe(MONDAY, "Monday", "dinner", pasta.id, 4)
    services.plan.assign_recipe(MONDAY, "Monday", "dinner", soup.id, 4)

    shopping = services.shopping.get_shopping_list(MONDAY)
    names = {line.name.strip().lower() for line in (shopping.lines or [])}

    assert "soup stock" in names
    assert "pasta noodles" not in names
