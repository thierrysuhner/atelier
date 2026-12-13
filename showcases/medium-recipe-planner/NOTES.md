# medium-recipe-planner: notes

*A web app for planning meals at home. We save our recipes with their ingredients and steps, plan which recipe we cook on which day of the week, and get a shopping list that adds up the ingredients of the planned week. The recipes and plans should be kept when the app is restarted.*

The medium one of the three presentation showcases (small, medium, large), built on
2026-12-08 through the web UI, from an empty project to an approved deployment and two
maintenance changes; two more changes followed on 2026-12-13. Every agent ran on `deepseek/deepseek-v4.1-flash`. The comparison of
the three is in [presentation-showcases.md](../../docs/presentation-showcases.md).

## What was done

| Phase | Result | Model time / wall-clock | Cost |
|---|---|---|---|
| P1 Requirements | 2 rounds of questions (10 in all), a conflict review (1 conflict, 3 overlaps), 17 requirements | 2:28 / 4:32 | $0.015 |
| P2–P3 Design | 7 use cases, 16 classes, 7 sequence diagrams, 3 components, 10 decisions, an API contract with 10 endpoints; 1 review round, then 0 findings | 9:11 / 11:25 | $0.143 |
| P4 Code | 20 files, 1,936 lines; one chat round and 3 Developer rounds for the structure check | 8:48 / 11:44 | $0.023 |
| P5 Tests | 73 unit tests; 19 of 72 failed on the first run, the Bug Fixer resolved them in 2 runs | 11:07 / 17:17 | $0.046 |
| P6 Deployment | smoke test passed first time; 53 system tests, green after 2 rounds; Explorer: 7 of 7 use cases, 139 steps, no findings | 9:02 / 16:48 | $0.073 |
| P7 C-001 (design change) | `IngredientAggregator` taken out of `ShoppingListService` | | |
| P7 C-002 (bug report → design gap) | C-001's refactor had removed the web page at `/`; the Bug Fixer found it to be a design gap and the Consistency Keeper sent it to the Architect | 15:19 / 27:55 (both) | $0.146 (both) |
| P7 C-003 (deployment change, 2026-12-13) | the smoke-test label pointed at `/api/recipes`, so "Run it here" opened raw JSON; DevOps moved it to `/` | | |
| P7 C-004 (bug report, 2026-12-13) | a week with nothing planned had no `week_start`: the shopping list showed "Week of" without a date, "Add item" got 404, Previous/Next stopped. 5 tests that failed first, then the Bug Fixer's fix; 78 tests pass | 0:59 / not measured (both) | $0.016 (both) |

## What worked

- The Bug Fixer classified C-002 correctly as a design gap, not a code bug.
- The tests caught the missing page after C-001.
- Checked by hand: a recipe planned for 6 servings scales 50 g per serving to 300 g;
  deleting a planned recipe is refused with 409; the shopping list adds up the same
  ingredient across recipes (rice 400 g); the data survives a container restart.
- C-004 went as planned: the Consistency Keeper read it as a code bug, the Test Engineer's
  5 new tests failed on the old code and passed after the fix. Checked in the browser
  afterwards: empty weeks show their date, take extra items, and Previous/Next work.

## What failed, and why

- One Design Reviewer call ran away: 131,072 output tokens in 289 s, $0.092, which is 64%
  of the design phase. There is no limit on one call's output.
- The API contract never has the page route, so the structure check pushed the refactor in
  C-001 to delete `GET /`. That cost the second change.
- A review fix added a DELETE endpoint and changed a response shape in the design, but the
  API contract stayed as it was, and the re-review still found nothing.
- During a change, the Test Engineer's "fix" of the failing tests removed the `GET /`
  assertions; I discarded that proposal by hand.
- Chat after the build phases reached the Consistency Keeper instead of the Test Engineer.
- Scaling can give fractional pieces (6.5 eggs).
- The empty-week bug (C-004) passed 73 unit tests and 53 system tests: none of them opened a
  week with nothing in it. We found it by using the page in a browser.
- Still in the app: negative amounts and nameless ingredients are accepted, 2.5 servings
  is saved as 2, two recipes can have the same title, and the delete refusal says
  "Recipe 3" instead of the title.

## Manual interventions

| Phase | What the developer had to do | Why |
|---|---|---|
| P2–P3 | ran the design review again | the runaway call |
| P7 | discarded the Test Engineer's proposal | it loosened the tests instead of fixing the code |

No file was edited by hand.

## Numbers

- Cost: $0.46, 496 model calls (see usage.md)
- Time: 62 min to an approved deployment, 1 h 30 all in; the models took 56 min
- 17 requirements, 7 use cases, 18 classes, 10 endpoints; 78 unit tests, 53 system tests; mutation score 63% (measured before C-001)
