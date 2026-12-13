# Design decisions

## D-001 — Tech stack

**Chosen:** Python with FastAPI serving JSON, a browser single-page app as the client, SQLite as the database file

**Alternatives:** Django with server-rendered templates; Node.js/Express; PostgreSQL or an ORM over a separate DB server

**Why:** Developer answered Q-018 Python (fully supported), Q-019 JSON API + single-page app and Q-020 SQLite file. Python + FastAPI gives the JSON API with little code, and SQLite is a single file with no extra service for a 2-user household app (REQ-011, REQ-012).

**Affects:** tech_stack, component:web, component:storage

## D-002 — Household and access model

**Chosen:** One single shared data set, no user, account or session model at all; no authentication code and no owner column on any table

**Alternatives:** Login with accounts and per-user data; A single household record with a switchable profile

**Why:** REQ-010 requires no login and the same recipes, plans and lists for every visitor; modelling users would add features the requirements do not ask for.

**Affects:** A-member, class:ApiController

## D-003 — How a week is identified

**Chosen:** Every week is stored as the ISO date of its Monday (week_start); a plan entry is (week_start, day, slot)

**Alternatives:** ISO calendar week number plus year; A plain date per slot with no week key

**Why:** REQ-013 fixes weeks Monday to Sunday and REQ-005 needs navigation to any week. A Monday date is unambiguous across year boundaries and makes the week filter a simple equality, so neighbouring Sunday/Monday entries can never leak in (REQ-013-AC2, AC3).

**Affects:** class:PlanEntry, class:ManualItem, class:WeekCalendar, class:PlanRepository

## D-004 — One recipe per slot

**Chosen:** plan_entry has a unique constraint on (week_start, day, slot); assigning to a filled slot replaces the row (upsert)

**Alternatives:** A list of recipes per slot; Delete-then-insert in the service without a constraint

**Why:** REQ-016 requires at most one recipe per slot and replacement on re-assignment; the database constraint guarantees it even with 2 concurrent users (REQ-011-AC3).

**Affects:** class:PlanRepository, class:PlanService, class:Database

## D-005 — Where portions are scaled

**Chosen:** Scaled amounts are computed on read in Recipe.scaled_ingredients; the recipe's own amounts are never rewritten

**Alternatives:** Store scaled copies per plan entry; Store a scale factor on the recipe

**Why:** REQ-006-AC4 requires the recipe's stored amounts to stay unchanged while the shopping list scales; computing on read keeps one source of truth and makes changes to the entry servings take effect immediately (REQ-006-AC2).

**Affects:** class:Recipe, class:IngredientAggregator, class:PlanEntry

## D-006 — Ingredient aggregation key and rounding

**Chosen:** IngredientAggregator groups by (name, unit) after strip() and lower() on both, sums the unrounded scaled amounts of matching lines, then rounds each resulting line amount once to at most 2 decimals

**Alternatives:** Group by ingredient name only and merge units; Normalise units through a fixed conversion table; Round every scaled amount before summing

**Why:** REQ-007 demands summing '  Flour  ' with 'flour' and 'g' with ' G ', but keeping 'g' and 'grams' apart (REQ-007-AC6); REQ-014 forbids a fixed unit list, so text comparison without a conversion table is the only option. REQ-015 limits the displayed amount to 2 decimals; rounding once after summing avoids drift (three entries of 133.333 g give 400, not 399.99) and matches REQ-015-AC1/AC3.

**Affects:** class:IngredientAggregator, class:ShoppingLine, class:Recipe

## D-007 — Manual shopping-list items

**Chosen:** Separate manual_item table keyed by week_start, appended to the week's list unaggregated and never mixed into the aggregated lines

**Alternatives:** Store them as ingredients of a pseudo recipe; Store them in the plan

**Why:** REQ-008 requires them to stay on one week's list regardless of plan changes and to be deletable by hand only; keeping them apart also keeps them out of the aggregation and out of the recipe deletion check.

**Affects:** class:ManualItem, class:ManualItemRepository, class:ShoppingList

## D-008 — No tick-off on the shopping list

**Chosen:** No bought/checked column, no route and no UI control to change an item's state; only add and delete of manual items exist

**Alternatives:** Add a tick flag but hide it in the UI; Store bought state per shopping session

**Why:** REQ-017 forbids any tick-off, and adding state the requirements forbid would only create a way to violate them.

**Affects:** class:ApiController, class:IngredientAggregator, class:ShoppingLine

## D-009 — Persistence behaviour

**Chosen:** SQLite file in WAL mode, every write committed in a single transaction before the response is returned, one connection shared by the repositories

**Alternatives:** An ORM with a session flush at request end; Writing JSON files on shutdown

**Why:** REQ-009-AC2 requires no saved recipe or plan entry to be lost when the process stops without warning; commit-per-write plus WAL is the smallest thing that satisfies it without a database server.

**Affects:** class:Database, class:RecipeRepository, class:PlanRepository, class:ManualItemRepository

## D-010 — Class split

**Chosen:** Three services (RecipeService, PlanService, ShoppingListService) beside the load-then-delegate IngredientAggregator, three repositories (Recipe/Plan/ManualItem) and one Database, plus thin model classes and ApiController

**Alternatives:** A single HouseholdService and one repository; Putting the shopping-list logic onto Recipe; Keeping scaling and aggregation inside ShoppingListService

**Why:** The rules live in three clearly separated areas (recipes, plan, shopping list) and the deletion rule (REQ-003) needs the plan from the recipe side, which is why RecipeService depends on PlanRepository. Change C-001 further separates loading (ShoppingListService) from pure computation (IngredientAggregator), so the aggregation rules can be tested without a database. The division into web/core/storage matches the deployment.

**Affects:** component:web, component:core, component:storage, class:IngredientAggregator, class:ShoppingListService

## D-011 — Emptying a plan slot

**Chosen:** ApiController.clear_slot on the route DELETE /api/weeks/{week_start}/plan/{day}/{slot} calls PlanService.clear_slot, which deletes the slot's entry through PlanRepository.delete_entry

**Alternatives:** Only overwriting a slot with another recipe; Clearing implicitly by deleting the recipe

**Why:** Reviewer finding F-1: without a delete route the user could never remove a meal from the plan and REQ-003-AC3 (delete succeeds once the plan entries are removed) was unreachable through the web API. Deleting the recipe itself must not be the way to empty a plan.

**Affects:** class:ApiController, class:PlanService, class:PlanRepository, UC-04

## D-012 — Week navigation

**Chosen:** GET /api/weeks/{week_start}/plan returns a WeekPlan with week_start, previous_week_start and next_week_start computed by WeekCalendar.previous_week/next_week; the client requests the neighbouring Monday through the same route

**Alternatives:** Separate /next and /previous routes; Computing the target Monday only in the browser

**Why:** Reviewer finding F-3 and REQ-005: the Monday-to-Sunday rule (REQ-013) must not be duplicated in the client, so the server computes the neighbouring week starts and the client only asks for the week it is told.

**Affects:** class:WeekPlan, class:PlanService, class:WeekCalendar, class:ApiController

## D-013 — Separating shopping-list loading from aggregation (change C-001)

**Chosen:** IngredientAggregator.aggregate(plan_entries, recipes_by_id, manual_items) is a pure function doing all scaling, (name, unit) grouping, single rounding and manual-item appending; ShoppingListService.get_shopping_list only loads the week's entries, recipes and manual items and delegates

**Alternatives:** Leaving scaling and aggregation in ShoppingListService; Putting the aggregation into ShoppingList or Recipe

**Why:** Developer request in change C-001: the aggregation rules (REQ-006, REQ-007, REQ-013-AC3, REQ-015, REQ-016-AC3, REQ-017-AC1) get one owner that takes already-loaded data and needs no repository, so the repositories stay free of business rules and the ShoppingListService keeps only the loading and the manual-item bookkeeping.

**Affects:** class:IngredientAggregator, class:ShoppingListService, class:ShoppingList, class:ShoppingLine, class:Recipe, UC-06, SC-06

## D-014 — Serving the single-page app page at / (change C-002)

**Chosen:** ApiController.index_page() is a designed operation with the route GET / : it returns the file src/index.html unchanged as text/html with status 200, without any authentication. Routes are carried on the controller operations themselves (description plus post-conditions), because the design model has no separate endpoint catalog; every ApiController method therefore names its method and path, including clear_slot (DELETE /api/weeks/{week_start}/plan/{day}/{slot})

**Alternatives:** A server-rendered template route instead of a static shell; Serving the shell as an undocumented StaticFiles mount; Redirecting / to a static file URL

**Why:** Developer report in change C-002 / failing test test_uc01_no_login_required_to_open_pages: the design contained only JSON API operations, so the single-page app shell had no designed route and FastAPI answered 404 at /. REQ-010-AC1 and REQ-012-AC1 require every visitor to reach the app's pages at its URL with no login and without extra client software, so serving the shell is part of the API contract, not an implementation detail. Reviewer finding F-1 asked for a catalog entry; this model carries no endpoint list, so the route is stated on the operation itself (GET / -> index_page, status 200, no auth) and on every other controller method, which is what the wiring in main.py must follow.

**Affects:** class:ApiController, component:web, UC-05, SC-10, ACT-03, class:PlanService, class:PlanRepository
