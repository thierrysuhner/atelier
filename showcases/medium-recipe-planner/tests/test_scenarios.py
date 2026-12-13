"""Scenario tests through the web API (SC-01 .. SC-10)."""

from conftest import (
    MONDAY,
    NEXT_MONDAY,
    WEEK_DAYS,
    as_object,
    json_entries,
    json_lines,
    json_manual,
    json_manual_text,
)


def _create(client, title="Pasta", servings=4, ingredients=None, steps=None):
    payload = {
        "title": title,
        "servings": servings,
        "ingredients": ingredients
        or [{"name": "Noodles", "amount": 200, "unit": "g"}],
        "steps": steps or ["Boil"],
    }
    response = client.post("/api/recipes", json=payload)
    assert response.status_code in (200, 201), response.text
    return as_object(response.json(), "recipe")


def _assign(client, recipe_id, servings=4, day="Monday", slot="dinner", week=MONDAY):
    return client.put(
        f"/api/weeks/{week}/plan/{day}/{slot}",
        json={"recipe_id": recipe_id, "servings": servings},
    )


def test_sc01_create_recipe_then_list(client):
    """Verifies: SC-01, REQ-001-AC1"""
    recipe = _create(client, "Pasta", 4)

    listed = client.get("/api/recipes")
    assert listed.status_code == 200
    assert recipe["title"] in listed.text


def test_sc02_get_then_update_recipe(client):
    """Verifies: SC-02, REQ-002-AC1"""
    recipe = _create(client, "Pasta", 4)
    recipe_id = recipe["id"]

    fetched = client.get(f"/api/recipes/{recipe_id}")
    assert fetched.status_code == 200

    updated = client.put(
        f"/api/recipes/{recipe_id}",
        json={
            "title": "Pasta",
            "servings": 6,
            "ingredients": [{"name": "Noodles", "amount": 200, "unit": "g"}],
            "steps": ["Boil"],
        },
    )
    assert updated.status_code in (200, 201), updated.text

    reopened = as_object(client.get(f"/api/recipes/{recipe_id}").json(), "recipe")
    assert reopened["servings"] == 6


def test_sc03_delete_planned_recipe_is_refused(client):
    """Verifies: SC-03, REQ-003-AC2"""
    recipe = _create(client, "Pasta")
    recipe_id = recipe["id"]
    assert _assign(client, recipe_id).status_code in (200, 201)

    deleted = client.delete(f"/api/recipes/{recipe_id}")

    assert deleted.status_code >= 400
    assert "plan" in deleted.text.lower()
    # still there
    assert client.get(f"/api/recipes/{recipe_id}").status_code == 200


def test_sc04_assign_recipe_to_dinner_slot(client):
    """Verifies: SC-04, REQ-004-AC2"""
    recipe = _create(client, "Pasta")
    recipe_id = recipe["id"]

    assigned = _assign(client, recipe_id, 4, "Monday", "dinner")
    assert assigned.status_code in (200, 201), assigned.text

    plan = client.get(f"/api/weeks/{MONDAY}/plan").json()
    entries = [
        e for e in json_entries(plan)
        if e.get("day") == "Monday" and e.get("slot") == "dinner"
    ]
    assert len(entries) == 1
    assert entries[0].get("recipe_id") == recipe_id


def test_sc05_navigate_forward_and_back(client):
    """Verifies: SC-05, REQ-005-AC1, REQ-005-AC2"""
    week = client.get(f"/api/weeks/{MONDAY}/plan").json()
    next_week = week["next_week_start"]

    following = client.get(f"/api/weeks/{next_week}/plan").json()
    assert following["week_start"] == next_week

    back = client.get(f"/api/weeks/{following['previous_week_start']}/plan").json()
    assert back["week_start"] == MONDAY


def test_sc06_open_shopping_list(client):
    """Verifies: SC-06, REQ-007-AC3"""
    first = _create(client, "Pasta", 4, [{"name": "Noodles", "amount": 200, "unit": "g"}])
    second = _create(client, "Rice", 4, [{"name": "Rice", "amount": 100, "unit": "g"}])
    _assign(client, first["id"], 4, "Monday")
    _assign(client, second["id"], 4, "Tuesday")

    response = client.get(f"/api/weeks/{MONDAY}/shopping-list")
    assert response.status_code == 200
    body = response.json()

    names = {line.get("name", "").strip().lower() for line in json_lines(body)}
    assert names == {"noodles", "rice"}


def test_sc07_add_and_delete_manual_item(client):
    """Verifies: SC-07, REQ-008-AC1"""
    added = client.post(
        f"/api/weeks/{MONDAY}/shopping-list/items", json={"text": "Paper towels"}
    )
    assert added.status_code in (200, 201), added.text

    items = json_manual(client.get(f"/api/weeks/{MONDAY}/shopping-list").json())
    towels = [i for i in items if json_manual_text(i) == "Paper towels"]
    assert len(towels) == 1

    deleted = client.delete(
        f"/api/weeks/{MONDAY}/shopping-list/items/{towels[0]['id']}"
    )
    assert deleted.status_code in (200, 204), deleted.text

    items = json_manual(client.get(f"/api/weeks/{MONDAY}/shopping-list").json())
    assert "Paper towels" not in [json_manual_text(i) for i in items]


def test_sc08_clear_slot_then_delete_recipe(client):
    """Verifies: SC-08, REQ-003-AC3"""
    recipe = _create(client, "Pasta")
    recipe_id = recipe["id"]
    _assign(client, recipe_id)

    cleared = client.delete(f"/api/weeks/{MONDAY}/plan/Monday/dinner")
    assert cleared.status_code in (200, 204), cleared.text

    deleted = client.delete(f"/api/recipes/{recipe_id}")
    assert deleted.status_code in (200, 204), deleted.text
    assert client.get(f"/api/recipes/{recipe_id}").status_code == 404


def test_sc09_change_servings_of_plan_entry(client):
    """Verifies: SC-09, REQ-006-AC2"""
    recipe = _create(client, "Rice dish", 4, [{"name": "Rice", "amount": 200, "unit": "g"}])
    recipe_id = recipe["id"]
    _assign(client, recipe_id, 6)

    changed = _assign(client, recipe_id, 2)
    assert changed.status_code in (200, 201), changed.text

    plan = client.get(f"/api/weeks/{MONDAY}/plan").json()
    entries = [
        e for e in json_entries(plan)
        if e.get("day") == "Monday" and e.get("slot") == "dinner"
    ]
    assert len(entries) == 1
    assert entries[0].get("servings") == 2

    shopping = client.get(f"/api/weeks/{MONDAY}/shopping-list").json()
    rice = [line for line in json_lines(shopping)
            if line.get("name", "").strip().lower() == "rice"]
    assert len(rice) == 1
    assert rice[0]["amount"] == 100


def test_sc10_open_app_page_without_login(client):
    """Verifies: SC-10, REQ-010-AC1, REQ-012-AC1"""
    # index_page: the app page is served as HTML, with no login of any kind.
    page = client.get("/")
    assert page.status_code == 200, page.text
    assert "text/html" in page.headers.get("content-type", "").lower(), (
        page.headers.get("content-type")
    )
    assert not page.history, "opening / must not redirect to a login page"
    assert "www-authenticate" not in {k.lower() for k in page.headers}
    assert "password" not in page.text.lower(), "the app page asks for a password"

    # get_week_plan: straight from that page the week plan is reachable, again
    # without any credentials.
    plan = client.get(f"/api/weeks/{MONDAY}/plan")
    assert plan.status_code == 200, plan.text
    assert "www-authenticate" not in {k.lower() for k in plan.headers}

    body = plan.json()
    assert body.get("week_start") == MONDAY
    assert body.get("next_week_start") == NEXT_MONDAY

    days = body.get("days") or []
    names = [
        (day.get("day") or day.get("name")) if isinstance(day, dict) else day
        for day in days
    ]
    assert names == WEEK_DAYS, f"the week plan must run Monday to Sunday, got {names}"
    assert json_entries(body) == []
