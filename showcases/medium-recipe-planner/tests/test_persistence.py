"""Persistence and shared household (REQ-009, REQ-010)."""

from ingredient import Ingredient
from conftest import MONDAY, NEXT_MONDAY, PREV_MONDAY, build_services, manual_texts


def test_uc01_full_dataset_survives_restart(services, db_path):
    """Verifies: REQ-009-AC1"""
    recipes = []
    for i in range(100):
        recipes.append(
            services.recipe.create_recipe(
                f"Recipe {i}",
                (i % 8) + 1,
                [Ingredient(f"Ing {i}", i + 1, "g")],
                [f"Step {i}"],
            )
        )

    weeks = [PREV_MONDAY, MONDAY, NEXT_MONDAY]
    expected_entries = []
    for w_index, week in enumerate(weeks):
        for d_index, day in enumerate(["Monday", "Tuesday", "Wednesday"]):
            recipe = recipes[w_index * 3 + d_index]
            services.plan.assign_recipe(week, day, "dinner", recipe.id, 4)
            expected_entries.append((week, day, "dinner", recipe.id))

    for i in range(10):
        services.shopping.add_manual_item(MONDAY, f"Manual {i}")

    restarted = build_services(db_path)

    assert len(restarted.recipe.list_recipes()) == 100
    for recipe in recipes:
        loaded = restarted.recipe.get_recipe(recipe.id)
        assert loaded.title == recipe.title
        assert loaded.servings == recipe.servings

    for week, day, slot, recipe_id in expected_entries:
        plan = restarted.plan.get_week(week)
        matches = [
            e for e in plan.entries if e.day == day and e.slot == slot
        ]
        assert len(matches) == 1
        assert matches[0].recipe_id == recipe_id

    shopping = restarted.shopping.get_shopping_list(MONDAY)
    assert sorted(manual_texts(shopping)) == sorted(f"Manual {i}" for i in range(10))


def test_uc01_data_survives_unexpected_restart(services, db_path):
    """Verifies: REQ-009-AC2"""
    recipe = services.recipe.create_recipe(
        "Pasta", 4, [Ingredient("Noodles", 200, "g")], ["Boil"]
    )
    services.plan.assign_recipe(MONDAY, "Friday", "dinner", recipe.id, 6)

    # A brand new process/stack over the same storage file.
    restarted = build_services(db_path)

    loaded = restarted.recipe.get_recipe(recipe.id)
    assert loaded.title == "Pasta"
    plan = restarted.plan.get_week(MONDAY)
    matches = [e for e in plan.entries if e.day == "Friday" and e.slot == "dinner"]
    assert len(matches) == 1
    assert matches[0].recipe_id == recipe.id
    assert matches[0].servings == 6


def test_uc01_recipe_shared_between_sessions(client, db_path):
    """Verifies: REQ-010-AC2"""
    from fastapi.testclient import TestClient
    from main import create_app

    payload = {
        "title": "Shared Pasta",
        "servings": 4,
        "ingredients": [{"name": "Noodles", "amount": 200, "unit": "g"}],
        "steps": ["Boil"],
    }
    created = client.post("/api/recipes", json=payload)
    assert created.status_code in (200, 201)

    second_session = TestClient(create_app(db_path))
    with second_session:
        listed = second_session.get("/api/recipes")
    assert listed.status_code == 200
    assert "Shared Pasta" in listed.text
