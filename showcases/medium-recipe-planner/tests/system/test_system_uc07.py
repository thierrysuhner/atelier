"""System tests for UC-07 (manual shopping-list items) against the live app.

Manual items are added to one week, kept through plan changes and deleted by
hand, all through the shopping-list routes.
"""

from datetime import date, timedelta


def texts(api, manual):
    return [api.manual_text(item) for item in manual]


def test_system_uc07_manual_item_belongs_to_one_week_only(api, fresh_week):
    """Verifies: UC-07, SC-07, REQ-008-AC1"""
    week = fresh_week()
    other_week = fresh_week()

    label = api.unique("Paper towels")
    item = api.add_manual_item(week, label)
    assert api.manual_text(item) == label

    _lines, manual = api.shopping_parts(week)
    assert label in texts(api, manual), (
        "the manual item is not on that week's shopping list: {}".format(manual)
    )

    _other_lines, other_manual = api.shopping_parts(other_week)
    assert label not in texts(api, other_manual), (
        "the manual item leaked into another week's list: {}".format(other_manual)
    )


def test_system_uc07_manual_item_survives_plan_changes(api, fresh_week):
    """Verifies: UC-07, REQ-008-AC2"""
    week = fresh_week()

    label = api.unique("Kitchen roll")
    api.add_manual_item(week, label)

    recipe = api.create_recipe(title=api.unique("Planned recipe"), servings=2)
    api.assign(week, "Monday", "lunch", recipe["id"], servings=4)
    api.assign(week, "Monday", "lunch", recipe["id"], servings=2)
    status, body = api.clear_slot(week, "Monday", "lunch")
    assert status in (200, 204), "clearing the slot failed: {} {}".format(status, body)

    _lines, manual = api.shopping_parts(week)
    assert label in texts(api, manual), (
        "the manual item disappeared when the plan changed: {}".format(manual)
    )


def test_system_uc07_manual_item_is_deleted_by_hand(api, fresh_week):
    """Verifies: UC-07, SC-07, REQ-008-AC3, REQ-017-AC3"""
    week = fresh_week()

    doomed = api.add_manual_item(week, api.unique("To be deleted"))
    keeper = api.add_manual_item(week, api.unique("To be kept"))

    status, body = api.delete_manual(week, api.manual_id(doomed))
    assert status in (200, 204), "deleting a manual item failed: {} {}".format(status, body)

    _lines, manual = api.shopping_parts(week)
    remaining = texts(api, manual)
    assert api.manual_text(doomed) not in remaining, (
        "the deleted manual item is still on the list: {}".format(remaining)
    )
    assert api.manual_text(keeper) in remaining, (
        "deleting one item removed another one: {}".format(remaining)
    )


def test_system_uc07_empty_manual_item_text_is_rejected(api, fresh_week):
    """Verifies: UC-07. POST /api/weeks/{week_start}/shopping-list/items refuses an empty text with 400."""
    week = fresh_week()

    for text in ("", "   "):
        status, body = api.add_manual(week, text)
        assert status == 400, "an empty manual item must be refused: {} {}".format(
            status, body
        )


def test_system_uc07_manual_item_of_a_date_inside_a_week_lands_on_that_week(api, fresh_week):
    """Verifies: UC-07, REQ-008-AC1. A week_start that is not a Monday is normalised to
    the Monday of that week, so the manual item belongs to that week only."""
    monday = fresh_week()
    tuesday = (date.fromisoformat(monday) + timedelta(days=1)).isoformat()
    other_week = fresh_week()

    label = api.unique("Spoons")
    status, body = api.add_manual(tuesday, label)
    assert status in (200, 201), "adding to a date inside a week failed: {} {}".format(
        status, body
    )

    _lines, manual = api.shopping_parts(monday)
    assert label in texts(api, manual), (
        "the item was not stored in the week of its Monday: {}".format(manual)
    )
    _other_lines, other_manual = api.shopping_parts(other_week)
    assert label not in texts(api, other_manual), (
        "the item leaked into another week's list: {}".format(other_manual)
    )


def test_system_uc07_manual_item_needs_a_week_start_that_is_a_date(api, fresh_week):
    """Verifies: UC-07. POST /api/weeks/{week_start}/shopping-list/items answers 400
    when week_start is not a Monday ISO date at all."""
    status, body = api.add_manual("not-a-date", api.unique("Spoons"))
    assert status == 400, "a week_start that is not a date must be refused: {} {}".format(
        status, body
    )


def test_system_uc07_malformed_manual_item_body_is_rejected(api, fresh_week):
    """Verifies: UC-07. POST /api/weeks/{week_start}/shopping-list/items answers 422 for a malformed JSON body."""
    week = fresh_week()

    status, body = api.request(
        "POST", "/api/weeks/{}/shopping-list/items".format(week), raw='{"text": '
    )
    assert status == 422, "a malformed body must be refused with 422: {} {}".format(
        status, body
    )


def test_system_uc07_deleting_an_unknown_manual_item_returns_404(api, fresh_week):
    """Verifies: UC-07. DELETE /api/weeks/{week_start}/shopping-list/items/{item_id} answers 404 for an item that is not on that week."""
    week = fresh_week()

    status, body = api.delete_manual(week, 987654321)
    assert status == 404, "an unknown manual item must answer 404: {} {}".format(
        status, body
    )

    # an item of one week cannot be deleted through another week
    item = api.add_manual_item(week, api.unique("Only here"))
    other_week = fresh_week()
    status, body = api.delete_manual(other_week, api.manual_id(item))
    assert status == 404, "deleting a week's item through another week must answer 404: {} {}".format(
        status, body
    )

    _lines, manual = api.shopping_parts(week)
    assert api.manual_text(item) in texts(api, manual), (
        "the item was removed by a delete of another week"
    )
