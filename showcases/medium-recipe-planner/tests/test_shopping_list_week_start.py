"""Empty-week shopping lists must still carry their week's Monday.

Regression tests for the bug where a shopping list for a week without plan
entries and without manual items comes back with a blank ``week_start``.

The route tests exercise the HTTP API through FastAPI's test client; the
service test calls ``ShoppingListService.get_shopping_list`` directly.
"""

from conftest import (
    MONDAY,
    json_lines,
    json_manual,
    json_manual_text,
)
from week_calendar import WeekCalendar

# A date inside the Monday-to-Sunday week that starts on MONDAY.
WEDNESDAY_INSIDE_WEEK = "2024-01-03"


def test_uc06_empty_week_shopping_list_reports_its_monday(client):
    """Verifies: REQ-005-AC3, REQ-007-AC4"""
    response = client.get(f"/api/weeks/{MONDAY}/shopping-list")
    assert response.status_code == 200, response.text

    body = response.json()
    assert body.get("week_start") == MONDAY, (
        f"an empty week's shopping list must carry its Monday, got {body!r}"
    )
    assert json_lines(body) == [], (
        f"a week without plan entries must have no aggregated lines, got {body!r}"
    )


def test_uc06_empty_week_shopping_list_normalises_a_date_inside_the_week(client):
    """Verifies: REQ-005-AC3, REQ-007-AC4"""
    expected_monday = WeekCalendar().week_start_of(WEDNESDAY_INSIDE_WEEK)
    assert expected_monday == MONDAY

    response = client.get(
        f"/api/weeks/{WEDNESDAY_INSIDE_WEEK}/shopping-list"
    )
    assert response.status_code == 200, response.text

    body = response.json()
    assert body.get("week_start") == expected_monday, (
        f"a date inside a week must yield that week's Monday, got {body!r}"
    )
    assert json_lines(body) == []


def test_uc07_manual_item_on_an_empty_week_keeps_the_week_and_its_item(client):
    """Verifies: REQ-008-AC1, REQ-005-AC3"""
    added = client.post(
        f"/api/weeks/{MONDAY}/shopping-list/items", json={"text": "Paper towels"}
    )
    assert added.status_code in (200, 201), added.text

    body = client.get(f"/api/weeks/{MONDAY}/shopping-list").json()
    assert body.get("week_start") == MONDAY, (
        f"after adding a manual item the list must keep its Monday, got {body!r}"
    )
    items = json_manual(body)
    texts = [json_manual_text(item) for item in items]
    assert "Paper towels" in texts, (
        f"the manual item is missing from the week's list: {body!r}"
    )
    assert json_lines(body) == []

    towels = [item for item in items if json_manual_text(item) == "Paper towels"]
    assert len(towels) == 1
    deleted = client.delete(
        f"/api/weeks/{MONDAY}/shopping-list/items/{towels[0]['id']}"
    )
    assert deleted.status_code in (200, 204), deleted.text

    body = client.get(f"/api/weeks/{MONDAY}/shopping-list").json()
    assert body.get("week_start") == MONDAY, (
        "after deleting the last manual item the list must keep its Monday, "
        f"got {body!r}"
    )
    assert "Paper towels" not in [
        json_manual_text(item) for item in json_manual(body)
    ]


def test_uc06_get_shopping_list_sets_week_start_for_an_empty_week(services):
    """Verifies: REQ-005-AC3, REQ-007-AC4"""
    shopping = services.shopping.get_shopping_list(MONDAY)
    assert shopping.week_start == MONDAY, (
        f"an empty week's shopping list must carry its Monday, got {shopping.week_start!r}"
    )
    assert (shopping.lines or []) == []


def test_uc06_get_shopping_list_sets_monday_for_a_date_inside_an_empty_week(services):
    """Verifies: REQ-005-AC3, REQ-007-AC4"""
    expected_monday = services.calendar.week_start_of(WEDNESDAY_INSIDE_WEEK)
    assert expected_monday == MONDAY

    shopping = services.shopping.get_shopping_list(WEDNESDAY_INSIDE_WEEK)
    assert shopping.week_start == expected_monday, (
        "a date inside a week must yield that week's Monday, "
        f"got {shopping.week_start!r}"
    )
    assert (shopping.lines or []) == []
