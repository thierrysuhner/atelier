"""System tests for UC-03 (delete a recipe) against the deployed web app.

The tests talk to the running household planner over HTTP only: a recipe is
created, planned, unplanned and deleted the way the browser does it, and the
answers of the routes are checked against the acceptance criteria.
"""


def test_system_uc03_delete_unplanned_recipe_removes_it_from_list(api):
    """Verifies: UC-03, SC-03, REQ-003-AC1"""
    doomed = api.create_recipe()
    keeper = api.create_recipe()

    status, body = api.delete_recipe(doomed["id"])
    assert status in (200, 204), "deleting an unplanned recipe failed: {} {}".format(
        status, body
    )

    assert api.recipe_by_id(doomed["id"]) is None, (
        "the deleted recipe is still in GET /api/recipes"
    )
    assert api.recipe_by_id(keeper["id"]) is not None, (
        "an unrelated recipe disappeared from the list"
    )

    missing_status, _ = api.get_recipe(doomed["id"])
    assert missing_status == 404, "the deleted recipe still has a detail view"


def test_system_uc03_delete_recipe_planned_in_a_week_is_refused(api, fresh_week):
    """Verifies: UC-03, SC-03, REQ-003-AC2"""
    week = fresh_week()
    recipe = api.create_recipe()
    api.assign(week, "Sunday", "dinner", recipe["id"], servings=4)

    status, body = api.delete_recipe(recipe["id"])

    assert status == 409, "deleting a planned recipe must be refused: {} {}".format(
        status, body
    )
    assert "plan" in body.lower(), (
        "the refusal must state that the recipe is still used in a plan: {}".format(body)
    )

    # the refusal really is a refusal: nothing was removed or changed
    assert api.recipe_by_id(recipe["id"]) is not None, (
        "the planned recipe was removed anyway"
    )
    detail_status, detail_body = api.get_recipe(recipe["id"])
    assert detail_status == 200, detail_body

    entry = api.entry(week, "Sunday", "dinner")
    assert entry is not None, "the plan entry vanished after a refused deletion"
    assert api.entry_recipe_id(entry) == recipe["id"]
    assert api.entry_servings(entry) == 4.0


def test_system_uc03_delete_recipe_planned_in_a_distant_week_is_refused(api, fresh_week):
    """Verifies: UC-03, REQ-003-AC2"""
    for _ in range(4):
        fresh_week()  # burn a few weeks so this one is far from the others
    far_week = fresh_week()
    recipe = api.create_recipe()
    api.assign(far_week, "Wednesday", "lunch", recipe["id"], servings=2)

    status, body = api.delete_recipe(recipe["id"])

    assert status == 409, (
        "a recipe planned in any week must not be deletable: {} {}".format(status, body)
    )
    assert "plan" in body.lower()
    assert api.recipe_by_id(recipe["id"]) is not None


def test_system_uc03_clearing_one_of_two_plan_entries_still_blocks_deletion(api, fresh_week):
    """Verifies: UC-03, SC-08, REQ-003-AC2"""
    first_week = fresh_week()
    second_week = fresh_week()
    recipe = api.create_recipe()
    api.assign(first_week, "Monday", "lunch", recipe["id"], servings=4)
    api.assign(second_week, "Tuesday", "dinner", recipe["id"], servings=4)

    api.clear_slot(first_week, "Monday", "lunch")

    status, body = api.delete_recipe(recipe["id"])
    assert status == 409, (
        "still planned in the other week, so deletion must fail: {} {}".format(
            status, body
        )
    )
    assert "plan" in body.lower()

    remaining = api.entry(second_week, "Tuesday", "dinner")
    assert remaining is not None, "the plan entry of the second week was lost"
    assert api.entry_recipe_id(remaining) == recipe["id"]
    assert api.entry_servings(remaining) == 4.0


def test_system_uc03_delete_after_all_plan_entries_removed_succeeds(api, fresh_week):
    """Verifies: UC-03, SC-08, REQ-003-AC3"""
    first_week = fresh_week()
    second_week = fresh_week()
    recipe = api.create_recipe(servings=4)
    api.assign(first_week, "Friday", "dinner", recipe["id"], servings=6)
    api.assign(second_week, "Sunday", "breakfast", recipe["id"], servings=2)

    api.clear_slot(first_week, "Friday", "dinner")
    api.clear_slot(second_week, "Sunday", "breakfast")

    assert api.entry(first_week, "Friday", "dinner") is None, (
        "the emptied slot of the first week still holds the recipe"
    )
    assert api.entry(second_week, "Sunday", "breakfast") is None, (
        "the emptied slot of the second week still holds the recipe"
    )

    status, body = api.delete_recipe(recipe["id"])
    assert status in (200, 204), (
        "a recipe whose plan entries were all removed must be deletable: {} {}".format(
            status, body
        )
    )

    assert api.recipe_by_id(recipe["id"]) is None, "the deleted recipe is still listed"
    detail_status, _ = api.get_recipe(recipe["id"])
    assert detail_status == 404


def test_system_uc03_delete_unknown_recipe_returns_404(api):
    """Verifies: UC-03. DELETE /api/recipes/{recipe_id} answers 404 for a recipe that does not exist."""
    unknown_id = 987654321
    while api.recipe_by_id(unknown_id) is not None:  # never assume which ids exist
        unknown_id += 1

    status, body = api.delete_recipe(unknown_id)
    assert status == 404, "deleting a nonexistent recipe must answer 404: {} {}".format(
        status, body
    )
