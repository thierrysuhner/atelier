import { test, expect } from 'vitest';
import { Game } from '../src/game.ts';
import { GameController } from '../src/game-controller.ts';
import type { GameView } from '../src/game-view.ts';
import {
  FakeView,
  cellSymbols,
  playerText,
  sortedIndices,
  valueText,
  playAll,
  X_TURN,
  O_TURN,
} from './helpers.ts';

/** X plays 0, 1 and 2 while O answers on 3 and 4: X wins on the top row. */
const X_WINS_TOP_ROW = [0, 3, 1, 4, 2];

/** A full board with no three in a row: draw on the last move (square 8). */
const DRAW_MOVES = [0, 1, 2, 4, 3, 5, 7, 6, 8];

function controller(view: FakeView): GameController {
  return new GameController(view as unknown as GameView);
}

function isTurnText(text: string): boolean {
  return text === X_TURN || text === O_TURN;
}

// ---------------------------------------------------------------- REQ-003-AC1

test('test_uc02_x_wins_line_is_announced_and_highlighted', () => {
  // Verifies: REQ-003-AC1, SC-02
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);

  expect(view.last.cells).toEqual(['X', 'X', 'X', 'O', 'O', '', '', '', '']);
  expect(view.last.highlight).toEqual([0, 1, 2]);
  expect(view.last.indicator).not.toBe(X_TURN);
  expect(view.last.indicator).not.toBe(O_TURN);
  expect(view.last.indicator.toUpperCase()).toContain('X');
});

test('test_uc02_game_reports_ended_state_and_winning_line', () => {
  // Verifies: REQ-003-AC1
  const freshStatus = valueText(new Game().getStatus());
  const game = new Game();

  for (const index of X_WINS_TOP_ROW) {
    game.playMove(index);
  }

  expect(sortedIndices(game.getHighlight())).toEqual([0, 1, 2]);
  expect(valueText(game.getStatus())).not.toBe(freshStatus);
  expect(cellSymbols(game.getCells())).toEqual(['X', 'X', 'X', 'O', 'O', '', '', '', '']);
});

// ---------------------------------------------------------------- REQ-003-AC2

test('test_uc02_full_board_without_a_line_announces_a_draw', () => {
  // Verifies: REQ-003-AC2
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, DRAW_MOVES);

  expect(view.last.cells.every((symbol) => symbol !== '')).toBe(true);
  expect(view.last.indicator.toLowerCase()).toContain('draw');
  expect(isTurnText(view.last.indicator)).toBe(false);
});

test('test_uc02_draw_highlights_the_whole_board', () => {
  // Verifies: REQ-003-AC2
  const game = new Game();

  for (const index of DRAW_MOVES) {
    game.playMove(index);
  }

  expect(sortedIndices(game.getHighlight())).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8]);
});

// ---------------------------------------------------------------- REQ-003-AC4

test('test_uc02_winning_move_ends_game_immediately', () => {
  // Verifies: REQ-003-AC4
  const game = new Game();
  for (const index of X_WINS_TOP_ROW.slice(0, 4)) {
    game.playMove(index);
  }

  const winningMove = game.playMove(X_WINS_TOP_ROW[4]);
  expect(winningMove.ignored).toBe(false);
  expect(playerText(game.getCurrentPlayer())).toBe('X');
  expect(playerText(winningMove.currentPlayer)).toBe('X');

  const afterWin = cellSymbols(game.getCells());
  const statusAfterWin = valueText(game.getStatus());
  const highlightAfterWin = sortedIndices(game.getHighlight());

  const extraMove = game.playMove(8);

  expect(extraMove.ignored).toBe(true);
  expect(cellSymbols(game.getCells())).toEqual(afterWin);
  expect(valueText(game.getStatus())).toBe(statusAfterWin);
  expect(sortedIndices(game.getHighlight())).toEqual(highlightAfterWin);
  expect(playerText(game.getCurrentPlayer())).toBe('X');
});

test('test_uc02_drawing_move_ends_game_immediately', () => {
  // Verifies: REQ-003-AC4
  const game = new Game();
  for (const index of DRAW_MOVES.slice(0, 8)) {
    game.playMove(index);
  }

  const drawingMove = game.playMove(DRAW_MOVES[8]);
  expect(drawingMove.ignored).toBe(false);
  expect(playerText(drawingMove.currentPlayer)).toBe('X');

  const afterDraw = cellSymbols(game.getCells());
  const extraMove = game.playMove(0);

  expect(extraMove.ignored).toBe(true);
  expect(cellSymbols(game.getCells())).toEqual(afterDraw);
  expect(sortedIndices(game.getHighlight())).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8]);
});

// ---------------------------------------------------------------- REQ-002-AC4

test('test_uc02_result_replaces_turn_indicator_and_turn_does_not_pass', () => {
  // Verifies: REQ-002-AC4
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);

  expect(isTurnText(view.last.indicator)).toBe(false);
  expect(view.last.indicator.trim().length).toBeGreaterThan(0);

  const game = new Game();
  for (const index of X_WINS_TOP_ROW) {
    game.playMove(index);
  }
  expect(playerText(game.getCurrentPlayer())).toBe('X');
});

// ---------------------------------------------------------------- REQ-003-AC3

test('test_uc02_final_board_and_highlight_stay_until_new_game', () => {
  // Verifies: REQ-003-AC3
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  const afterWin = view.last;

  gameController.handleSquareClick(8);
  expect(view.last.cells).toEqual(afterWin.cells);
  expect(view.last.highlight).toEqual(afterWin.highlight);
  expect(view.last.indicator).toBe(afterWin.indicator);

  gameController.handleSquareClick(7);
  expect(view.last.cells).toEqual(afterWin.cells);
  expect(view.last.highlight).toEqual(afterWin.highlight);
  expect(view.last.indicator).toBe(afterWin.indicator);
  expect(view.last.cells[7]).toBe('');
  expect(view.last.cells[8]).toBe('');
});

// ---------------------------------------------------------------- REQ-004-AC2

test('test_uc01_clicks_after_a_win_make_no_move', () => {
  // Verifies: REQ-004-AC2
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  const resultAnnouncement = view.last.indicator;
  const finalCells = view.last.cells;

  gameController.handleSquareClick(5);

  expect(view.last.cells).toEqual(finalCells);
  expect(view.last.indicator).toBe(resultAnnouncement);
  expect(view.last.highlight).toEqual([0, 1, 2]);
});

test('test_uc01_clicks_after_a_draw_make_no_move', () => {
  // Verifies: REQ-004-AC2
  const game = new Game();
  for (const index of DRAW_MOVES) {
    game.playMove(index);
  }
  const statusAfterDraw = valueText(game.getStatus());

  const result = game.playMove(4);

  expect(result.ignored).toBe(true);
  expect(cellSymbols(game.getCells()).every((symbol) => symbol !== '')).toBe(true);
  expect(valueText(game.getStatus())).toBe(statusAfterDraw);
});
