# Showcases: a small, a medium and a large project built with Atelier

Date: 8 December 2026. All three projects were built through the Atelier UI (the web app on port 8000), from an empty project to an approved deployment, followed by at least one maintenance change each. The model was `deepseek/deepseek-v4.1-flash` via OpenRouter for every agent. Cost and call numbers come from `python -m app.tools.usage --project <name>`. Wall-clock times come from timestamps taken at each step.

| | Project | What it is |
|---|---|---|
| Small | `small-tic-tac-toe` | Two players take turns on one screen. It detects wins and draws, and after maintenance it keeps a score counter. |
| Medium | `medium-recipe-planner` | A household recipe planner. You store recipes, plan a week of meals with servings, and get an aggregated shopping list. |
| Large | `large-sports-club` | Tennis and badminton club software. It has members with admin rights and yearly fees, teams, courts, court booking with rules, and club matches with point-by-point scoring and undo. There is a public live scoreboard, overdue-fee reminders, and daily backup with restore. |

Requirements PDF mapping: §4 asks for three projects of increasing complexity, each taken end to end with at least one maintenance change. The three projects cover a requirement change (small), a design change (medium) and code changes from bug reports (medium C-002, large C-001), which is C2. Two runs injected a bug that made a test fail; the Bug Fixer then fixed it (small and large), which is C7. The table below is the comparison (C6).

## Comparison table

### Cost, calls and time

| | Small | Medium | Large |
|---|---:|---:|---:|
| **Total cost** | **$0.24** | **$0.45** | **$0.72** |
| Model calls | 263 | 465 | 563 |
| Input / output tokens | 3.7 M / 0.33 M | 11.0 M / 0.69 M | 17.2 M / 0.92 M |
| Wall-clock, build (create → deployment approved) | 39 min | 62 min | 1 h 51 min |
| Wall-clock, all in (incl. maintenance + Explorer) | 56 min | 1 h 30 min | 3 h 02 min |
| Model time, all phases | 34 min | 56 min | 1 h 26 min |
| Cost per requirement | $0.035 | $0.026 | $0.027 |
| Cost per 1,000 lines of source | $0.25 | $0.23 | $0.23 |

### Cost and time per phase

Each cell shows cost / model time / wall-clock.

| Phase | Small | Medium | Large |
|---|---|---|---|
| Requirements | $0.008 / 1:01 / 3:56 | $0.015 / 2:28 / 4:32 | $0.026 / 4:38 / 8:11 |
| Design | $0.037 / 6:18 / 8:17 | $0.143 / 9:11 / 11:25 | $0.281 / 18:03 / 21:48 |
| Code | $0.033 / 2:34 / 5:36 | $0.023 / 8:48 / 11:44 | $0.072 / 5:57 / 9:54 |
| Tests | $0.040 / 5:57 / 12:06 | $0.046 / 11:07 / 17:17 | $0.060 / 14:56 / 26:23 |
| Deployment (incl. system tests, Explorer) | $0.046 / 4:34 / 8:48 | $0.073 / 9:02 / 16:48 | $0.166 / ~33:00 / 44:22 + 12:04 + 7:22 |
| Maintenance | $0.078 / 13:31 / 17:34 | $0.146 / 15:19 / 27:55 | $0.111 / ~10:00 / 49:03 * |

\* The large project's change C-001 came from a bug report filed on the Deployment tab before "Start maintenance", so the usage tool books it under deployment (the deployment row there reads $0.277). The C-001 figures above come from the activity log for the time of the change. $0.091 of the $0.111 went to one Architect call that failed with "Can't reach the AI provider". Of the 49 minutes, about 35 were spent waiting for that failure to show.

The medium design phase is expensive because of one runaway Design Reviewer call. It produced 131,072 output tokens in 289 s and cost $0.092, which is 64% of that phase.

### Size of what was built

| | Small | Medium | Large |
|---|---:|---:|---:|
| Requirements | 7 | 17 | 27 |
| Use cases | 4 | 7 | 14 |
| Classes | 10 | 16 | 43 |
| Sequence diagrams / activities | 4 / 2 | 7 / 2 | 17 / 2 |
| Components | 2 | 3 | 7 |
| Design decisions | 6 | 10 | 19 |
| API endpoints (contract) | none (browser game) | 10 | 35 |
| Source files / lines | 15 / 986 | 20 / 1,936 | 45 / 3,078 |
| Test files / lines | 15 / 2,638 | 18 / 3,474 | 27 / 4,808 |
| Unit tests at the end | 65 | 73 | 104 |
| System tests at the end | 9 (browser) | 53 | 96 |
| Mutation score (60 sampled mutants) | 63% | 63% | 80% |
| Git commits in the workspace | 23 | 31 | 41 |

### Iterations and interventions

| | Small | Medium | Large |
|---|---|---|---|
| Question rounds (requirements) | 2 (8 questions) | 2 (10 questions) | 3 (16 questions) |
| Conflict reviews | 1 (+1 retry, empty answer) | 1 (1 conflict + 3 overlaps) | 2 (1 conflict + 4 overlaps) |
| Design review rounds until clean | 2, then 3 low/medium ones ignored | 1 → 0 findings | 3 (10 → 2 → 2 → 0) |
| Failed agent jobs that needed a retry | 1 | 1 (runaway call) | 4 (deletion guard, API contract IDs, provider failure, chat during a job) |
| Chat rounds to fix the code draft | 2 | 1 + 3 Developer rounds | 2 |
| Unit tests failing after the first test run | 0 | 19 of 72 | 20 of 94 |
| Bug Fixer runs | 1 | 2 | 4 + 1 (injected bug) + 2 (C-001) |
| System-test rounds until green | 2 | 2 | 5 (7 → 66 → 76 → 89 → 96 of 84-96) |
| Manual file edits in the platform editor | 0 | 0 | 2 |
| Agent proposals discarded by hand | 0 | 1 | 0 |
| Explorer: use cases tried / steps / findings | 4 / 147 / 0 | 7 / 139 / 0 | 8 of 14 / 673 / 1 (false positive) |
| Explorer cost | $0.017 | $0.033 | $0.047 |
| Maintenance changes | C-001 requirement change (score counter) | C-001 design change (IngredientAggregator), C-002 bug → design gap (page route) | C-001 bug report (admin pages reachable by visitors) |
| Injected bug | `some()` instead of `every()` in the draw check: 23/42 tests failed, Bug Fixer fixed it | not done | badminton cap `>=30` → `>30`: 1 test failed, Bug Fixer fixed it |

## What the numbers say

- **Cost grows slower than size.** Going from small to large meant about 4× the requirements, 3.5× the use cases and 3× the code, but only 3× the cost. Per requirement or per 1,000 lines, all three cost about the same, at 2.3 to 3.5 cents. The whole large project cost 72 cents.
- **Wall-clock time grows faster than cost.** The large project took more than 3× as long as the small one. Most of the extra time came from waiting on slow or failing provider calls: two DevOps calls of about 5 min each, and the Architect failure that took 35 min to surface. The rest went into iteration loops on system tests and requirements.
- **Design is the most expensive phase for larger projects** (32% of the medium cost and 39% of the large cost). Code is cheap in every project.
- **Deployment and system tests make up most of the calls.** On the large project, the Test Engineer alone made 234 of the 563 calls.
- **Iterations scale with size.** The large project needed more question rounds, more review rounds, more Bug Fixer runs and the only manual edits. It is also the only project where the Explorer could not cover every use case in one run.
- **Quality held up.** Every project ended with all unit and system tests green, and the large project had the best mutation score (80%). Every app worked when checked by hand.

## Did the apps work? (checked by hand)

**Small, tic-tac-toe.** Playable in the browser. Wins and a draw are detected, and "new game" resets the board. After C-001 the score counter shows 1-1-0 after two games and resets on reload. That matches the requirement, which asks for no persistence.

**Medium, recipe planner.** You can create a recipe and plan it for 6 servings: the 50 g per serving became 300 g. Deleting a recipe that is still planned is blocked with 409. The shopping list adds up the same ingredient across recipes (rice 400 g). Scaling can give fractional pieces (6.5 eggs). The data survives a container restart. After C-002 the web page at `/` is back; C-001's refactor had deleted it.

**Large, sports club** (checked on the running deployment after C-001):
- As a visitor, `/teams/new`, `/courts/new`, `/matches/new`, `/fees/schedule` and `/backup` now answer 401. The admin gets 200. This was the C-001 bug.
- The board admin is seeded from `ADMIN_EMAIL` / `ADMIN_PASSWORD`. Sessions are per-request cookies (HttpOnly).
- A second tennis team for the same player is refused: "the member already plays in another team of the same sport".
- Tennis: start, 5 points, undo restores the previous point, and the match finishes automatically at 6-0 6-0 with the winner set. Badminton finishes at 21 points.
- Booking: a free slot is accepted. An overlap gets 409. A slot 20 days ahead or at 06:00 gets 400 with a clear message.
- The public scoreboard (`/api/scoreboard`) shows the live match to a visitor without login.
- Smaller flaws were still in the app after this first check (C-003 and C-005 fixed the first three). The scoring answer sends points, games and sets as JSON strings inside JSON (the scoreboard sends real objects). The scoreboard lists match ids instead of team names. The booking form wants a raw court id. An unauthenticated `GET /members` gets 403 where the contract says 401.

### Checked again in the browser (2026-12-13), and fixed through Atelier

The tables above describe the first build. On 2026-12-13 we used all three apps in a browser through "Run it here", the way a player, a household and a club would, and fixed what we found through Atelier's own UI.

- **Small:** worked fully (wins in every line, draw, a win on the last square, input after the end ignored, keyboard, phone layout). Nothing to fix.
- **Medium, C-004 (bug report):** a week with nothing planned broke the shopping list (no date, "Add item" got 404, Previous/Next stopped). 5 tests that failed first, then the fix; 78 unit tests pass. Checked in the browser afterwards. C-003 and C-004 together cost $0.02.
- **Large, C-002 to C-005:** the page was missing controls (C-002, C-003: list endpoints, contract 35 → 39 endpoints), the scoreboard showed finished sets as "-:-", names were put in as HTML, players had to be typed as 32-character ids, members had no list of their own bookings, and a scheduled match didn't book its court (C-005: new requirement REQ-028 and REQ-010-AC3, design, code, tests). Now 126 unit tests and 109 system tests pass; the four changes cost $0.45. Checked in the browser afterwards: deuce as 40:40 and Ad, 6:0 7:5 and 21:0 0:21 21:15 with the winner's name, names as plain text, players picked by name, My bookings with Cancel, the match's court refused to members.
- **What this says about Atelier:** every one of these bugs passed all unit and system tests, because no test looked at what the page painted, or opened an empty week. Using the running app was the check that found them. Totals now: medium $0.46 (496 calls), large $1.16 (896 calls).
- **After the code review of the export (fixed by hand, not through Atelier):** seven more bugs in the large app that the browser check and all tests had passed. A score stored before C-005 could crash the public scoreboard, and an undo in such a match deleted its finished sets; a club match more than 14 days ahead was refused (the members' booking rule); a tiebreak showed "Ad:30" for 5:2; the own-bookings endpoint of REQ-028 was missing; the public team list gave away the players' names and member ids; and each scoreboard poll read every team and player from their files. Now 134 unit tests and 112 system tests pass (run locally).
- **Still in the large app:** reminders and backups run only at 02:00 and 03:00; an unauthenticated `GET /members` gets 403 where the contract says 401; "Start" on a match gives no message of its own.

## Findings about Atelier

Grouped by how much they matter. "S", "M", "L" say which project showed it.

### Important

1. **The API contract never includes the page route (M, L).** The Architect writes only the JSON endpoints, so `GET /` is missing. The structure check then pushes the Developer to delete real routes. In medium, C-001's refactor removed the web page, and the tests caught it. In large, the Developer refused to add `/` and served the page at `/login`. The same gap cost a second change (C-002) in medium.
2. **Design fixes don't update the API contract (M).** A review fix added a DELETE endpoint and changed a response shape in the design, but the contract stayed old. The re-review found 0 findings anyway. This led to contradictory structure-check messages and a Bug Fixer change to match the stale contract.
3. **Asked to "fix" failing tests, the Test Engineer sometimes loosens them (M, L).** In medium, during a change, it removed the `GET /` assertions, so a real regression would have shipped. I discarded that by hand. In large, its system-test fix accepted 403 where the contract says 401, moved the "unknown member → 404" check to another endpoint, and dropped the "backup page offers restore" check. It did list these deviations openly in its reply, and two other changes were justified (an invented route, and a contract/requirement conflict). In another round it refused to weaken 8 tests and named 4 real defects, so the behavior is inconsistent. Possible fix: a check that flags removed or widened assertions in a test proposal.
4. **The system-test writer doesn't get the deployment's settings (L).** It tried 306 guessed admin e-mail/password pairs instead of reading `config.example` or `docker-compose.yml`, and ended at 7/84. A 2-line manual edit to `tests/system/conftest.py` raised that to 66/84.
5. **The checks don't catch security or bootstrap problems (L).** The first code draft kept the login in one module-level variable, so after one admin logged in every visitor was that admin. Structure, lint and load checks all passed. There was also no way to create the first admin, and neither 27 requirements nor 3 design review rounds noticed. Both were fixed through chat.
6. **No limit on a single call's output, and slow detection of provider failures (M, L).** A runaway call (131k tokens, $0.092) and a failed Architect call ($0.091, which took about 35 min to show as failed) each cost more than whole phases.
7. **Validation errors end the job instead of going back to the model (L).** Examples: duplicate endpoint IDs in the API contract (API-11/21/31), and "missing from the output but not listed as deleted" when asked to remove a duplicate criterion. The guards are right, but the user just sees a failure and has to retry.
8. **After the build phases, chat can't reach the Test Engineer (M, L).** Messages meant for it went to the Consistency Keeper, which answered "code and design match, nothing to bring in". This happened twice.
9. **The bug-report "test must fail first" guard only runs unit tests (L).** The reproduction was in the system tests, so the guard said nothing shows the bug. Re-running the step with a "Note for the agent" worked around it.
10. **Every first code draft lacked a browser page (S, M, L)**, even though the design said `interface: web`. Each one needed a chat round.
11. **No check compares the code to the design's tech stack (L).** The design says PostgreSQL (decision D-002), but the code stores JSON files. DevOps noticed and mentioned it; nothing flagged it.

### Smaller issues and nits

- The Refinement tab's chat fails with 400 "Unknown view 'refinement'" (`app/api/routes/chat.py:26`) (S).
- "Approve the tests" first only runs the tests. A second click approves, and nothing on screen says so (L). Several panels only show a finished job's result after a page reload (S, L).
- "Run system tests" while tests are draft only ran the unit tests, without saying so (M).
- An accepted structure difference comes back when its line number changes (M).
- "Report a bug" pre-fills `Bug: @S1 — …`. Typing over it merged texts, and the bare `@S1` pulled all 431 recorded steps into the prompt (L).
- The "reason for ignoring" box sits under each finding, but Ignore acts at once, so clicking first records no reason (L).
- Requirements radio questions mix independent facts as exclusive options, and round 3 offers both "Other (describe)" and "My own answer" (L).
- Each "Fix all" design-review round tends to surface 2 new low findings (S, L).
- The Explorer's only large-project finding (`/api/scoreboard net::ERR_ABORTED`) is a false positive: the scoreboard poll gets cut off by navigation. It also stopped after 8 of 14 use cases (L).
- The Bug Fixer works one test per run. When 15 tests failed for one shared reason ("home" vs "HOME"), one chat with the Test Engineer was faster (L).
- DevOps added a data volume although the small game has no persistence (S). Stopping a run also deletes its volumes (M, by design).

### What worked well

- **The Bug Fixer classified every case correctly.** That includes "test is wrong" (a hard-coded year), "code is wrong" (a password key in the member listing, a duplicated court) and "design gap" (medium C-002, escalated to the Architect through the Consistency Keeper).
- **Guards held.** Silent deletions are refused. A bug-report change needs a failing test first. Approve and accept are refused while a job runs. Recorded passwords are masked as •••.
- **Mutation testing** found weak spots in all three test suites (57% → 63% in small after one added test). The large project reached 80%.
- **The smoke test passed on the first try** in all three deployments.
- **Whole-change preparation** (Consistency Keeper) took a requirement change through design, code and tests in 14.5 min in small, with all checks green.
- **Cost stayed far below the $5 cap** per project, and the per-project budget display was accurate.

## Features used

| Feature | S | M | L |
|---|:-:|:-:|:-:|
| Requirements questions (radio and own answers), conflict review, chat fixes | ✓ | ✓ | ✓ |
| Design generation, design review with Fix all / Ignore with reason, API contract | ✓ | ✓ | ✓ |
| Code draft, structure check, "Accept these differences", chat to Developer | ✓ | ✓ | ✓ |
| Tests, Bug Fixer, injected bug, mutation testing | ✓ | ✓ (no injected bug) | ✓ |
| Platform file editor (Monaco) | | | ✓ |
| Deployment, smoke test, system tests, "Fix failing system tests", "Accept N failure(s)" (offered, not used) | ✓ | ✓ | ✓ |
| Browser tests | ✓ | | |
| Run the app (gateway), recorded sessions, Explorer | ✓ | ✓ | ✓ |
| Report a bug with `@S#` step reference | | | ✓ |
| Maintenance: requirement change, design change, bug report, "Prepare the whole change", "Run this step", "Note for the agent" | ✓ | ✓ | ✓ |
| Traceability warnings, Gardener plan (viewed only) | ✓ | | |

Not used: the cloud deploy to Azure (the Deploy button) and the offline Bicep/actionlint check, both to avoid real cloud cost; voice input; running the Gardener's cleanup (its plan listed 75 Docker images, 30.6 GB).

## Where things are

- Workspaces: `~/se-workspaces/small-tic-tac-toe`, `~/se-workspaces/medium-recipe-planner`, `~/se-workspaces/large-sports-club` (git repos with the full history of every agent step).
- Usage per project: `python -m app.tools.usage --project <name>`.
- Exported into this repository (requirements, design with diagrams, code, tests, test, system-test, mutation and Explorer results, deployment, change log, usage, notes): [showcases/small-tic-tac-toe](../showcases/small-tic-tac-toe/NOTES.md), [showcases/medium-recipe-planner](../showcases/medium-recipe-planner/NOTES.md), [showcases/large-sports-club](../showcases/large-sports-club/NOTES.md).
