"""System tests for UC-04 (plan meals for a week) against the deployed app.

Recipes are put into the week's slots through the plan routes and read back
from GET /api/weeks/{week}/plan, the way the week view does it.
"""

DAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
SLOT_NAMES = ["breakfast", "lunch", "dinner"]


def test_system_uc04_assigning_a_recipe_shows_it_in_the_slot(api, fresh_week):
    """Verifies: UC-04, SC-04, REQ-004-AC2"""
    week = fresh_week()
    recipe = api.create_recipe(title=api.unique("Pasta"), servings=4)

    entry = api.assign(week, "Monday", "dinner", recipe["id"], servings=4)
    assert api.entry_recipe_id(entry) == recipe["id"], entry

    found = api.entry(week, "Monday", "dinner")
    assert found is not None, "the dinner slot of Monday stays empty"
    assert api.entry_recipe_id(found) == recipe["id"], (
        "the dinner slot does not display the assigned recipe: {}".format(found)
    )
    assert api.entry_servings(found) == 4.0


def test_system_uc04_a_filled_slot_holds_only_the_newly_assigned_recipe(api, fresh_week):
    """Verifies: UC-04, ACT-02, REQ-016-AC4, REQ-016-AC2"""
    week = fresh_week()
    pasta = api.create_recipe(title=api.unique("Pasta"), servings=4)
    soup = api.create_recipe(title=api.unique("Soup"), servings=4)

    api.assign(week, "Thursday", "dinner", pasta["id"], servings=4)
    api.assign(week, "Thursday", "dinner", soup["id"], servings=2)

    dinner = api.entry(week, "Thursday", "dinner")
    assert dinner is not None, "the dinner slot lost its recipe"
    assert api.entry_recipe_id(dinner) == soup["id"], (
        "the slot does not show the replacing recipe: {}".format(dinner)
    )
    assert api.entry_servings(dinner) == 2.0

    thursday = [e for e in api.entries(week) if api.entry_day(e) == "thursday"]
    assert len(thursday) == 1, (
        "one meal slot must hold exactly one recipe: {}".format(thursday)
    )


def test_system_uc04_seven_days_hold_breakfast_lunch_and_dinner(api, fresh_week):
    """Verifies: UC-04, REQ-004-AC1, REQ-016-AC1, REQ-016-AC3"""
    week = fresh_week()
    recipe = api.create_recipe(title=api.unique("Everyday"), servings=2)

    for day in DAY_NAMES:
        for slot in SLOT_NAMES:
            api.assign(week, day, slot, recipe["id"], servings=2)

    entries = api.entries(week)
    filled = [(api.entry_day(e), api.entry_slot(e)) for e in entries]
    assert len(filled) == 21, "a full week must hold 21 plan entries, got {}".format(
        filled
    )
    assert len(set(filled)) == 21, "a meal slot holds more than one entry: {}".format(
        filled
    )
    for day in DAY_NAMES:
        for slot in SLOT_NAMES:
            assert (day.lower(), slot) in filled, "missing the {} {}".format(slot, day)


def test_system_uc04_assigning_an_unknown_recipe_returns_404(api, fresh_week):
    """Verifies: UC-04. PUT /api/weeks/{week_start}/plan/{day}/{slot} answers 404 for an unknown recipe."""
    week = fresh_week()
    unknown_id = 987654321
    while api.recipe_by_id(unknown_id) is not None:
        unknown_id += 1

    status, body = api.put_slot(week, "Monday", "lunch", unknown_id, servings=2)
    assert status == 404, "an unknown recipe must answer 404: {} {}".format(status, body)


def test_system_uc04_assigning_to_an_unknown_day_returns_400(api, fresh_week):
    """Verifies: UC-04. PUT /api/weeks/{week_start}/plan/{day}/{slot} answers 400 for a day that is not a day of the week."""
    week = fresh_week()
    recipe = api.create_recipe(title=api.unique("Wrong day"), servings=2)

    status, body = api.put_slot(week, "Funday", "lunch", recipe["id"], servings=2)
    assert status == 400, "an unknown day must be refused with 400: {} {}".format(
        status, body
    )


def test_system_uc04_assigning_to_an_unknown_slot_returns_400(api, fresh_week):
    """Verifies: UC-04. PUT /api/weeks/{week_start}/plan/{day}/{slot} answers 400 for a slot that is not a meal slot."""
    week = fresh_week()
    recipe = api.create_recipe(title=api.unique("Wrong slot"), servings=2)

    status, body = api.put_slot(week, "Monday", "brunch", recipe["id"], servings=2)
    assert status == 400, "an unknown meal slot must be refused with 400: {} {}".format(
        status, body
    )


def test_system_uc04_non_positive_servings_on_a_slot_is_refused(api, fresh_week):
    """Verifies: UC-04. PUT /api/weeks/{week_start}/plan/{day}/{slot} refuses a servings number that is not positive with 400."""
    week = fresh_week()
    recipe = api.create_recipe(title=api.unique("Bad servings"), servings=2)

    for servings in (0, -2):
        status, body = api.put_slot(
            week, "Monday", "lunch", recipe["id"], servings=servings
        )
        assert status == 400, "servings {} must be refused with 400: {} {}".format(
            servings, status, body
        )

    assert api.entry(week, "Monday", "lunch") is None, (
        "the refused assignment filled the slot anyway"
    )


def test_system_uc04_changing_servings_of_an_empty_slot_is_refused(api, fresh_week):
    """Verifies: UC-04, SC-09. Without a recipe_id the slot update answers 400 when the slot is empty."""
    week = fresh_week()

    status, body = api.put_slot(week, "Wednesday", "dinner", recipe_id=None, servings=4)
    assert status == 400, (
        "changing servings without a recipe on an empty slot must be refused: {} {}".format(
            status, body
        )
    )


def test_system_uc04_malformed_slot_body_is_refused(api, fresh_week):
    """Verifies: UC-04. PUT /api/weeks/{week_start}/plan/{day}/{slot} answers 422 for a malformed JSON body."""
    week = fresh_week()

    status, body = api.request(
        "PUT", "/api/weeks/{}/plan/Monday/lunch".format(week), raw='{"servings": '
    )
    assert status == 422, "a malformed body must be refused with 422: {} {}".format(
        status, body
    )
