# Changelog: small-tic-tac-toe

Changes after the design was approved (change plans), newest first.

## C-001 — Add a running score (X wins / O wins / draws) that lives as long as the page …

*2026-12-08 · new requirement*

**Request:** New requirement: the players want a running score. Show how many games X has won, O has won, and how many were draws, for as long as the page is open. "New game" keeps the score; reloading the page resets it to 0-0-0.

| Artefact | What happened | Commits |
|---|---|---|
| requirements | updated: REQ-008 added, REQ-008-AC1 added, REQ-008-AC2 added, REQ-008-AC3 added, REQ-008-AC4 added, REQ-006 changed and 1 more | bc54bb6 |
| design | updated: use case UC-02 changed: requirement_ids, description, use case UC-03 changed: requirement_ids, description, use case UC-04 changed: description, method Game.playMove changed: contract changed, method Game.reset changed: contract changed, method Game.getCurrentPlayer changed: description changed and 23 more | a1ade82 |
| code | updated: package.json changed, src/game-controller.ts changed, src/game-result.ts added, src/game-view.ts changed, src/index.html changed, src/score.ts added | 6f9d8f0 |
| tests | updated: tests/browser/test_browser_uc02_score.py added, tests/dom-render.test.ts changed, tests/helpers.ts changed, tests/newgame.test.ts changed, tests/score.test.ts added | be65eef |
| deployment | not affected, approved again |  |

**Tests:** 65 passed, 0 failed.
**Smoke test:** It builds, starts, and works.

## Full history

Newest first. Approvals are marked.

- `3252e70` 2026-12-08 10:43 · Change summary: C-001 — Add a running score (X wins / O wins / draws) that lives as long as the page …
- `be65eef` 2026-12-08 10:42 · Change C-001, step 4: the tests (Test Engineer) — **approved deployment, approved tests**
- `6f9d8f0` 2026-12-08 10:37 · Change C-001, step 3: the code (Developer) — **approved code**
- `a1ade82` 2026-12-08 10:35 · Change C-001, step 2: the design (Architect) — **approved design**
- `bc54bb6` 2026-12-08 10:28 · Change C-001, step 1: the requirements (Requirements Analyst) — **approved requirements**
- `e73bf6f` 2026-12-08 10:21 · Accept: System tests: browser tests for every use case — **approved deployment, approved tests**
- `0c7e2de` 2026-12-08 10:18 · First draft of the deployment
- `46e087e` 2026-12-08 10:16 · Accept: Tests: a test that catches M-25 (GameView.render) — **approved tests**
- `c0470b8` 2026-12-08 10:10 · Fix test_uc01_click_empty_square_places_symbol_and_passes_turn
- `f8b3f66` 2026-12-08 10:09 · Injected bug: Wrong quantifier: the draw check uses some() instead of…
- `17c6dec` 2026-12-08 10:08 · First draft of the tests
- `3969ce4` 2026-12-08 10:05 · Accept: Code: Developer, please change the code in src/: it is a code… — **approved code**
- `b702e1b` 2026-12-08 10:02 · First draft of the code
- `99b9942` 2026-12-08 09:59 · Accept: Design change: Fixed F-1 and F-2: Game now stores the highlight (winning… — **approved design**
- `729091f` 2026-12-08 09:53 · Design decisions
- `751d26e` 2026-12-08 09:53 · First draft of the design
- `cf940fd` 2026-12-08 09:51 · Accept: Requirements change: Resolved: a move that ends the game (win or draw) no longer… — **approved requirements**
- `d251140` 2026-12-08 09:50 · First draft of the requirements
- `0ed1d69` 2026-12-08 09:50 · Developer's answers
- `b83f1d3` 2026-12-08 09:50 · Clarifying questions, round 2
- `90e163a` 2026-12-08 09:50 · Developer's answers
- `764f280` 2026-12-08 09:48 · Clarifying questions, round 1
- `a3cdd15` 2026-12-08 09:48 · Create project
