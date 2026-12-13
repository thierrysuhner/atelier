# Requirements: small-tic-tac-toe

> A tic-tac-toe game that two people can play against each other on the same computer, in the browser. It should show whose turn it is, say who won or that it's a draw, and let them start a new game.

## REQ-001 — Local two-player board

*functional, must*

The system shall provide a browser tic-tac-toe board where two players on the same computer take turns by clicking or tapping an empty square.

**Acceptance criteria**

- **REQ-001-AC1**: Given a game in progress, when a player clicks an empty square, then that square shows the current player's symbol and, if the move does not end the game, the turn passes to the other player.
- **REQ-001-AC2**: Given an empty square, when a player taps it, then the move is registered exactly as a click would be.
- **REQ-001-AC3**: Given a new game, when it starts, then the board is empty and player 1 (X) moves first.

## REQ-002 — Fixed symbols, turn indicator and result indicator

*functional, must*

The system shall always assign X to player 1 and O to player 2, display whose turn it is as "X's turn" or "O's turn" while the game is in progress, and display the game result instead of a turn once the game has ended.

**Acceptance criteria**

- **REQ-002-AC1**: Given a fresh game, when the board is displayed, then the indicator reads "X's turn".
- **REQ-002-AC2**: Given X has just played a move that does not end the game, when the board updates, then the indicator reads "O's turn".
- **REQ-002-AC3**: Given any game in progress, when a player makes a move, then the placed symbol is X for player 1 and O for player 2.
- **REQ-002-AC4**: Given a move that ends the game, when the board updates, then the turn does not pass and the indicator shows the game result (winner or draw) instead of "X's turn"/"O's turn".

## REQ-003 — Win and draw detection with announcement

*functional, must*

The system shall detect when a player has three symbols in a row and announce the winner, or announce a draw when the board is full with no winner, ending the game at that move and keeping the board visible and the winning line (or draw) highlighted until a new game is started.

**Acceptance criteria**

- **REQ-003-AC1**: Given X occupies three squares in a row, when X places the third symbol, then the system announces X as the winner and highlights the winning line.
- **REQ-003-AC2**: Given the board becomes full with no three in a row, when the last move is made, then the system announces a draw and highlights it.
- **REQ-003-AC3**: Given a game has ended in a win or draw, when the player looks at the board, then the final board and the highlight remain visible until a new game is started.
- **REQ-003-AC4**: Given a move that completes three in a row or fills the board, when the move is made, then the game ends immediately on that move and no further turn is passed to the other player.

## REQ-004 — Ignore invalid moves

*functional, must*

The system shall ignore clicks or taps on already occupied squares and on any square after the game has ended.

**Acceptance criteria**

- **REQ-004-AC1**: Given a square already holding X or O, when a player clicks it, then the board does not change and the turn indicator does not change.
- **REQ-004-AC2**: Given a game that ended in a win or draw, when a player clicks any empty square, then no move is made and the result announcement stays unchanged.

## REQ-005 — Start a new game

*functional, must*

The system shall provide a "new game" control that is always available and clears the board, with player 1 (X) always starting.

**Acceptance criteria**

- **REQ-005-AC1**: Given a finished game, when the player activates "new game", then the board is empty and the indicator reads "X's turn".
- **REQ-005-AC2**: Given a game still in progress, when the player activates "new game", then the board is cleared immediately and the indicator reads "X's turn".
- **REQ-005-AC3**: Given a game in progress, when the player looks at the screen, then the "new game" control is available at all times.

## REQ-006 — No history or persistence

*functional, must*

The system shall not keep any per-game results, game history, or state between games or browser sessions, other than the running page-session score defined in REQ-008.

**Acceptance criteria**

- **REQ-006-AC1**: Given several finished games, when a new game is started, then no per-game results, history or scores from earlier games are shown; only the running score of REQ-008 is kept.
- **REQ-006-AC2**: Given a game in progress, when the browser page is reloaded, then the board comes up empty as a fresh game.

## REQ-007 — Runs locally in the browser

*non-functional, must*

The system shall run locally in a web browser with no specific browser or response-time requirements.

**Acceptance criteria**

- **REQ-007-AC1**: Given the game files on a local machine, when the page is opened in a browser, then the game is playable without a network connection to a server.

## REQ-008 — Running score for the page session

*functional, must*

The system shall display, while the page is open, how many games X has won, how many games O has won, and how many games ended in a draw; the "new game" control shall keep the score and reloading the page shall reset it to 0 wins for X, 0 wins for O and 0 draws.

**Acceptance criteria**

- **REQ-008-AC1**: Given a freshly loaded page, when the board is displayed, then the score shows 0 wins for X, 0 wins for O and 0 draws.
- **REQ-008-AC2**: Given a game in progress, when a move ends the game with X as the winner, then the X win count increases by exactly one and the O win count and the draw count are unchanged.
- **REQ-008-AC3**: Given a game in progress, when a move ends the game with O as the winner, then the O win count increases by exactly one and the X win count and the draw count are unchanged.
- **REQ-008-AC4**: Given a game in progress, when a move fills the board with no winner, then the draw count increases by exactly one and both win counts are unchanged.

## Open questions

- **Q-001** (answered): Should the game keep any history or score between games or sessions? → No history at all — each new game starts fresh
- **Q-002** (answered): What exactly should 'start a new game' do? → Just clear the board; the same player always starts
- **Q-003** (answered): How do the two players make their moves? → Click (or tap) an empty square on the board
- **Q-004** (answered): What should happen when someone tries to play a square that is already taken, or after the game has ended? → Nothing happens; taken squares and finished games ignore further clicks
- **Q-005** (answered): Which browsers and devices must be supported, and is there a requirement for how fast the game responds? → No specific browser or speed requirement — it just has to work locally
- **Q-006** (answered): How are the two players distinguished on screen? → Fixed symbols: player 1 is X, player 2 is O; the indicator says 'X's turn' / 'O's turn'
- **Q-007** (answered): After a win or a draw, what stays on screen until a new game is started? → The board stays visible and the winning line (or draw) is highlighted
- **Q-008** (answered): Can a new game be started while a game is still in progress? → Yes, 'new game' is always available and clears the board mid-game
