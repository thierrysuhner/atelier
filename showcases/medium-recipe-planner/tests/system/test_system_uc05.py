"""System tests for UC-05 (navigate between weeks) against the deployed app.

The client navigates by asking for the plan of a Monday; the tests walk forward
and backward one week at a time and check the plan that comes back.
"""

from datetime import date, timedelta


def shift(week, days):
    return (date.fromisoformat(week) + timedelta(days=days)).isoformat()


def iso(value):
    return str(value)[:10] if value is not None else None


def test_system_uc05_plan_names_the_neighbouring_week_mondays(api):
    """Verifies: UC-05, SC-05, REQ-005-AC1, REQ-005-AC2"""
    week = api.a_fresh_week()

    payload = api.plan_payload(week)
    assert iso(api.field(payload, "week_start", "start", "monday")) == week, (
        "the plan does not name the week it belongs to: {}".format(payload)
    )

    following = api.field(payload, "next_week_start", "next_monday", "next")
    previous = api.field(
        payload, "previous_week_start", "prev_week_start", "previous_monday", "previous"
    )
    assert iso(following) == shift(week, 7), (
        "the plan must name the Monday of the following week: {}".format(payload)
    )
    assert iso(previous) == shift(week, -7), (
        "the plan must name the Monday of the preceding week: {}".format(payload)
    )

    # forward one week
    next_payload = api.plan_payload(shift(week, 7))
    assert iso(api.field(next_payload, "week_start", "start", "monday")) == shift(week, 7)

    # and back again
    back_payload = api.plan_payload(shift(week, 7 - 7))
    assert iso(api.field(back_payload, "week_start", "start", "monday")) == week


def test_system_uc05_sunday_entry_stays_in_its_own_week_after_navigation(api):
    """Verifies: UC-05, REQ-005-AC1, REQ-005-AC2, REQ-013-AC2"""
    week = api.a_fresh_week()
    recipe = api.create_recipe(title=api.unique("Sunday dinner"), servings=4)

    api.assign(week, "Sunday", "dinner", recipe["id"], servings=4)

    # one week forward: the Monday of the following week must not hold it
    next_week = shift(week, 7)
    for entry in api.entries(next_week):
        assert api.entry_recipe_id(entry) != recipe["id"], (
            "the Sunday dinner of the previous week leaked into the next week"
        )
    assert api.entry(next_week, "Monday", "dinner") is None, (
        "the Sunday recipe was moved to the Monday slot of the next week"
    )

    # one week backward: it is back in the Sunday slot of the original week
    entry = api.entry(week, "Sunday", "dinner")
    assert entry is not None, "the Sunday dinner disappeared after navigating away and back"
    assert api.entry_recipe_id(entry) == recipe["id"]
    assert api.entry_servings(entry) == 4.0


def test_system_uc05_empty_week_in_the_past_and_future_shows_and_takes_entries(api):
    """Verifies: UC-05, REQ-005-AC3, REQ-013-AC1"""
    for week in (api.week_start(-1300), api.week_start(1300)):
        payload = api.plan_payload(week)
        assert iso(api.field(payload, "week_start", "start", "monday")) == week, (
            "the empty week {} is not shown".format(week)
        )

        days = api.field(payload, "days")
        if isinstance(days, list) and days:
            # the day may be a plain name or an object carrying the name
            names = []
            for day in days:
                if isinstance(day, dict):
                    names.append(api.normalized(api.field(day, "day", "name", "weekday")))
                else:
                    names.append(api.normalized(day))
            assert names == [
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
            ], "the week view must run Monday to Sunday, got {}".format(names)

        recipe = api.create_recipe(title=api.unique("Distant week plan"), servings=2)
        api.assign(week, "Thursday", "lunch", recipe["id"], servings=2)

        entry = api.entry(week, "Thursday", "lunch")
        assert entry is not None, "no recipe can be assigned to the week {}".format(week)
        assert api.entry_recipe_id(entry) == recipe["id"]
        assert api.entry_servings(entry) == 2.0


def test_system_uc05_date_inside_a_week_names_the_whole_week(api):
    """Verifies: UC-05, SC-05. A week_start that is not a Monday names the week
    containing it: the plan returned is the Monday-to-Sunday plan of that week."""
    monday = api.week_start(1500)
    tuesday = shift(monday, 1)

    payload = api.plan_payload(tuesday)

    assert iso(api.field(payload, "week_start", "start", "monday")) == monday, (
        "the plan of a date inside the week must be the plan of that week's Monday: {}".format(
            payload
        )
    )
    assert iso(api.field(payload, "previous_week_start", "prev_week_start")) == shift(
        monday, -7
    ), "the normalised week must name the same neighbouring weeks: {}".format(payload)
    assert iso(api.field(payload, "next_week_start", "next_monday")) == shift(
        monday, 7
    ), "the normalised week must name the same neighbouring weeks: {}".format(payload)
    assert api.entries(tuesday) == api.entries(monday), (
        "the plan of a date inside a week must be the plan of that week"
    )


def test_system_uc05_week_start_that_is_not_a_date_is_rejected(api):
    """Verifies: UC-05. GET /api/weeks/{week_start}/plan answers 400 when week_start
    is not a Monday ISO date at all."""
    status, body = api.plan("not-a-date")
    assert status == 400, "a week_start that is not a date must be refused: {} {}".format(
        status, body
    )
