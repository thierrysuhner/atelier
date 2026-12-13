// @vitest-environment node
// These tests use the REAL GameView over a DOM stand-in (see fake-dom.ts), not a
// recording fake view: they check what render() actually writes to the page.
import './fake-dom.ts';
import { test, expect } from 'vitest';
import { Cell } from '../src/cell.ts';
import { GameController } from '../src/game-controller.ts';
import { GameView } from '../src/game-view.ts';
import { Score } from '../src/score.ts';
import { domLog, makeRoot, resetDomLog, writeSignature, writtenText, currentText, pageSnapshot, domDocument } from './fake-dom.ts';
import { X_TURN, O_TURN } from './helpers.ts';

const X_WINS_TOP_ROW = [0, 3, 1, 4, 2];
const DRAW_MOVES = [0, 1, 2, 4, 3, 5, 7, 6, 8];

function newController(): GameController {
  const root = makeRoot();
  return new GameController(new GameView(root as unknown as HTMLElement));
}

/** Plays the moves, then hands back only what the LAST move's render wrote. */
function playAndCaptureLastRender(moves: readonly number[]): string {
  const controller = newController();
  for (const index of moves.slice(0, -1)) {
    controller.handleSquareClick(index);
  }
  resetDomLog();
  controller.handleSquareClick(moves[moves.length - 1]);
  return writtenText();
}

function cellsOf(symbols: readonly string[]): Cell[] {
  return symbols.map((symbol) => new Cell(symbol));
}

/** The text of the element that shows whose turn it is / the result. */
function indicatorTextOnPage(): string {
  const node = domDocument.body
    .descendants()
    .find((candidate) => candidate.classList.contains('indicator'));
  if (!node) throw new Error('the page shows no element with class "indicator"');
  return node.textContent.trim();
}

/** The counts the page shows for the running score, in the order written. */
function scoreNumbersOnPage(): number[] {
  return currentText()
    .split('\n')
    .filter((line) => /wins?\b|draws?\b/i.test(line) && /\d/.test(line) && !/turn/i.test(line))
    .flatMap((line) => (line.match(/\d+/g) ?? []).map(Number));
}

/** What the real view writes for a given board / indicator / highlight. */
function renderSignature(
  symbols: readonly string[],
  indicator: string,
  highlight: readonly number[],
): string[] {
  resetDomLog();
  const view = new GameView(makeRoot() as unknown as HTMLElement);
  view.render(cellsOf(symbols), indicator, [...highlight], new Score());
  return writeSignature();
}

// ---------------------------------------------------------------- REQ-002-AC1

test('test_uc01_fresh_board_dom_shows_x_turn', () => {
  // Verifies: REQ-002-AC1, SC-04
  resetDomLog();
  newController();

  // The indicator on the page is exactly "X's turn" ...
  expect(writtenText()).toContain(X_TURN);
  // ... and not the other player's turn.
  expect(writtenText()).not.toContain(O_TURN);
});

test('test_uc01_rendered_indicator_matches_the_given_turn_text', () => {
  // Verifies: REQ-002-AC1
  // render() must actually write the indicator it is handed: the same empty
  // board with "X's turn" and with "O's turn" cannot produce the same page.
  const emptyBoard = ['', '', '', '', '', '', '', '', ''];

  const xTurn = renderSignature(emptyBoard, X_TURN, []);
  const oTurn = renderSignature(emptyBoard, O_TURN, []);

  expect(xTurn).not.toEqual(oTurn);
  expect(writtenText()).toContain(O_TURN);
});

// ---------------------------------------------------------------- REQ-002-AC2

test('test_uc01_dom_indicator_reads_o_turn_after_a_non_ending_move', () => {
  // Verifies: REQ-002-AC2
  const text = playAndCaptureLastRender([4]);

  expect(text).toContain(O_TURN);
  expect(text).not.toContain(X_TURN);
  // The placed symbol is on the board.
  expect(text).toContain('X');
});

// ---------------------------------------------------------------- REQ-003-AC1

test('test_uc02_dom_announces_winner_and_marks_the_winning_line', () => {
  // Verifies: REQ-003-AC1
  const text = playAndCaptureLastRender(X_WINS_TOP_ROW);

  // The result is announced instead of a turn ...
  expect(text).not.toContain(X_TURN);
  expect(text).not.toContain(O_TURN);
  expect(text.toLowerCase()).toContain('win');
  // ... the winning player is named ...
  expect(text.toLowerCase()).toContain('x');
  // ... and the final board stays on the page.
  expect(text).toContain('X');
  expect(text).toContain('O');

  // The winning line is highlighted: render() must use the highlight it gets,
  // so the same board with and without a winning line cannot look the same.
  const board = ['X', 'X', 'X', 'O', 'O', '', '', '', ''];
  expect(renderSignature(board, 'X wins', [0, 1, 2])).not.toEqual(
    renderSignature(board, 'X wins', []),
  );
});

// ---------------------------------------------------------------- REQ-003-AC2

test('test_uc02_dom_announces_a_draw_and_highlights_the_board', () => {
  // Verifies: REQ-003-AC2
  const text = playAndCaptureLastRender(DRAW_MOVES);

  expect(text.toLowerCase()).toContain('draw');
  expect(text).not.toContain(X_TURN);
  expect(text).not.toContain(O_TURN);

  // The draw highlight (the whole board) is rendered, so a highlighted full
  // board cannot look like an unhighlighted one.
  const fullBoard = ['X', 'O', 'X', 'X', 'O', 'O', 'O', 'X', 'X'];
  expect(renderSignature(fullBoard, 'Draw', [0, 1, 2, 3, 4, 5, 6, 7, 8])).not.toEqual(
    renderSignature(fullBoard, 'Draw', []),
  );
});

// ---------------------------------------------------------------- REQ-003-AC3

test('test_uc02_dom_final_board_and_highlight_stay_until_new_game', () => {
  // Verifies: REQ-003-AC3
  resetDomLog();
  const controller = newController();
  for (const index of X_WINS_TOP_ROW) {
    controller.handleSquareClick(index);
  }

  const finishedPage = pageSnapshot();
  expect(currentText().toLowerCase()).toContain('win');
  expect(currentText()).toContain('X');
  expect(currentText()).toContain('O');

  // Looking at the board again, and clicking empty squares afterwards, does not
  // change what is on the page: the final board, the highlight and the result
  // announcement all stay.
  controller.handleSquareClick(8);
  expect(pageSnapshot()).toEqual(finishedPage);
  controller.handleSquareClick(7);
  expect(pageSnapshot()).toEqual(finishedPage);
  expect(currentText().toLowerCase()).toContain('win');
  expect(currentText()).not.toContain(X_TURN);

  // Only starting a new game clears it.
  controller.handleNewGame();
  expect(pageSnapshot()).not.toEqual(finishedPage);
  expect(indicatorTextOnPage()).toBe(X_TURN);
  expect(indicatorTextOnPage().toLowerCase()).not.toMatch(/win|won|draw/);
});

test('test_uc02_dom_draw_stays_until_new_game', () => {
  // Verifies: REQ-003-AC3
  resetDomLog();
  const controller = newController();
  for (const index of DRAW_MOVES) {
    controller.handleSquareClick(index);
  }

  const finishedPage = pageSnapshot();
  expect(currentText().toLowerCase()).toContain('draw');

  controller.handleSquareClick(4);
  expect(pageSnapshot()).toEqual(finishedPage);
  expect(currentText().toLowerCase()).toContain('draw');
  expect(currentText()).not.toContain(X_TURN);

  controller.handleNewGame();
  expect(pageSnapshot()).not.toEqual(finishedPage);
  expect(indicatorTextOnPage()).toBe(X_TURN);
  expect(indicatorTextOnPage().toLowerCase()).not.toMatch(/win|won|draw/);
});

// ------------------------------------------------- REQ-008 (score on the page)

test('test_uc02_dom_shows_the_running_score', () => {
  // Verifies: REQ-008-AC1, REQ-008-AC2
  resetDomLog();
  const controller = newController();

  // A freshly loaded page shows 0 for X wins, O wins and draws.
  const freshNumbers = scoreNumbersOnPage();
  expect(freshNumbers.length).toBeGreaterThanOrEqual(3);
  expect(freshNumbers.every((number) => number === 0)).toBe(true);

  // After an X win the page shows one win, and no draw.
  for (const index of X_WINS_TOP_ROW) {
    controller.handleSquareClick(index);
  }
  const afterWinNumbers = scoreNumbersOnPage();
  expect(afterWinNumbers.filter((number) => number === 1)).toHaveLength(1);
  expect(afterWinNumbers.filter((number) => number === 0)).toHaveLength(2);
});

test('test_uc02_dom_keeps_the_score_on_the_page_after_a_new_game', () => {
  // Verifies: REQ-008, REQ-006-AC1, SC-03
  resetDomLog();
  const controller = newController();

  for (const index of X_WINS_TOP_ROW) {
    controller.handleSquareClick(index);
  }
  controller.handleNewGame();

  // The board is cleared and X starts ...
  expect(indicatorTextOnPage()).toBe(X_TURN);
  expect(indicatorTextOnPage().toLowerCase()).not.toMatch(/win|won|draw/);
  // ... while the win of the previous game is still shown in the score.
  const numbers = scoreNumbersOnPage();
  expect(numbers.filter((number) => number === 1)).toHaveLength(1);
  expect(numbers.filter((number) => number === 0)).toHaveLength(2);
});

// keeps the imported log used even if a test above is skipped
test('test_uc01_dom_log_records_every_render', () => {
  // Verifies: REQ-002-AC1
  resetDomLog();
  newController();
  expect(domLog.length).toBeGreaterThan(0);
});
