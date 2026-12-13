"""Property-based tests for rules that must hold for *every* input.

Each test builds its own database file inside the test body, because pytest
fixtures are not reset between Hypothesis examples.
"""

import datetime
import os
import sqlite3
import tempfile

import pytest
from hypothesis import given, settings, strategies as st

from database import Database
from ingredient import Ingredient
from plan_entry import PlanEntry
from plan_repository import PlanRepository
from week_calendar import WeekCalendar
from conftest import WEEK_DAYS, SLOTS, build_services, manual_texts

BASE_MONDAY = datetime.date(2024, 1, 1)  # a Monday


def _fresh():
    """A brand-new service stack on its own database file."""
    path = os.path.join(tempfile.mkdtemp(), "household.db")
    return build_services(path), path


def _day(days):
    return (BASE_MONDAY + datetime.timedelta(days=days)).isoformat()


def _slot_keys(entries):
    return [(e.day, e.slot) for e in (entries or [])]


def _ingredient_tuples(recipe):
    return [(i.name, i.amount, i.unit) for i in (recipe.ingredients or [])]


def _line(shopping_list, name, unit):
    matches = [
        line
        for line in (shopping_list.lines or [])
        if line.name.strip().lower() == name.strip().lower()
        and line.unit.strip().lower() == unit.strip().lower()
    ]
    assert len(matches) == 1, (
        f"expected exactly one line for {name!r}/{unit!r}, got {matches}"
    )
    return matches[0]


# ---------------------------------------------------------------------------
# WeekCalendar.week_start_of
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc04_week_start_of_always_returns_the_monday_of_that_week(days):
    """Verifies: REQ-013-AC2, REQ-013-AC3"""
    calendar = WeekCalendar()
    day = BASE_MONDAY + datetime.timedelta(days=days)

    week_start = calendar.week_start_of(day.isoformat())
    start = datetime.date.fromisoformat(week_start)

    # The week always starts on a Monday ...
    assert start.weekday() == 0, f"{day} mapped to {week_start}, which is not a Monday"
    # ... and the day belongs to that Monday-to-Sunday week.
    assert start <= day <= start + datetime.timedelta(days=6), (
        f"{day} mapped to {week_start}, outside its own week"
    )

    # A Sunday maps to the Monday six days before it, never to the following
    # Monday (which would move a Sunday meal into the next week).
    if day.weekday() == 6:
        assert start == day - datetime.timedelta(days=6)
        assert start != day + datetime.timedelta(days=1)

    # The neighbouring weeks are exactly seven days away and also Mondays.
    previous = datetime.date.fromisoformat(calendar.previous_week(week_start))
    following = datetime.date.fromisoformat(calendar.next_week(week_start))
    assert previous == start - datetime.timedelta(days=7)
    assert following == start + datetime.timedelta(days=7)
    assert previous.weekday() == 0 and following.weekday() == 0


# ---------------------------------------------------------------------------
# PlanService.get_week
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc04_get_week_never_reports_two_entries_in_one_slot(days):
    """Verifies: REQ-004-AC1, REQ-004-AC3, REQ-005-AC1, REQ-005-AC2,
    REQ-005-AC3, REQ-013-AC1, REQ-016-AC1"""
    services, path = _fresh()
    calendar = WeekCalendar()
    week_start = calendar.week_start_of(_day(days))

    pasta = services.recipe.create_recipe(
        "Pasta", 4, [Ingredient("Noodles", 200, "g")], ["Boil"]
    )
    soup = services.recipe.create_recipe(
        "Soup", 4, [Ingredient("Stock", 500, "ml")], ["Simmer"]
    )

    # Fill a varying set of slots; some slots are assigned twice on purpose.
    all_slots = [(d, s) for d in WEEK_DAYS for s in SLOTS]
    for index, (day, slot) in enumerate(all_slots):
        if (index + days) % 3 == 0:
            services.plan.assign_recipe(week_start, day, slot, pasta.id, 4)
            services.plan.assign_recipe(week_start, day, slot, soup.id, 2)

    week = services.plan.get_week(week_start)

    # Seven days, Monday to Sunday, each with breakfast/lunch/dinner.
    assert week.week_start == week_start
    assert week.days == WEEK_DAYS

    keys = _slot_keys(week.entries)
    assert len(keys) == len(set(keys)), (
        f"a slot holds more than one plan entry: {sorted(keys)}"
    )
    assert set(keys) <= set(all_slots)
    assert week.entry_count == len(keys)
    assert week.entry_count <= 21

    # Navigation forward and backward is symmetric and lands on the
    # neighbouring Mondays.
    following = services.plan.get_week(week.next_week_start)
    assert following.week_start == week.next_week_start
    assert following.previous_week_start == week_start

    preceding = services.plan.get_week(week.previous_week_start)
    assert preceding.week_start == week.previous_week_start
    assert preceding.next_week_start == week_start

    # A week that was never written to is empty but still navigable.
    empty_week = services.plan.get_week(following.next_week_start)
    assert empty_week.entry_count == 0
    assert (empty_week.entries or []) == []
    assert empty_week.days == WEEK_DAYS

    # Restarting keeps every entry in its original day and slot.
    restarted = build_services(path)
    again = restarted.plan.get_week(week_start)
    assert sorted(
        (e.day, e.slot, e.recipe_id, e.servings) for e in (again.entries or [])
    ) == sorted(
        (e.day, e.slot, e.recipe_id, e.servings) for e in (week.entries or [])
    )


# ---------------------------------------------------------------------------
# PlanService.assign_recipe
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc04_assign_recipe_replaces_the_entry_of_a_filled_slot(days):
    """Verifies: REQ-004-AC2, REQ-006-AC4, REQ-016-AC2, REQ-016-AC4,
    REQ-016-AC5"""
    services, path = _fresh()
    week_start = WeekCalendar().week_start_of(_day(days))
    day = WEEK_DAYS[days % 7]
    slot = SLOTS[days % 3]

    pasta = services.recipe.create_recipe(
        "Pasta", 4, [Ingredient("Pasta noodles", 200, "g")], ["Boil"]
    )
    soup = services.recipe.create_recipe(
        "Soup", 4, [Ingredient("Soup stock", 500, "ml")], ["Simmer"]
    )

    # Assigning to an empty slot fills it.
    first = services.plan.assign_recipe(week_start, day, slot, pasta.id, 6)
    assert first.recipe_id == pasta.id
    assert first.day == day and first.slot == slot

    # Assigning a different recipe to the same slot replaces it.
    services.plan.assign_recipe(week_start, day, slot, soup.id, 2)

    week = services.plan.get_week(week_start)
    entries = [e for e in (week.entries or []) if e.day == day and e.slot == slot]
    assert len(entries) == 1, f"slot {day}/{slot} holds {len(entries)} entries"
    assert entries[0].recipe_id == soup.id
    assert entries[0].servings == 2

    # Reopening after a restart still shows only the replacement.
    restarted = build_services(path)
    again = restarted.plan.get_week(week_start)
    entries = [e for e in (again.entries or []) if e.day == day and e.slot == slot]
    assert len(entries) == 1
    assert entries[0].recipe_id == soup.id

    # Planning with another servings number never changes the recipe itself.
    stored = services.recipe.get_recipe(pasta.id)
    assert _ingredient_tuples(stored) == [("Pasta noodles", 200, "g")]

    # The shopping list follows the replacement: soup in, pasta out.
    shopping = services.shopping.get_shopping_list(week_start)
    names = {line.name.strip().lower() for line in (shopping.lines or [])}
    assert "soup stock" in names
    assert "pasta noodles" not in names


# ---------------------------------------------------------------------------
# ShoppingListService.get_shopping_list
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc06_shopping_list_scales_and_aggregates_every_entry(days):
    """Verifies: REQ-006-AC1, REQ-007-AC1, REQ-007-AC2, REQ-007-AC3,
    REQ-007-AC4, REQ-007-AC5, REQ-007-AC6, REQ-013-AC3, REQ-015-AC1,
    REQ-015-AC2, REQ-015-AC3, REQ-016-AC3, REQ-017-AC1"""
    services, _path = _fresh()
    calendar = WeekCalendar()
    week_start = calendar.week_start_of(_day(days))

    servings_a = (days % 7) + 1
    servings_b = (days % 5) + 1
    entry_a = (days % 11) + 1
    entry_b = (days % 13) + 1
    amount_a = (days % 400) + 1
    amount_b = (days % 250) + 1

    recipe_a = services.recipe.create_recipe(
        "A",
        servings_a,
        [Ingredient("  Flour ", amount_a, "g"), Ingredient("Salt", 1, "tsp")],
        ["step"],
    )
    recipe_b = services.recipe.create_recipe(
        "B",
        servings_b,
        [Ingredient("Flour", amount_b, " G "), Ingredient("Milk", 2, "cups")],
        ["step"],
    )
    services.plan.assign_recipe(week_start, "Monday", "dinner", recipe_a.id, entry_a)
    services.plan.assign_recipe(week_start, "Tuesday", "lunch", recipe_b.id, entry_b)

    # Recipes of the neighbouring weeks must never leak into this week.
    before = services.recipe.create_recipe(
        "Before", 1, [Ingredient("prev-only", 1, "g")], ["step"]
    )
    after = services.recipe.create_recipe(
        "After", 1, [Ingredient("next-only", 1, "g")], ["step"]
    )
    services.plan.assign_recipe(
        calendar.previous_week(week_start), "Sunday", "dinner", before.id, 1
    )
    services.plan.assign_recipe(
        calendar.next_week(week_start), "Monday", "breakfast", after.id, 1
    )

    shopping = services.shopping.get_shopping_list(week_start)
    lines = shopping.lines or []

    # Flour is aggregated across both recipes (name and unit matched trimmed
    # and case-insensitively), salt and milk keep their own unit lines.
    keys = {(line.name.strip().lower(), line.unit.strip().lower()) for line in lines}
    assert keys == {("flour", "g"), ("salt", "tsp"), ("milk", "cups")}, keys

    expected_flour = round(amount_a * entry_a / servings_a + amount_b * entry_b / servings_b, 2)
    expected_salt = round(1 * entry_a / servings_a, 2)
    expected_milk = round(2 * entry_b / servings_b, 2)

    assert _line(shopping, "Flour", "g").amount == pytest.approx(expected_flour)
    assert _line(shopping, "Salt", "tsp").amount == pytest.approx(expected_salt)
    assert _line(shopping, "Milk", "cups").amount == pytest.approx(expected_milk)

    # Every amount is rounded once, to at most two decimals.
    for line in lines:
        assert abs(line.amount - round(line.amount, 2)) < 1e-9, (
            f"{line.name} amount {line.amount} has more than 2 decimals"
        )

    # No tick-off state on any line.
    for line in lines:
        for attr in ("bought", "checked", "done", "ticked", "completed"):
            assert not hasattr(line, attr)

    # A week with no planned recipes has no aggregated ingredient lines.
    empty = services.shopping.get_shopping_list(
        calendar.next_week(calendar.next_week(week_start))
    )
    assert (empty.lines or []) == []


# ---------------------------------------------------------------------------
# ShoppingListService.delete_manual_item
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc07_delete_manual_item_never_touches_another_week(days):
    """Verifies: REQ-008-AC1, REQ-008-AC3"""
    services, path = _fresh()
    calendar = WeekCalendar()
    week = calendar.week_start_of(_day(days))
    other_week = calendar.next_week(week)

    mine_text = f"Item {days}"
    theirs_text = f"Other {days}"

    mine = services.shopping.add_manual_item(week, mine_text)
    theirs = services.shopping.add_manual_item(other_week, theirs_text)

    # The item shows up on its own week only.
    assert mine_text in manual_texts(services.shopping.get_shopping_list(week))
    assert mine_text not in manual_texts(services.shopping.get_shopping_list(other_week))

    services.shopping.delete_manual_item(week, mine.id)

    assert mine_text not in manual_texts(services.shopping.get_shopping_list(week))
    assert theirs_text in manual_texts(services.shopping.get_shopping_list(other_week))

    # Deleting through the wrong week must never remove the other week's item.
    try:
        services.shopping.delete_manual_item(week, theirs.id)
    except Exception:  # refusing is fine, deleting the other week's item is not
        pass
    assert theirs_text in manual_texts(services.shopping.get_shopping_list(other_week))

    # The deletion is permanent across a restart.
    restarted = build_services(path)
    assert mine_text not in manual_texts(restarted.shopping.get_shopping_list(week))
    assert theirs_text in manual_texts(
        restarted.shopping.get_shopping_list(other_week)
    )


# ---------------------------------------------------------------------------
# PlanRepository.upsert_entry
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc04_upsert_entry_uses_the_slot_as_unique_key(days):
    """Verifies: REQ-004-AC3, REQ-009-AC1, REQ-016-AC2"""
    services, path = _fresh()
    week = WeekCalendar().week_start_of(_day(days))
    day = WEEK_DAYS[days % 7]
    slot = SLOTS[days % 3]

    pasta = services.recipe.create_recipe(
        "Pasta", 4, [Ingredient("Noodles", 200, "g")], ["Boil"]
    )
    soup = services.recipe.create_recipe(
        "Soup", 4, [Ingredient("Stock", 500, "ml")], ["Simmer"]
    )

    services.plans.upsert_entry(PlanEntry(None, week, day, slot, 4, pasta.id))
    services.plans.upsert_entry(PlanEntry(None, week, day, slot, 2, soup.id))

    entries = [e for e in services.plans.find_by_week(week) if e.day == day and e.slot == slot]
    assert len(entries) == 1, f"slot {day}/{slot} holds {len(entries)} entries"
    assert entries[0].recipe_id == soup.id
    assert entries[0].servings == 2

    # The write is committed: a brand-new repository over the same file sees it.
    fresh_repo = PlanRepository(Database(path))
    entries = [e for e in fresh_repo.find_by_week(week) if e.day == day and e.slot == slot]
    assert len(entries) == 1
    assert entries[0].recipe_id == soup.id


# ---------------------------------------------------------------------------
# PlanRepository.find_by_week
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc04_find_by_week_returns_at_most_21_entries(days):
    """Verifies: REQ-011-AC2, REQ-013-AC3, REQ-016-AC3"""
    services, _path = _fresh()
    calendar = WeekCalendar()
    week = calendar.week_start_of(_day(days))
    other_week = calendar.next_week(week)

    recipe = services.recipe.create_recipe(
        "Pasta", 4, [Ingredient("Noodles", 200, "g")], ["Boil"]
    )

    # Write far more than 21 rows, repeating every slot twice.
    for _repeat in range(2):
        for day in WEEK_DAYS:
            for slot in SLOTS:
                services.plans.upsert_entry(PlanEntry(None, week, day, slot, 4, recipe.id))
    services.plans.upsert_entry(PlanEntry(None, other_week, "Monday", "dinner", 4, recipe.id))

    entries = services.plans.find_by_week(week)
    assert len(entries) <= 21, f"find_by_week returned {len(entries)} entries"
    assert len(entries) == 21
    assert all(e.week_start == week for e in entries)

    keys = _slot_keys(entries)
    assert len(keys) == len(set(keys)), f"duplicate slots: {sorted(keys)}"
    assert set(keys) == {(d, s) for d in WEEK_DAYS for s in SLOTS}

    # Entries of the neighbouring week are not returned.
    other_entries = services.plans.find_by_week(other_week)
    assert _slot_keys(other_entries) == [("Monday", "dinner")]


# ---------------------------------------------------------------------------
# PlanRepository.is_recipe_planned
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc03_is_recipe_planned_follows_the_entries_of_any_week(days):
    """Verifies: REQ-003-AC2, REQ-003-AC3"""
    services, _path = _fresh()
    week = WeekCalendar().week_start_of(_day(days))
    day = WEEK_DAYS[days % 7]
    slot = SLOTS[days % 3]

    recipe = services.recipe.create_recipe(
        "Pasta", 4, [Ingredient("Noodles", 200, "g")], ["Boil"]
    )
    other = services.recipe.create_recipe(
        "Soup", 4, [Ingredient("Stock", 500, "ml")], ["Simmer"]
    )

    assert not services.plans.is_recipe_planned(recipe.id)

    services.plans.upsert_entry(PlanEntry(None, week, day, slot, 4, recipe.id))
    assert services.plans.is_recipe_planned(recipe.id)
    assert not services.plans.is_recipe_planned(other.id)

    services.plans.delete_entry(week, day, slot)
    assert not services.plans.is_recipe_planned(recipe.id)


# ---------------------------------------------------------------------------
# Database.initialize
# ---------------------------------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
@settings(deadline=None)
def test_uc04_database_enforces_one_entry_per_slot(days):
    """Verifies: REQ-009-AC1, REQ-009-AC2"""
    db = Database(os.path.join(tempfile.mkdtemp(), f"household-{days}.db"))
    db.initialize()

    conn = db.connection()
    try:
        unique_keys = []
        for index in conn.execute("PRAGMA index_list(plan_entry)"):
            name, is_unique = index[1], index[2]
            if is_unique:
                unique_keys.append(
                    [row[2] for row in conn.execute(f"PRAGMA index_info({name})")]
                )

        columns = [row[1] for row in conn.execute("PRAGMA table_info(plan_entry)")]
        row = {
            "week_start": "2024-01-01",
            "day": "Monday",
            "slot": "dinner",
            "servings": 4,
            "recipe_id": None,
        }
        insert_columns = [c for c in columns if c in row]
        enforced = None
        if {"week_start", "day", "slot"} <= set(insert_columns):
            sql = "INSERT INTO plan_entry ({}) VALUES ({})".format(
                ", ".join(insert_columns),
                ", ".join("?" for _ in insert_columns),
            )
            try:
                conn.execute(sql, [row[c] for c in insert_columns])
                conn.execute(sql, [row[c] for c in insert_columns])
                conn.commit()
                enforced = False
            except sqlite3.IntegrityError:
                enforced = True
            except sqlite3.OperationalError:
                enforced = None  # schema needs columns we cannot fill in
    finally:
        conn.close()

    assert any(
        set(cols) == {"week_start", "day", "slot"} for cols in unique_keys
    ), f"plan_entry has no unique constraint on (week_start, day, slot): {unique_keys}"
    assert enforced is not False, (
        "plan_entry accepted two rows for the same (week_start, day, slot)"
    )
