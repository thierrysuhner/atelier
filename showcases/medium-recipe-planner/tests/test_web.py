"""Web availability, shared household, no tick-off (REQ-010, 012, 017)."""

from conftest import (
    MONDAY,
    as_list,
    as_object,
    json_lines,
    json_manual,
    json_manual_text,
)

TICK_KEYS = {"bought", "checked", "done", "ticked", "completed", "purchased"}


def _create_recipe(client, title="Pasta", servings=4):
    payload = {
        "title": title,
        "servings": servings,
        "ingredients": [{"name": "Noodles", "amount": 200, "unit": "g"}],
        "steps": ["Boil"],
    }
    response = client.post("/api/recipes", json=payload)
    assert response.status_code in (200, 201), response.text
    return as_object(response.json(), "recipe")


def _recipe_id(recipe_json):
    return recipe_json["id"]


# --- REQ-010 ---------------------------------------------------------------

def test_uc01_no_login_required_to_open_pages(client):
    """Verifies: REQ-010-AC1"""
    for url in ["/", "/api/recipes", f"/api/weeks/{MONDAY}/plan",
                f"/api/weeks/{MONDAY}/shopping-list"]:
        response = client.get(url)
        assert response.status_code == 200, f"{url} -> {response.status_code}"
        assert "www-authenticate" not in {k.lower() for k in response.headers}


# --- REQ-012 ---------------------------------------------------------------

def test_uc01_app_features_reachable_in_browser(client):
    """Verifies: REQ-012-AC1"""
    assert client.get("/").status_code == 200
    assert client.get("/api/recipes").status_code == 200
    assert client.get(f"/api/weeks/{MONDAY}/plan").status_code == 200
    assert client.get(f"/api/weeks/{MONDAY}/shopping-list").status_code == 200


def test_uc01_create_plan_and_shopping_list_via_web(client):
    """Verifies: REQ-012-AC2"""
    recipe = _create_recipe(client, "Pasta", 4)
    recipe_id = _recipe_id(recipe)

    assign = client.put(
        f"/api/weeks/{MONDAY}/plan/Monday/dinner",
        json={"recipe_id": recipe_id, "servings": 4},
    )
    assert assign.status_code in (200, 201), assign.text

    shopping = client.get(f"/api/weeks/{MONDAY}/shopping-list")
    assert shopping.status_code == 200
    assert "Noodles" in shopping.text


# --- REQ-017 ---------------------------------------------------------------

def test_uc06_shopping_list_has_no_tick_controls(client):
    """Verifies: REQ-017-AC1"""
    recipe = _create_recipe(client)
    client.put(
        f"/api/weeks/{MONDAY}/plan/Monday/dinner",
        json={"recipe_id": _recipe_id(recipe), "servings": 4},
    )
    client.post(
        f"/api/weeks/{MONDAY}/shopping-list/items", json={"text": "Paper towels"}
    )

    response = client.get(f"/api/weeks/{MONDAY}/shopping-list")
    assert response.status_code == 200
    body = response.json()

    for line in json_lines(body):
        assert not (TICK_KEYS & set(line.keys())), line
    for item in json_manual(body):
        assert not (TICK_KEYS & set(item.keys())), item


def test_uc06_clicking_item_does_not_change_state(client):
    """Verifies: REQ-017-AC2"""
    recipe = _create_recipe(client)
    client.put(
        f"/api/weeks/{MONDAY}/plan/Monday/dinner",
        json={"recipe_id": _recipe_id(recipe), "servings": 4},
    )
    before = client.get(f"/api/weeks/{MONDAY}/shopping-list").json()

    # There is no endpoint to tick an item off.
    toggle = client.post(f"/api/weeks/{MONDAY}/shopping-list/items/1/toggle")
    assert toggle.status_code in (404, 405)

    after = client.get(f"/api/weeks/{MONDAY}/shopping-list").json()
    assert json_lines(after) == json_lines(before)
    for line in json_lines(after):
        assert not (TICK_KEYS & set(line.keys()))


def test_uc07_add_and_delete_manual_items_without_ticking(client):
    """Verifies: REQ-017-AC3"""
    first = client.post(
        f"/api/weeks/{MONDAY}/shopping-list/items", json={"text": "Paper towels"}
    )
    assert first.status_code in (200, 201), first.text
    second = client.post(
        f"/api/weeks/{MONDAY}/shopping-list/items", json={"text": "Soap"}
    )
    assert second.status_code in (200, 201), second.text

    items = json_manual(client.get(f"/api/weeks/{MONDAY}/shopping-list").json())
    soap = [i for i in items if json_manual_text(i) == "Soap"][0]

    deleted = client.delete(
        f"/api/weeks/{MONDAY}/shopping-list/items/{soap['id']}"
    )
    assert deleted.status_code in (200, 204), deleted.text

    items = json_manual(client.get(f"/api/weeks/{MONDAY}/shopping-list").json())
    texts = [json_manual_text(i) for i in items]
    assert "Paper towels" in texts
    assert "Soap" not in texts
    for item in items:
        assert not (TICK_KEYS & set(item.keys()))
