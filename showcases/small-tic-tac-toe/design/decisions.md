# Design decisions

## D-001 — Language and framework

**Chosen:** TypeScript with the plain DOM API, no UI framework and no server

**Alternatives:** plain JavaScript with DOM API; React/Vue single-page app; server-rendered app

**Why:** REQ-007 demands a page that runs locally in the browser with no server; a framework would add tooling the requirements do not ask for. TypeScript makes the Cell/PlayerSymbol/GameStatus enums and the method contracts directly expressible.

**Affects:** tech_stack, class:GameController, class:GameView

## D-002 — Where game state lives

**Chosen:** Entirely in memory in the Game object, one instance per page load

**Alternatives:** localStorage; sessionStorage; cookie

**Why:** REQ-006 forbids any history or state between games or browser sessions, and REQ-006-AC2 requires an empty board after a reload; in-memory state gives both for free.

**Affects:** class:Game, REQ-006

## D-003 — Splitting model, rules and UI

**Chosen:** Game (state + turn + highlight), WinChecker (win/draw rule), Score (running page-session counts), GameController (input + indicator text + score updates), GameView (DOM rendering) as separate classes

**Alternatives:** one class handling state, rules, score and DOM; rules inside Game

**Why:** Win/draw detection is the only non-trivial rule (REQ-003) and is needed exactly once per move, so it stays a pure function on the board; keeping input handling and rendering apart lets the click and tap path (REQ-001-AC2) share one handler; the score is a page-session concern, not a game concern, so it gets its own small class.

**Affects:** class:Game, class:WinChecker, class:Score, class:GameController, class:GameView

## D-004 — Invalid moves

**Chosen:** Ignored moves are not thrown as errors: playMove returns MoveResult with ignored = true and the controller skips re-rendering

**Alternatives:** throw an exception; fail silently with void return

**Why:** REQ-004 wants clicks on occupied squares or on a finished game to leave the board and indicator unchanged — a normal outcome, not an exceptional one; the flag lets the controller keep the result announcement and the score intact. Because those situations are a defined outcome, they are listed only in the errors clause of playMove, not as preconditions.

**Affects:** class:Game, class:MoveResult, class:GameController

## D-005 — Click vs tap

**Chosen:** A single binding that listens for both the click event and touch input and calls the same handler(index)

**Alternatives:** separate mobile-only handler; pointer events only

**Why:** REQ-001-AC2 requires a tap to register exactly as a click; one shared handler guarantees that behaviour cannot diverge. The controller binds all nine squares during construction (SC-04).

**Affects:** class:GameView, method:GameView.bindSquareClick, class:GameController

## D-006 — How the controller and the view get their data

**Chosen:** The controller reads everything from the Game through accessors: getCells() for the board, getCurrentPlayer() for the turn, getStatus() for the end state and getHighlight() for the highlight; Game stores the highlight derived from WinChecker.evaluate (three indices on WIN, all nine indices on DRAW, empty otherwise)

**Alternatives:** MoveResult carries the cells and the highlight and the controller renders only from it; GameView reads the Game directly

**Why:** Reviewer findings F-1 and F-2 of the first review: the highlight needs one explicit source that survives the call and can also express a draw; a single getHighlight() returns the winning line on a win and the whole board on a draw, so REQ-003-AC1 and REQ-003-AC2 are both renderable, and SC-01 and SC-02 use the identical accessor sequence (playMove, getCells, getCurrentPlayer, getStatus, getHighlight, render) so one code path satisfies both.

**Affects:** class:GameController, class:Game, method:Game.getCells, method:Game.getCurrentPlayer, method:Game.getStatus, method:Game.getHighlight, class:MoveResult, SC-01, SC-02

## D-008 — Deployment

**Chosen:** Both components run in the single local browser node

**Alternatives:** static file server; web server + backend

**Why:** REQ-007-AC1 says the page must be playable from local files without a network connection to a server.

**Affects:** deployment_node:Local Browser, component:Core, component:Web

## D-009 — Where the running score lives (change C-001)

**Chosen:** A separate Score object owned by GameController, created once per page load and never reset or recreated by 'new game'; Game stays score-free and is recreated on reset

**Alternatives:** counters as fields of Game; score kept in the GameController as three plain numbers; score persisted in localStorage

**Why:** REQ-008 requires the score to survive a 'new game' (handleNewGame only calls Game.reset()) but to start at 0 on a page reload (constructor creates a new Score, nothing is read from storage). Keeping it out of Game means Game.reset() cannot wipe it, and keeping it out of the view means the view only renders what it is given. Persisting it would contradict REQ-006 and the reset-on-reload rule of REQ-008.

**Affects:** class:Score, class:GameController, class:Game, method:GameController.handleNewGame, REQ-008

## D-010 — Type of the finished result passed to Score.record

**Chosen:** A dedicated GameResult enum (X_WIN, O_WIN, DRAW); the controller derives it from game.getStatus() and, on a WIN, from game.getCurrentPlayer(), which stays on the winner

**Alternatives:** pass GameStatus plus the winner symbol as two parameters; reuse WinResult from WinChecker; pass the whole Game to Score

**Why:** GameStatus alone cannot say who won, and WinResult is not exposed by Game and must not change (Game and WinChecker stay untouched per the change request). One enum keeps Score.record a single-parameter method with exactly one counter changing per call, as requested.

**Affects:** class:Score, method:Score.record, class:GameResult, method:GameController.handleSquareClick

## D-011 — Score recording happens exactly once

**Chosen:** The controller records the score only for a move that is not ignored and whose resulting status is WIN or DRAW; every later click on a finished game is ignored by Game and therefore never reaches Score.record

**Alternatives:** record in Game.playMove; record on every render; record in handleNewGame when the finished game is replaced

**Why:** REQ-008-AC2..AC4 want exactly one counter increased by exactly one per finished game; the existing ignore rule (REQ-004) already blocks further moves after the game ended, so the controller-side call is safe and needs no extra 'already counted' flag.

**Affects:** class:GameController, method:GameController.handleSquareClick, class:Score, SC-02

## D-012 — Acceptance criteria cited for the score (review findings F-1..F-3)

**Chosen:** The score contracts cite only the acceptance criteria that exist in REQ-008 (AC1 for the zero start and the three displayed counts, AC2/AC3/AC4 for the increments); 'new game keeps the score' is expressed as a post-condition of handleNewGame together with REQ-006-AC1, which keeps only the running score

**Alternatives:** invent new AC IDs REQ-008-AC5..AC7 as the change request did; cite only REQ-008 as a whole without ACs

**Why:** REQ-008 has exactly four acceptance criteria; citing AC5/AC6/AC7 made the design inconsistent (review findings F-1, F-2, F-3). The behaviour the developer asked for is unchanged — only the identifiers were corrected, because the code agent must be able to trace every rule to a real criterion.

**Affects:** class:Score, method:Score.Score, method:Score.record, method:Score.getXWins, method:Score.getOWins, method:Score.getDraws, method:GameController.GameController, method:GameController.handleNewGame, method:GameView.render, REQ-008
