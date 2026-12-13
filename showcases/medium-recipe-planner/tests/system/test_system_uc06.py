"""System tests for UC-06 (view the weekly shopping list) against the live app.

Recipes are created and planned through the routes, then the week's shopping
list is opened and the aggregated amounts are compared with the acceptance
criteria (scaling, rounding, case-insensitive aggregation, no tick-off).
"""

from datetime import date, timedelta


def line_for(api, lines, name, unit=None):
    matches = [
        line
        for line in lines
        if api.normalized(line.get("name")) == api.normalized(name)
        and (unit is None or api.normalized(line.get("unit")) == api.normalized(unit))
    ]
    return matches


def shipped(api, line):
    return round(api.as_number(api.field(line, "amount", "quantity")), 2)


def test_system_uc06_same_ingredient_is_summed_case_and_space_insensitively(api, fresh_week):
    """Verifies: UC-06, SC-06, REQ-007-AC1, REQ-007-AC5"""
    week = fresh_week()

    first = api.create_recipe(
        title=api.unique("Flour recipe"),
        servings=4,
        ingredients=[{"name": "  Flour ", "amount": 200, "unit": "g"}],
        steps=["Mix"],
    )
    second = api.create_recipe(
        title=api.unique("More flour recipe"),
        servings=4,
        ingredients=[{"name": "Flour", "amount": 300, "unit": " G "}],
        steps=["Mix"],
    )

    api.assign(week, "Monday", "lunch", first["id"], servings=4)
    api.assign(week, "Tuesday", "dinner", second["id"], servings=4)

    lines, _manual = api.shopping_parts(week)
    flour_lines = line_for(api, lines, "Flour")
    assert len(flour_lines) == 1, (
        "expected one aggregated flour line, got {}".format(flour_lines)
    )
    assert shipped(api, flour_lines[0]) == 500.0, (
        "the aggregated flour amount must be 500 g, got {}".format(flour_lines[0])
    )


def test_system_uc06_g_and_grams_stay_two_separate_lines(api, fresh_week):
    """Verifies: UC-06, SC-06, REQ-007-AC2, REQ-007-AC6"""
    week = fresh_week()

    first = api.create_recipe(
        title=api.unique("Gram flour"),
        servings=4,
        ingredients=[{"name": "Flour", "amount": 200, "unit": "g"}],
        steps=["Mix"],
    )
    second = api.create_recipe(
        title=api.unique("Grams flour"),
        servings=4,
        ingredients=[{"name": "Flour", "amount": 300, "unit": "grams"}],
        steps=["Mix"],
    )

    api.assign(week, "Monday", "breakfast", first["id"], servings=4)
    api.assign(week, "Wednesday", "lunch", second["id"], servings=4)

    lines, _manual = api.shopping_parts(week)
    flour_lines = line_for(api, lines, "Flour")
    assert len(flour_lines) == 2, (
        "different unit texts must stay separate lines, got {}".format(flour_lines)
    )
    by_unit = {api.normalized(line.get("unit")): shipped(api, line) for line in flour_lines}
    assert by_unit.get("g") == 200.0, "the 'g' line must keep its own amount: {}".format(
        flour_lines
    )
    assert by_unit.get("grams") == 300.0, (
        "the 'grams' line must keep its own amount: {}".format(flour_lines)
    )


def test_system_uc06_amounts_follow_the_servings_of_the_plan_entry(api, fresh_week):
    """Verifies: UC-06, SC-06, SC-09, REQ-006-AC1, REQ-006-AC2, REQ-006-AC3, REQ-015-AC2"""
    week = fresh_week()

    recipe = api.create_recipe(
        title=api.unique("Rice recipe"),
        servings=4,
        ingredients=[{"name": api.unique("Rice"), "amount": 200, "unit": "g"}],
        steps=["Cook"],
    )
    rice_name = recipe["ingredients"][0]["name"]

    # 6 servings instead of the stored 4 -> 300 g
    api.assign(week, "Monday", "dinner", recipe["id"], servings=6)
    lines, _manual = api.shopping_parts(week)
    rice = line_for(api, lines, rice_name, "g")
    assert len(rice) == 1, "no rice line for the planned recipe: {}".format(lines)
    assert shipped(api, rice[0]) == 300.0, "6 of 4 servings must give 300 g, got {}".format(
        rice[0]
    )

    # change the entry to 2 servings -> 100 g
    api.assign(week, "Monday", "dinner", recipe["id"], servings=2)
    lines, _manual = api.shopping_parts(week)
    rice = line_for(api, lines, rice_name, "g")
    assert len(rice) == 1
    assert shipped(api, rice[0]) == 100.0, "2 of 4 servings must give 100 g, got {}".format(
        rice[0]
    )

    # back to the recipe's own servings -> unchanged amounts
    api.assign(week, "Monday", "dinner", recipe["id"], servings=4)
    lines, _manual = api.shopping_parts(week)
    rice = line_for(api, lines, rice_name, "g")
    assert len(rice) == 1
    assert shipped(api, rice[0]) == 200.0, (
        "with the recipe's own servings the amount must be unchanged, got {}".format(rice[0])
    )


def test_system_uc06_scaled_amounts_are_rounded_to_two_decimals(api, fresh_week):
    """Verifies: UC-06, ACT-01, REQ-015-AC1, REQ-015-AC3"""
    week = fresh_week()

    recipe = api.create_recipe(
        title=api.unique("Rounding recipe"),
        servings=3,
        ingredients=[{"name": api.unique("Rice"), "amount": 200, "unit": "g"}],
        steps=["Cook"],
    )
    rice_name = recipe["ingredients"][0]["name"]
    api.assign(week, "Friday", "dinner", recipe["id"], servings=2)

    lines, _manual = api.shopping_parts(week)
    rice = line_for(api, lines, rice_name, "g")
    assert len(rice) == 1, "no rice line for the planned recipe: {}".format(lines)
    assert shipped(api, rice[0]) == 133.33, (
        "2 of 3 servings of 200 g must show 133.33, got {}".format(rice[0])
    )

    for line in lines:
        shown = api.as_number(api.field(line, "amount", "quantity"))
        assert abs(shown - round(shown, 2)) < 1e-9, (
            "an amount with more than 2 decimals is shown: {}".format(line)
        )


def test_system_uc06_three_planned_recipes_give_exactly_their_ingredients(api, fresh_week):
    """Verifies: UC-06, SC-06, REQ-007-AC3, REQ-016-AC3"""
    week = fresh_week()

    planned = []
    for day, ingredient in (
        ("Monday", ("Pasta", 250, "g")),
        ("Wednesday", ("Sauce", 2, "cups")),
        ("Sunday", ("Cheese", 1.5, "handful")),
    ):
        name = api.unique(ingredient[0])
        recipe = api.create_recipe(
            title=api.unique("{} recipe".format(ingredient[0])),
            servings=2,
            ingredients=[{"name": name, "amount": ingredient[1], "unit": ingredient[2]}],
            steps=["Cook"],
        )
        api.assign(week, day, "dinner", recipe["id"], servings=2)
        planned.append((name, float(ingredient[1]), ingredient[2]))

    lines, _manual = api.shopping_parts(week)
    ours = [
        line
        for line in lines
        if any(api.normalized(line.get("name")) == api.normalized(name) for name, _, _ in planned)
    ]
    assert len(ours) == 3, (
        "expected exactly the 3 aggregated ingredients, got {}".format(ours)
    )
    for name, expected, unit in planned:
        found = line_for(api, lines, name, unit)
        assert len(found) == 1, "missing line for {} in {}".format(name, lines)
        assert shipped(api, found[0]) == round(expected, 2)


def test_system_uc06_empty_week_has_no_aggregated_lines(api, fresh_week):
    """Verifies: UC-06, REQ-007-AC4"""
    week = fresh_week()

    lines, manual = api.shopping_parts(week)
    assert lines == [], "a week without plan entries must have no ingredient lines"
    assert manual == [], "a week without manual items must have no manual lines"


def test_system_uc06_replaced_recipe_only_contributes_the_new_recipe(api, fresh_week):
    """Verifies: UC-06, REQ-016-AC5"""
    week = fresh_week()

    pasta_name = api.unique("Pasta")
    soup_name = api.unique("Soup")
    pasta = api.create_recipe(
        title=api.unique("Pasta recipe"),
        servings=2,
        ingredients=[{"name": pasta_name, "amount": 500, "unit": "g"}],
        steps=["Boil"],
    )
    soup = api.create_recipe(
        title=api.unique("Soup recipe"),
        servings=2,
        ingredients=[{"name": soup_name, "amount": 300, "unit": "ml"}],
        steps=["Simmer"],
    )

    api.assign(week, "Tuesday", "dinner", pasta["id"], servings=2)
    api.assign(week, "Tuesday", "dinner", soup["id"], servings=2)

    lines, _manual = api.shopping_parts(week)
    assert line_for(api, lines, soup_name), "the new recipe is missing from the shopping list"
    assert not line_for(api, lines, pasta_name), (
        "the replaced recipe's ingredients are still on the shopping list"
    )


def test_system_uc06_recipe_keeps_its_own_amounts_when_planned_scaled(api, fresh_week):
    """Verifies: UC-06, REQ-006-AC4"""
    week = fresh_week()

    recipe = api.create_recipe(
        title=api.unique("Untouched recipe"),
        servings=4,
        ingredients=[{"name": "Rice", "amount": 200, "unit": "g"}],
        steps=["Cook"],
    )
    api.assign(week, "Saturday", "lunch", recipe["id"], servings=6)

    detail = api.recipe(recipe["id"])
    assert detail.get("servings") == 4, "planning with 6 servings changed the recipe's servings"
    assert api.ingredient_triples(detail.get("ingredients")) == [("Rice", 200.0, "g")], (
        "planning with other servings changed the recipe's own amounts"
    )


def test_system_uc06_shopping_list_items_carry_no_tick_off_state(api, fresh_week):
    """Verifies: UC-06, REQ-017-AC1, REQ-017-AC2"""
    week = fresh_week()

    recipe = api.create_recipe(
        title=api.unique("Ticking check"),
        servings=2,
        ingredients=[{"name": api.unique("Carrots"), "amount": 4, "unit": "pieces"}],
        steps=["Peel"],
    )
    api.assign(week, "Monday", "breakfast", recipe["id"], servings=2)
    api.add_manual_item(week, api.unique("Paper towels"))

    lines, manual = api.shopping_parts(week)
    assert lines, "the planned recipe is missing from the shopping list"
    assert manual, "the manual item is missing from the shopping list"

    forbidden = {"checked", "bought", "done", "completed", "ticked", "purchased"}
    for item in lines + manual:
        assert not (forbidden & {api.normalized(key) for key in item}), (
            "a shopping list item carries a tick-off state: {}".format(item)
        )


def test_system_uc06_date_inside_a_week_gives_that_weeks_shopping_list(api, fresh_week):
    """Verifies: UC-06, ACT-01. A week_start that is not a Monday is normalised to the
    Monday of that week, so it opens the same shopping list as that Monday."""
    monday = fresh_week()
    tuesday = (date.fromisoformat(monday) + timedelta(days=1)).isoformat()

    recipe = api.create_recipe(
        title=api.unique("Normalised week"),
        servings=4,
        ingredients=[{"name": "Flour", "amount": 200, "unit": "g"}],
        steps=["Mix"],
    )
    api.assign(monday, "Monday", "lunch", recipe["id"], servings=4)

    status, text = api.shopping(tuesday)
    assert status == 200, "a date inside a week must open that week's list: {} {}".format(
        status, text
    )
    payload = api.parse(text)
    assert str(api.field(payload, "week_start", "monday", "start"))[:10] == monday, (
        "the shopping list of a date inside the week must be the list of its Monday: {}".format(
            payload
        )
    )
    assert api.shopping_parts(tuesday) == api.shopping_parts(monday), (
        "the shopping list of a date inside a week must be the list of that week"
    )


def test_system_uc06_week_start_that_is_not_a_date_is_rejected(api, fresh_week):
    """Verifies: UC-06. GET /api/weeks/{week_start}/shopping-list answers 400 when
    week_start is not a Monday ISO date at all."""
    status, body = api.shopping("not-a-date")
    assert status == 400, "a week_start that is not a date must be refused: {} {}".format(
        status, body
    )
