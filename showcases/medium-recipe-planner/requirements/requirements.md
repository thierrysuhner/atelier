# Requirements: medium-recipe-planner

> A web app for planning meals at home. We save our recipes with their ingredients and steps, plan which recipe we cook on which day of the week, and get a shopping list that adds up the ingredients of the planned week. The recipes and plans should be kept when the app is restarted.

## REQ-001 — Store recipes with ingredients and steps

*functional, must*

The system shall let a household member create a recipe consisting of a title, a number of servings, a list of ingredients (name, amount, unit) and an ordered list of preparation steps.

**Acceptance criteria**

- **REQ-001-AC1**: Given the recipe form, When the user saves a recipe with a title, 4 servings, 5 ingredients and 3 steps, Then the recipe appears in the recipe list with exactly those ingredients and steps.
- **REQ-001-AC2**: Given a saved recipe, When the user opens its detail view, Then every ingredient is shown with its name, amount and unit, and the steps are shown in the order they were entered.
- **REQ-001-AC3**: Given a saved recipe, When the app is restarted and the recipe is opened again, Then title, servings, ingredients and steps are unchanged.

## REQ-002 — Edit an existing recipe

*functional, must*

The system shall let a household member change the title, servings, ingredients and steps of an existing recipe.

**Acceptance criteria**

- **REQ-002-AC1**: Given an existing recipe with 4 servings, When the user changes the servings to 6 and saves, Then the recipe list and the recipe detail view show 6 servings.
- **REQ-002-AC2**: Given an existing recipe, When the user adds an ingredient, removes a step and saves, Then reopening the recipe shows the changed ingredient list and step list.
- **REQ-002-AC3**: Given an edited recipe, When the app is restarted, Then the recipe still shows the edited values.

## REQ-003 — Delete a recipe, blocked while it is planned

*functional, must*

The system shall allow deleting a recipe only when no meal-plan entry uses it, and shall refuse the deletion with a message otherwise.

**Acceptance criteria**

- **REQ-003-AC1**: Given a recipe that is not used in any week's plan, When the user deletes it, Then it no longer appears in the recipe list.
- **REQ-003-AC2**: Given a recipe that is planned in any week, When the user tries to delete it, Then the deletion is refused and a message states that the recipe is still used in a plan.
- **REQ-003-AC3**: Given a recipe whose plan entries have all been removed, When the user deletes it, Then the deletion succeeds.

## REQ-004 — Weekly meal plan with breakfast, lunch and dinner

*functional, must*

The system shall provide a plan for each week that shows seven days, each with a breakfast, a lunch and a dinner slot, and shall let the user assign a recipe to a slot.

**Acceptance criteria**

- **REQ-004-AC1**: Given a week view, When it is displayed, Then it shows 7 days, each with exactly the slots breakfast, lunch and dinner.
- **REQ-004-AC2**: Given an empty dinner slot, When the user assigns the recipe "Pasta" to it, Then that slot displays "Pasta".
- **REQ-004-AC3**: Given a week with several filled slots, When the app is restarted, Then all plan entries are still in their original day and slot.

## REQ-005 — Navigate to any week

*functional, must*

The system shall let the user move the plan view forward and backward week by week to reach any week.

**Acceptance criteria**

- **REQ-005-AC1**: Given the plan of the current week, When the user navigates forward one week, Then the plan of the following week is shown.
- **REQ-005-AC2**: Given the plan of any week, When the user navigates backward one week, Then the plan of the preceding week is shown.
- **REQ-005-AC3**: Given a week far in the past or future that has no entries, When the user navigates to it, Then the empty plan for that week is shown and recipes can be assigned to it.

## REQ-006 — Scale portions per plan entry

*functional, must*

The system shall store a servings number on each plan entry and scale the recipe's ingredient amounts to that number for the shopping list, without changing the recipe itself.

**Acceptance criteria**

- **REQ-006-AC1**: Given a recipe with 4 servings containing 200 g of rice, When it is planned with 6 servings, Then the shopping list contains 300 g of rice for that week.
- **REQ-006-AC2**: Given a plan entry with 6 servings, When the user changes it to 2 servings, Then the shopping list amounts for that recipe change accordingly.
- **REQ-006-AC3**: Given a recipe planned with the same servings number that the recipe stores, When the shopping list is generated, Then its amounts equal the recipe's amounts.
- **REQ-006-AC4**: Given a recipe planned with a different servings number, When the recipe is opened in the recipe list, Then the recipe's own stored amounts are unchanged.

## REQ-007 — Weekly shopping list aggregates ingredients

*functional, must*

The system shall build a shopping list for a week that sums the scaled ingredient amounts of all planned recipes, matching ingredient names and unit texts case-insensitively after trimming whitespace and summing only amounts whose units match on that comparison.

**Acceptance criteria**

- **REQ-007-AC1**: Given a week with two planned recipes that both contain the ingredient "  Flour " in grams with 200 g and 300 g, When the shopping list is opened, Then it shows a single line for flour with 500 g.
- **REQ-007-AC2**: Given a week where the same ingredient appears once in grams and once in cups, When the shopping list is opened, Then it shows two separate lines, one per unit, each with its own summed amount.
- **REQ-007-AC3**: Given a week with three recipes planned, When the shopping list is opened, Then it contains exactly the aggregated ingredients of those three recipes.
- **REQ-007-AC4**: Given a week with no planned recipes, When the shopping list is opened, Then it contains no aggregated ingredient lines.
- **REQ-007-AC5**: Given one recipe with 200 "g" of flour and another with 300 " G " of flour, When the shopping list of a week containing both is opened, Then a single line shows 500 for that ingredient.
- **REQ-007-AC6**: Given one recipe with the unit "g" and another with the unit "grams" for the same ingredient, When the shopping list is opened, Then two separate lines are shown.

## REQ-008 — Manually added shopping list items per week

*functional, must*

The system shall let the user add extra items to a specific week's shopping list, keep them for that week regardless of plan changes, and remove them only when the user deletes them by hand.

**Acceptance criteria**

- **REQ-008-AC1**: Given the shopping list of a week, When the user adds the item "Paper towels", Then the item appears on that week's list and on no other week's list.
- **REQ-008-AC2**: Given a manual item on a week's list, When the user adds, changes or removes planned recipes of that week, Then the manual item is still on the list.
- **REQ-008-AC3**: Given a manual item, When the user deletes it by hand and the app is restarted, Then it is still absent from the list.

## REQ-009 — Data survives an app restart

*non-functional, must*

The system shall store recipes, plan entries and manual shopping-list items in persistent storage so that 100% of them are still present after the app is restarted.

**Acceptance criteria**

- **REQ-009-AC1**: Given 100 recipes, 3 planned weeks and 10 manual shopping-list items, When the app is stopped and started again, Then all 100 recipes, all plan entries and all 10 manual items are present and unchanged.
- **REQ-009-AC2**: Given data created in the app, When the server process is restarted without warning, Then no saved recipe or plan entry is lost.

## REQ-010 — No login, one shared household

*non-functional, must*

The system shall require no login and shall show every visitor the same single shared set of recipes, plans and shopping lists for the household.

**Acceptance criteria**

- **REQ-010-AC1**: Given a user opening any page of the app, When the page loads, Then no login, account creation or password prompt appears.
- **REQ-010-AC2**: Given a recipe created in one browser session, When a second browser session opens the recipe list, Then the same recipe is listed.

## REQ-011 — Page loads under one second

*non-functional, must*

The system shall render every page within 1 second with up to 100 stored recipes and up to 2 concurrent users.

**Acceptance criteria**

- **REQ-011-AC1**: Given 100 stored recipes, When a user opens the recipe list, Then the page is fully rendered within 1 second.
- **REQ-011-AC2**: Given a week with all 21 meal slots filled, When a user opens that week's shopping list, Then it is fully rendered within 1 second.
- **REQ-011-AC3**: Given 2 users loading pages at the same time, When both request the week plan, Then each response is rendered within 1 second.

## REQ-012 — Usable through a web browser

*non-functional, must*

The system shall be a web application whose recipe, plan and shopping-list features are usable through a standard web browser without installing additional client software.

**Acceptance criteria**

- **REQ-012-AC1**: Given a standard web browser, When the user opens the app's URL, Then the week plan, recipe list and shopping list are reachable without installing extra software.
- **REQ-012-AC2**: Given the app open in a browser, When the user creates a recipe, plans it and opens the shopping list, Then all three steps are completed through web pages only.

## REQ-013 — Week starts on Monday

*functional, must*

The system shall treat every week as running from Monday to Sunday, both in the meal plan and in the shopping list for that week.

**Acceptance criteria**

- **REQ-013-AC1**: Given the week view, When it is displayed, Then the days are ordered Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday.
- **REQ-013-AC2**: Given a recipe assigned to a Sunday slot, When the user navigates one week forward and then one week backward, Then that recipe is shown again in the Sunday slot of the original week and never in the Monday slot of the next week.
- **REQ-013-AC3**: Given recipes planned on the Monday through the Sunday of a week, When that week's shopping list is opened, Then exactly those recipes' ingredients are included, and no recipe planned on the neighbouring Sunday or Monday is included.

## REQ-014 — Ingredient units are free text

*functional, must*

The system shall accept any text the user types as the unit of an ingredient, without restricting it to a fixed list of units.

**Acceptance criteria**

- **REQ-014-AC1**: Given the ingredient form, When the user enters the amount 2 and the unit "handful" and saves the recipe, Then the ingredient is stored and displayed with the unit "handful".
- **REQ-014-AC2**: Given a saved ingredient with the unit "g", When the user edits the unit to "grams" and saves, Then the recipe shows the unit "grams" and the app accepted the change without offering only predefined units.

## REQ-015 — Scaled amounts rounded to at most two decimals

*functional, must*

The system shall round every scaled ingredient amount on the shopping list to at most 2 decimal places.

**Acceptance criteria**

- **REQ-015-AC1**: Given a recipe with 3 servings containing 200 g of rice, When it is planned with 2 servings and the week's shopping list is opened, Then the rice line shows 133.33 g.
- **REQ-015-AC2**: Given a recipe with 4 servings containing 200 g of rice, When it is planned with 6 servings, Then the shopping list shows 300 g with no decimal places.
- **REQ-015-AC3**: Given any week's shopping list with scaled amounts, When it is displayed, Then no amount on the list shows more than 2 decimal places.

## REQ-016 — One recipe per meal slot

*functional, must*

The system shall hold at most one recipe in each meal slot of the plan, so that a slot never contains a combination of recipes, and shall replace the existing recipe when a different recipe is assigned to an already filled slot.

**Acceptance criteria**

- **REQ-016-AC1**: Given a week plan with all 21 slots filled, When the week is displayed, Then each slot shows exactly one recipe.
- **REQ-016-AC2**: Given a dinner slot holding the recipe "Pasta", When the plan is saved and reopened, Then that slot holds only "Pasta" and no second recipe.
- **REQ-016-AC3**: Given a week in which each slot holds one recipe, When the shopping list is opened, Then it contains the ingredients of exactly 21 plan entries at most, one per slot.
- **REQ-016-AC4**: Given a dinner slot holding the recipe "Pasta", When the user assigns the recipe "Soup" to that slot, Then the slot shows only "Soup".
- **REQ-016-AC5**: Given a dinner slot where "Pasta" was replaced by "Soup", When that week's shopping list is opened, Then it contains Soup's ingredients and none of Pasta's ingredients.

## REQ-017 — No ticking off on the shopping list

*functional, must*

The system shall provide no way to tick off, check or mark shopping-list items as bought, and each list item's own contents shall not be editable; adding and deleting manual items per REQ-008 remains possible.

**Acceptance criteria**

- **REQ-017-AC1**: Given a week's shopping list with aggregated and manual items, When it is displayed, Then no item shows a checkbox, strike-through control or other tick control.
- **REQ-017-AC2**: Given a shopping list item, When the user clicks or taps the item, Then its state does not change, no item is marked as bought and no data is stored.
- **REQ-017-AC3**: Given a week's shopping list, When the user adds a manual item and deletes another manual item, Then both changes succeed and are shown on the list, while no item is marked as bought.

## Open questions

- **Q-001** (answered): Who uses the app and do they need accounts? → Single shared household, no login
- **Q-002** (answered): How detailed is a day's plan — one recipe per day or several meal slots? → Breakfast, lunch, dinner per day
- **Q-003** (answered): Do recipes have a number of servings, and should portions be scalable? → Servings stored and scalable per plan entry
- **Q-004** (answered): What must the shopping list do beyond adding up ingredients? → Aggregate plus manual extra items
- **Q-005** (answered): Which week(s) can be planned? → Any week, navigation forward/backward
- **Q-006** (answered): How large is the expected usage, and with what response times? → ~100 recipes, 1–2 users, page loads under 1 s
- **Q-007** (answered): How are ingredient quantities and units recorded, and how should the shopping list combine different units of the same ingredient? → Each ingredient has amount + unit; same-unit amounts are summed, different units are listed on separate lines
- **Q-008** (answered): How does the app know that two ingredients in different recipes are the same item? → Free-text names, matched case-insensitively after trimming
- **Q-009** (answered): Are manually added shopping-list items tied to one planned week, and do they survive when the week's plan changes? → Stored per week and must be removed by hand
- **Q-010** (answered): Besides creating recipes, must recipes be editable and deletable, and what should happen to plans that already use a deleted recipe? → Edit and delete allowed; deleting is blocked while the recipe is in a plan
- **Q-011** (answered): Which day does a week start on in the plan and shopping list? → The week starts on Monday.
- **Q-012** (answered): Are units free text or picked from a fixed list (e.g. g, kg, ml, l, piece, tsp, tbsp)? → Units are free text.
- **Q-013** (answered): How should a scaled amount be rounded when it is not a whole number, e.g. 1.5 pieces or 66.67 g? → Scaled amounts are rounded to at most 2 decimals.
- **Q-014** (answered): Can one meal slot hold more than one recipe (e.g. a main and a side for dinner)? → One recipe per meal slot.
- **Q-015** (answered): Should shopping-list items be tickable while shopping, and is the tick kept? → No ticking off; the shopping list is only for reading.
- **Q-016** (answered): With free-text units, how should two unit texts be compared when deciding whether amounts can be summed on one shopping-list line? → Unit texts are compared case-insensitively after trimming, like ingredient names.
- **Q-017** (answered): What should happen when the user assigns a recipe to a meal slot that already holds a different recipe? → Assigning a recipe to an already filled slot replaces the old recipe in that slot.
