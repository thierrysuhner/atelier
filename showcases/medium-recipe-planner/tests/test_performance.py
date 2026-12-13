"""Page load performance (REQ-011)."""

import threading
import time

from ingredient import Ingredient
from conftest import MONDAY, WEEK_DAYS, SLOTS


def _seed_recipes(services, count=100):
    for i in range(count):
        services.recipe.create_recipe(
            f"Recipe {i}",
            (i % 8) + 1,
            [Ingredient(f"Ing {i}", i + 1, "g"), Ingredient("Salt", 1, "tsp")],
            ["Step one", "Step two"],
        )


def test_uc01_recipe_list_renders_under_one_second(services, client):
    """Verifies: REQ-011-AC1"""
    _seed_recipes(services, 100)

    start = time.perf_counter()
    response = client.get("/api/recipes")
    elapsed = time.perf_counter() - start

    assert response.status_code == 200
    assert elapsed < 1.0, f"recipe list took {elapsed:.3f}s"


def test_uc06_shopping_list_renders_under_one_second(services, client):
    """Verifies: REQ-011-AC2"""
    recipe = services.recipe.create_recipe(
        "Full week", 4, [Ingredient("Rice", 200, "g")], ["Cook"]
    )
    for day in WEEK_DAYS:
        for slot in SLOTS:
            services.plan.assign_recipe(MONDAY, day, slot, recipe.id, 4)

    start = time.perf_counter()
    response = client.get(f"/api/weeks/{MONDAY}/shopping-list")
    elapsed = time.perf_counter() - start

    assert response.status_code == 200
    assert elapsed < 1.0, f"shopping list took {elapsed:.3f}s"


def test_uc05_two_users_load_week_plan_under_one_second(services, client):
    """Verifies: REQ-011-AC3"""
    recipe = services.recipe.create_recipe(
        "Pasta", 4, [Ingredient("Noodles", 200, "g")], ["Boil"]
    )
    services.plan.assign_recipe(MONDAY, "Monday", "dinner", recipe.id, 4)

    url = f"/api/weeks/{MONDAY}/plan"
    results = []
    errors = []

    def load():
        try:
            start = time.perf_counter()
            response = client.get(url)
            results.append((response.status_code, time.perf_counter() - start))
        except Exception as exc:  # re-raised below so the real cause is visible
            errors.append(exc)

    threads = [threading.Thread(target=load) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"concurrent week-plan requests failed: {errors!r}"
    assert len(results) == 2
    for status, elapsed in results:
        assert status == 200
        assert elapsed < 1.0, f"week plan took {elapsed:.3f}s"
