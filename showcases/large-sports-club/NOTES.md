# large-sports-club: notes

*Software for our tennis and badminton club. The club manages its members (with a yearly fee that is paid or still open) and its teams with their players. Members book courts for a time slot; two bookings for the same court must never overlap, and a member can only hold a few bookings at once. During club matches a referee enters the score point by point, and everyone else follows a live scoreboard in the browser that updates on its own. Once a day a background job finds members whose fee is overdue and writes reminder messages for them that the board can see. The board (admins) manages members, teams and courts; normal members only book and watch. Everything must survive a restart. We think it should be split into a few services: one for members and teams, one for court bookings, one for the live scores, plus the reminder job, behind one web front end.*

The large one of the three presentation showcases (small, medium, large), built on
2026-12-08 through the web UI, from an empty project to an approved deployment and one
maintenance change; four more changes followed on 2026-12-13. Every agent ran on `deepseek/deepseek-v4.1-flash`. The comparison of
the three is in [presentation-showcases.md](../../docs/presentation-showcases.md).

## What was done

| Phase | Result | Model time / wall-clock | Cost |
|---|---|---|---|
| P1 Requirements | 3 rounds of questions (16 in all), 2 conflict reviews (1 conflict, 4 overlaps), 27 requirements | 4:38 / 8:11 | $0.026 |
| P2–P3 Design | 14 use cases, 43 classes, 17 sequence diagrams, 7 components, 19 decisions, an API contract with 35 endpoints; 3 review rounds (10 → 2 → 2 → 0 findings) | 18:03 / 21:48 | $0.281 |
| P4 Code | 45 files, 3,078 lines; 2 chat rounds (a login shared by every visitor, no way to create the first admin, no browser page) | 5:57 / 9:54 | $0.072 |
| P5 Tests | 104 unit tests; 20 of 94 failed on the first run, the Bug Fixer resolved them in 4 runs; an injected bug (badminton cap `>=30` → `>30`) made 1 test fail, and the Bug Fixer fixed it | 14:56 / 26:23 | $0.060 |
| P6 Deployment | smoke test passed first time; 96 system tests, green after 5 rounds (7 → 66 → 76 → 89 → 96); Explorer: 8 of 14 use cases, 673 steps, 1 finding (a false positive) | ~33:00 / 1:03:48 | $0.166 |
| P7 C-001 (bug report) | admin pages (`/teams/new`, `/courts/new`, `/matches/new`, `/fees/schedule`, `/backup`) were open to visitors; a failing test first, then 2 Bug Fixer runs; then "Fix failing system tests" brought the system tests from 89 to 96 | ~10:00 / 49:03 | $0.111 |
| P7 C-002 (bug report, 2026-12-13, stopped) | the page lacked controls for routes that existed (matches, scoring, fees, backup); tests and `GET /` came in, but the page needed list endpoints the design didn't have | | |
| P7 C-003 (design change, 2026-12-13) | read-only `GET /api/courts`, `/api/teams`, `/api/matches` and the page controls; the API contract had to be written again (35 → 39 endpoints); 116 unit tests, 104 system tests | | |
| P7 C-004 (bug report, 2026-12-13, ended) | scoreboard display and HTML in names; the Bug Fixer changed nothing for a page-rendering bug, so it was ended and folded into C-005 | | |
| P7 C-005 (new requirement, 2026-12-13) | scoreboard shows 6:0 7:5, 40/Ad and the winner's name; server text shown as plain text; players picked by name; "My bookings" with Cancel (REQ-028); a match books its court (REQ-010-AC3); names instead of ids; confirmations. 126 unit tests, 109 system tests | ~42:00 (C-002 to C-005) | $0.446 (C-002 to C-005) |

C-001 was reported on the Deployment tab before *Start maintenance*, so `usage.md` books
it under deployment. $0.091 of its $0.111 went to one Architect call that failed with
"Can't reach the AI provider", and about 35 of its 49 minutes were spent waiting for that
failure to show.

## What worked

- The Bug Fixer classified every case correctly: a wrong test (a hard-coded year), wrong
  code (a password key in the member listing, a duplicated court), and C-001.
- The guards held: a bug-report change needed a failing test first, approve and accept
  were refused while a job ran, recorded passwords were masked.
- Mutation score 80%, the best of the three.
- Checked by hand on the running deployment after C-001: the admin pages answer 401 to a
  visitor and 200 to the admin; a second tennis team for the same player is refused; a
  tennis match takes points, undoes one, and ends by itself at 6-0 6-0, badminton at 21;
  a free court slot is booked, an overlap gets 409, a slot 20 days ahead or at 06:00 gets
  400 with a clear message; the public scoreboard shows the live match without login.
- In C-005 the Bug Fixer told code bugs from test bugs: it added escaping to the
  server-side score text (a code gap) and fixed a property test that played one tennis set
  and expected a finished match (a test bug).
- Checked in the browser after C-005: teams built by name, deuce as 40:40 then Ad:40,
  6:0 7:5 and 21:0 0:21 21:15 with the winner's name, `<b>`/`<i>` in names shown as text,
  the match's court refused to a member and to a second match, My bookings with Cancel
  (also after a reload), a confirmation after Make admin, Delete and Correct result.

## What failed, and why

- The first code draft kept the login in one module-level variable, so after one admin
  logged in every visitor was that admin. Structure, lint and load checks all passed. No
  requirement and no review round noticed that there was no way to create the first admin.
- The API contract has no page route, so the Developer served the page at `/login` instead
  of `/`.
- The system-test writer didn't get the deployment's settings and tried 306 guessed admin
  e-mail/password pairs (7 of 84 passed). Two lines in `tests/system/conftest.py`, edited
  by hand, raised that to 66.
- Asked to fix the failing system tests after C-001, the Test Engineer accepted 403 where
  the contract says 401, moved the "unknown member → 404" check to another endpoint, and
  dropped the "backup page offers restore" check. It listed these changes openly; I
  accepted them and noted it as a finding.
- The design says PostgreSQL (decision D-002), but the code stores JSON files. DevOps
  mentioned it; no check flagged it.
- Validation errors ended jobs instead of going back to the model (duplicate endpoint IDs
  in the API contract; a criterion "missing but not listed as deleted"): 4 jobs had to be
  run again.
- The bug-report guard ("a test must fail first") runs only the unit tests; the
  reproduction was a system test, so it needed a *Note for the agent*.
- The Explorer stopped after 8 of 14 use cases, and its one finding (`/api/scoreboard
  net::ERR_ABORTED`) is the scoreboard poll cut off by a page change.
- The scoreboard showed finished sets as "-:-" and no badminton games: the page read sets as
  `{HOME, AWAY}` objects while the API sent `[home, away]` pairs. 116 unit and 104 system
  tests passed, because none looked at what the page painted. The same was true of names
  put in as HTML, team players typed as 32-character ids, no list of own bookings, and a
  scheduled match that didn't book its court. We found all of these by using the page.
- In C-005 the Test Engineer first wrote two wrong unit tests and three system tests that
  expected the old score shape or a page at a route that only returns a JSON stub; the
  guard flagged one fix as "checks less" (two status checks moved into a helper), which we
  read and accepted.
- Fixed in C-003 to C-005 (listed as open in the first export): JSON strings inside JSON in
  the scoring answer, ids instead of team names, a raw court id in the booking form.
- Found by the code review of the export, after the browser check: seven bugs no test had
  looked for (old stored scores, the match's booking window, the tiebreak display, the missing
  own-bookings endpoint, players in the public team list, the scoreboard's file reads). Fixed
  by hand, see *Manual interventions*.
- Still in the app: an unauthenticated `GET /members` gets 403 where the contract says 401;
  reminders and backups run only at 02:00 and 03:00, so a demo shows no reminder and no
  backup; "Start" on a match gives no message of its own.

## Manual interventions

| Phase | What the developer had to do | Why |
|---|---|---|
| P6 | edited `tests/system/conftest.py` (2 lines) in the platform editor | the system tests guessed the admin login |
| P7 | removed `/admin/members` from `tests/test_page_guards.py` in the platform editor | the failing test for C-001 checked a route that doesn't exist |
| P4 | 2 chat rounds with the Developer | shared login, no first admin, no browser page |
| P1–P6 | ran 4 failed jobs again | a deletion guard, duplicate API contract IDs, a provider failure, a chat message during a job |
| P7 | wrote a *Note for the agent* on the failing-test step | the guard only looks at unit tests |
| P7 C-003 | ran "Write the API contract again" after accepting the design | a change step can't add endpoints to the contract |
| P7 C-004 | rejected the tests step and ended the change | the Bug Fixer proposed no change |
| P7 C-005 | accepted 2 coverage gaps (SC-19, SC-20) with a reason | their tests are system tests and run only after deployment |
| after the export | fixed 7 bugs from the code review of PR #24 by hand (Claude Code, not through Atelier), with 8 unit tests and 3 system tests | old scores crashed the scoreboard or lost sets on undo, a match was held to the members' 14 days, a tiebreak showed 15/30/40, `GET /api/bookings/mine` was missing, the public team list showed players, the scoreboard read every player per poll |

## Numbers

- Cost: $1.16, 896 model calls (see usage.md); the Test Engineer alone made 429 of them
- Time: 1 h 51 to an approved deployment, 3 h 02 all in; the models took 1 h 26
- 28 requirements, 14 use cases, 44 classes, 40 endpoints; 134 unit tests, 112 system tests; mutation score 80% (measured before C-002)
- The fixes after the code review were made by hand: `reports/` is from Atelier's last run before them (126 unit tests, 109 system tests). The 134 and 112 passed locally (Python 3.12, FastAPI 0.111.0, the system tests against the app started with uvicorn).
