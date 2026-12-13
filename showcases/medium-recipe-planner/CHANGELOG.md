# Changelog: medium-recipe-planner

Changes after the design was approved (change plans), newest first.

## C-004 — Empty-week shopping list returns blank week_start

*2026-12-13, bug report*

**Request:** Bug: on the Shopping list tab, a week with nothing planned and no extra items breaks. GET /api/weeks/{week_start}/shopping-list answers week_start "" for such a week (the ingredient aggregator takes the week from the first plan entry or manual item, and there is none). In the page the header then shows only "Week of" without a date, "Add item" posts to /api/weeks//shopping-list/items and fails with "Not Found", and Previous/Next week stop working. To reproduce: open the Shopping list and click "Next week" until a week with nothing in it. Expected: the answer always carries the requested week (its Monday), so an empty week shows its date and "Nothing planned", extra items can be added to it, and navigation keeps working (REQ-005-AC3, REQ-007-AC4, REQ-008-AC1).

| Artefact | What happened | Commits |
|---|---|---|
| tests | updated: tests/test_shopping_list_week_start.py added | f483109 |
| code | updated: src/ingredient_aggregator.py changed, src/shopping_list_service.py changed | 1a75746 |
| deployment | not affected, approved again |  |

**Tests:** 78 passed, 0 failed.
**Smoke test:** It builds, starts, and works.

## C-003 — Smoke label points at / instead of /api/recipes

*2026-12-13, deployment change*

**Request:** Change request for the deployment: "Run it here" opens http://…/api/recipes, so all you see is raw JSON ({"recipes":[]}) instead of the planner. The run opens the page the smoke test checks, and deploy/docker-compose.yml sets the label se-env.smoke to "http:8000:/api/recipes". Please make the smoke test check the web page at / instead (it answers 200 with the HTML page), so "Run it here" opens the recipe planner itself. Nothing else should change.

| Artefact | What happened | Commits |
|---|---|---|
| deployment | updated: deploy/docker-compose.yml changed | f7b158d |

**Tests:** 73 passed, 0 failed.
**Smoke test:** It builds, starts, and works.

## C-002 — test_uc01_no_login_required_to_open_pages needs a design change

*2026-12-08 · design change*

**Request:** test_uc01_no_login_required_to_open_pages still fails, and the code can't fix it: **test_uc01_no_login_required_to_open_pages**: the design can't meet the requirement. The requirement (REQ-010-AC1, and REQ-012) wants any visitor to be able to open the app's page at / with no login. The test opens / expecting 200 with the meal-planner page, but the app has no route for / anymore, so FastAPI answers 404. The cause is not a mistake inside an existing method: the design's contracts for ApiController only describe the JSON API (list_recipes, create_recipe, get_week_plan, get_shopping_list, ...) and contain no operation for serving the single-page app at GET /. The page src/index.html therefore has nowhere to be served from, and adding a route for it would introduce a method/route the design does not have — exactly the kind of change the Architect has to make. So I made no patch. What the Architect has to change: add to the design's API contract a page operation for the single-page app, e.g. `ApiController.index_page` (no parameters, returns the src/index.html document as text/html), and specify that GET / is wired to it with no authentication. With that in the design, the wiring in src/main.py can serve / again and both failing web tests will pass. The Bug Fixer found that the design can't meet the requirement.

| Artefact | What happened | Commits |
|---|---|---|
| design | updated: use case UC-01 changed: description, use case UC-05 changed: requirement_ids, description, method WeekCalendar.next_week changed: contract changed, method WeekCalendar.previous_week changed: contract changed, method RecipeService.create_recipe changed: description changed, method RecipeService.update_recipe changed: description changed and 31 more | 2b907ae |
| code | updated: src/api_controller.py changed, src/main.py changed | ae949d3 |
| tests | updated: tests/test_scenarios.py changed | f3b5e8b |
| deployment | not affected, approved again |  |

**Tests:** 73 passed, 0 failed.
**Smoke test:** It builds, starts, and works.

## C-001 — Extract IngredientAggregator from ShoppingListService

*2026-12-08 · design change · stopped*

**Request:** Design change, no new behaviour: the rule that turns plan entries into shopping-list lines (scaling by servings, matching names and units case-insensitively, summing, rounding to 2 decimals) should move out of ShoppingListService into its own class IngredientAggregator, so it can be tested and reused on its own. ShoppingListService then only loads the data and calls the aggregator.

| Artefact | What happened | Commits |
|---|---|---|
| design | updated: class IngredientAggregator added: in core, method ShoppingListService.get_shopping_list changed: contract changed; description changed, relation ShoppingListService → Recipe removed: dependency, relation ShoppingListService → IngredientAggregator added: dependency, relation ShoppingListService → ShoppingList changed: label 'builds' → 'returns', message SC-06 removed: ShoppingListService → Recipe.scaled_ingredients and 8 more | 2c9d527 |
| code | updated: src/ingredient_aggregator.py added, src/main.py changed, src/shopping_list_service.py changed | 7524bb7 |
| tests | not updated (draft) | f6830a8 |
| deployment | not affected, not approved again (stale) |  |

**Tests:** 70 passed, 2 failed. Failing: test_uc01_no_login_required_to_open_pages, test_uc01_app_features_reachable_in_browser.
**Not finished:** tests, deployment still need updating and approval.

## Full history

Newest first. Approvals are marked.

- `1930fbc` 2026-12-13 18:13 | Change summary: C-004 — Empty-week shopping list returns blank week_start
- `1a75746` 2026-12-13 18:08 | Change C-004, step 2: the code (Bug Fixer) — **approved code, approved deployment, approved tests**
- `f483109` 2026-12-13 18:07 | Change C-004, step 1: the tests (Test Engineer)
- `ee39cad` 2026-12-13 16:09 | Change summary: C-003 — Smoke label points at / instead of /api/recipes
- `f7b158d` 2026-12-13 16:08 | Accept: Deployment: In deploy/docker-compose.yml change the smoke-test label… — **approved deployment**
- `93c9ce0` 2026-12-08 12:12 | Change summary: C-002 — test_uc01_no_login_required_to_open_pages needs a design change
- `f3b5e8b` 2026-12-08 12:11 | Accept: Tests: After this change, the tests can't be approved: - SC-10 has… — **approved deployment, approved tests**
- `ae949d3` 2026-12-08 12:09 | Change C-002, step 2: the code (Developer) — **approved code**
- `2b907ae` 2026-12-08 12:07 | Accept: Design change: Fixed change C-002 as asked: ApiController.index_page() is… — **approved design**
- `6daad72` 2026-12-08 12:01 | Change summary: C-001 — Extract IngredientAggregator from ShoppingListService
- `f6830a8` 2026-12-08 11:56 | Change C-001, step 3: the tests (Test Engineer)
- `7524bb7` 2026-12-08 11:53 | Change C-001, step 2: the code (Developer) — **approved code**
- `2c9d527` 2026-12-08 11:50 | Accept: Design change: Change C-001 applied: IngredientAggregator extracted from… — **approved design**
- `40b2fc9` 2026-12-08 11:38 | Accept: System tests: Fix the failing system tests. They fail against the… — **approved deployment, approved tests**
- `41969ba` 2026-12-08 11:35 | Accept: System tests: for every use case — **approved tests**
- `ca14e49` 2026-12-08 11:30 | First draft of the deployment
- `30594fe` 2026-12-08 11:27 | Fix test_sc04_assign_recipe_to_dinner_slot — **approved code, approved tests**
- `af6ae6e` 2026-12-08 11:26 | Fix test_uc01_recipe_list_renders_under_one_second
- `85f67de` 2026-12-08 11:25 | First draft of the tests
- `5d52f85` 2026-12-08 11:11 | Accept: Code: Developer, please change the code: the design's web… — **approved code**
- `0341da2` 2026-12-08 11:06 | First draft of the code
- `df1c85a` 2026-12-08 11:00 | Accept: Design change: Fixed all five reviewer findings and kept everything else… — **approved design**
- `a560a21` 2026-12-08 10:52 | Accept: Design: API contract, 10 endpoints
- `432d3d7` 2026-12-08 10:51 | Design decisions
- `82e647d` 2026-12-08 10:51 | First draft of the design
- `46b7223` 2026-12-08 10:49 | Developer's answers (design)
- `ef4054e` 2026-12-08 10:49 | Design questions, round 1
- `750af60` 2026-12-08 10:48 | Accept: Requirements change: Reworded REQ-017 so it only forbids ticking off / marking… — **approved requirements**
- `160ac36` 2026-12-08 10:47 | Accept: Requirements change: Recorded both answers. REQ-007 now compares unit texts the…
- `58446e7` 2026-12-08 10:47 | Accept: Requirements change: Thanks — all five answers are now folded in: Monday week…
- `ac71d49` 2026-12-08 10:46 | First draft of the requirements
- `cbddcf8` 2026-12-08 10:45 | Developer's answers
- `ffdc568` 2026-12-08 10:45 | Clarifying questions, round 2
- `ed2d499` 2026-12-08 10:44 | Developer's answers
- `2bc66c3` 2026-12-08 10:44 | Clarifying questions, round 1
- `4f2938c` 2026-12-08 10:44 | Create project
