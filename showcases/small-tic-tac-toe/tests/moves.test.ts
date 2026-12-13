import { test, expect } from 'vitest';
import { Game } from '../src/game.ts';
import { GameController } from '../src/game-controller.ts';
import type { GameView } from '../src/game-view.ts';
import {
  FakeView,
  cellSymbols,
  playerText,
  sortedIndices,
  X_TURN,
  O_TURN,
} from './helpers.ts';

function controller(view: FakeView): GameController {
  return new GameController(view as unknown as GameView);
}

// ---------------------------------------------------------------- REQ-001-AC3

test('test_uc01_new_game_starts_with_empty_board_and_x', () => {
  // Verifies: REQ-001-AC3
  const game = new Game();

  const cells = cellSymbols(game.getCells());
  expect(cells).toHaveLength(9);
  expect(cells.every((symbol) => symbol === '')).toBe(true);
  expect(playerText(game.getCurrentPlayer())).toBe('X');
});

test('test_uc01_fresh_board_shows_x_turn', () => {
  // Verifies: REQ-001-AC3, REQ-002-AC1, SC-04
  const view = new FakeView();
  controller(view);

  expect(view.renders.length).toBeGreaterThan(0);
  expect(view.last.cells).toEqual(['', '', '', '', '', '', '', '', '']);
  expect(view.last.indicator).toBe(X_TURN);
});

// ---------------------------------------------------------------- REQ-001-AC1

test('test_uc01_click_empty_square_places_symbol_and_passes_turn', () => {
  // Verifies: REQ-001-AC1, SC-01
  const view = new FakeView();
  const gameController = controller(view);

  gameController.handleSquareClick(4);

  expect(view.last.cells[4]).toBe('X');
  expect(view.last.cells.filter((symbol) => symbol !== '')).toHaveLength(1);
  expect(view.last.indicator).toBe(O_TURN);
});

test('test_uc01_play_move_updates_cells_and_current_player', () => {
  // Verifies: REQ-001-AC1
  const game = new Game();

  const result = game.playMove(4);

  expect(result.ignored).toBe(false);
  expect(cellSymbols(game.getCells())[4]).toBe('X');
  expect(playerText(game.getCurrentPlayer())).toBe('O');
  expect(playerText(result.currentPlayer)).toBe('O');
});

// ---------------------------------------------------------------- REQ-001-AC2

test('test_uc01_tap_registers_move_exactly_as_a_click', () => {
  // Verifies: REQ-001-AC2
  const clickedView = new FakeView();
  controller(clickedView).handleSquareClick(4);

  const tappedView = new FakeView();
  controller(tappedView);
  tappedView.tap(4);

  expect(tappedView.last.cells).toEqual(clickedView.last.cells);
  expect(tappedView.last.cells[4]).toBe('X');
  expect(tappedView.last.indicator).toBe(clickedView.last.indicator);
  expect(tappedView.last.indicator).toBe(O_TURN);
});

test('test_uc01_tap_on_occupied_square_is_registered_like_a_click_on_it', () => {
  // Verifies: REQ-001-AC2, REQ-004-AC1
  const view = new FakeView();
  const gameController = controller(view);

  gameController.handleSquareClick(0);
  view.tap(0);

  expect(view.last.cells).toEqual(['X', '', '', '', '', '', '', '', '']);
  expect(view.last.indicator).toBe(O_TURN);
});

// ---------------------------------------------------------------- REQ-002-AC2

test('test_uc01_turn_indicator_switches_after_a_non_ending_move', () => {
  // Verifies: REQ-002-AC2
  const view = new FakeView();
  const gameController = controller(view);

  expect(view.last.indicator).toBe(X_TURN);
  gameController.handleSquareClick(0);

  expect(view.last.indicator).toBe(O_TURN);
  expect(view.last.indicator).not.toBe(X_TURN);
});

// ---------------------------------------------------------------- REQ-002-AC3

test('test_uc01_player_one_is_x_and_player_two_is_o', () => {
  // Verifies: REQ-002-AC3
  const view = new FakeView();
  const gameController = controller(view);

  gameController.handleSquareClick(0);
  expect(view.last.cells[0]).toBe('X');

  gameController.handleSquareClick(1);
  expect(view.last.cells[1]).toBe('O');

  gameController.handleSquareClick(3);
  expect(view.last.cells[3]).toBe('X');

  gameController.handleSquareClick(4);
  expect(view.last.cells[4]).toBe('O');

  expect(view.last.cells).toEqual(['X', 'O', '', 'X', 'O', '', '', '', '']);
});

// ---------------------------------------------------------------- REQ-004-AC1

test('test_uc01_click_on_occupied_square_changes_nothing', () => {
  // Verifies: REQ-004-AC1
  const view = new FakeView();
  const gameController = controller(view);

  gameController.handleSquareClick(0);
  const afterFirstMove = view.last;

  gameController.handleSquareClick(0);

  expect(view.last.cells).toEqual(afterFirstMove.cells);
  expect(view.last.indicator).toBe(afterFirstMove.indicator);
  expect(view.last.indicator).toBe(O_TURN);
  expect(view.last.highlight).toEqual([]);
});

test('test_uc01_play_move_on_occupied_square_is_ignored', () => {
  // Verifies: REQ-004-AC1
  const game = new Game();

  game.playMove(0);
  const result = game.playMove(0);

  expect(result.ignored).toBe(true);
  expect(cellSymbols(game.getCells())).toEqual(['X', '', '', '', '', '', '', '', '']);
  expect(playerText(game.getCurrentPlayer())).toBe('O');
  expect(playerText(result.currentPlayer)).toBe('O');
  expect(sortedIndices(result.highlight)).toEqual([]);
});
