import { test, expect } from 'vitest';
import fc from 'fast-check';
import { GameController } from '../src/game-controller.ts';
import type { GameView } from '../src/game-view.ts';
import { FakeView, cellSymbols, X_TURN, O_TURN } from './helpers.ts';

const EMPTY_BOARD = ['', '', '', '', '', '', '', '', ''];

function controller(view: FakeView): GameController {
  return new GameController(view as unknown as GameView);
}

const anySquare = fc.integer({ min: 0, max: 8 });
const anyMoveSequence = fc.array(anySquare, { maxLength: 9 });
const OPTIONS = { seed: 42, numRuns: 100 };

// ---------------------------------------------------------------- REQ-001-AC2

test('test_uc01_every_square_registers_a_tap_exactly_as_a_click', () => {
  // Verifies: REQ-001-AC2
  fc.assert(
    fc.property(anySquare, (index) => {
      // The controller must wire up a handler for each of the nine squares, and
      // a tap must go through the same path as a click.
      const clickedView = new FakeView();
      const clickedController = controller(clickedView);
      expect(clickedView.hasSquareHandler(index)).toBe(true);
      clickedController.handleSquareClick(index);

      const tappedView = new FakeView();
      controller(tappedView);
      expect(tappedView.hasSquareHandler(index)).toBe(true);
      tappedView.tap(index);

      expect(tappedView.last.cells).toEqual(clickedView.last.cells);
      expect(tappedView.last.cells[index]).toBe('X');
      expect(tappedView.last.indicator).toBe(clickedView.last.indicator);
      expect(tappedView.last.indicator).toBe(O_TURN);
      expect(tappedView.renders.length).toBe(clickedView.renders.length);
    }),
    OPTIONS,
  );
});

test('test_uc01_all_nine_squares_are_bound_for_click_and_tap', () => {
  // Verifies: REQ-001-AC2
  const view = new FakeView();
  controller(view);

  for (const index of [0, 1, 2, 3, 4, 5, 6, 7, 8]) {
    expect(view.hasSquareHandler(index)).toBe(true);
  }

  for (const index of [0, 1, 2, 3, 4, 5, 6, 7, 8]) {
    const tappedView = new FakeView();
    controller(tappedView);
    tappedView.tap(index);
    expect(tappedView.last.cells[index]).toBe('X');
    expect(tappedView.last.cells.filter((symbol) => symbol !== '')).toHaveLength(1);
  }
});

// ---------------------------------------------------------------- REQ-002-AC1

test('test_uc01_fresh_board_reads_x_turn_whichever_square_is_played', () => {
  // Verifies: REQ-002-AC1
  fc.assert(
    fc.property(anySquare, (index) => {
      const view = new FakeView();
      const gameController = controller(view);

      expect(view.last.cells).toEqual(EMPTY_BOARD);
      expect(view.last.indicator).toBe(X_TURN);

      gameController.handleSquareClick(index);

      // A single, non-ending move always hands the turn to O.
      expect(view.last.indicator).toBe(O_TURN);
    }),
    OPTIONS,
  );
});

// ---------------------------------------------------------------- REQ-005-AC3

test('test_uc03_new_game_control_is_available_after_any_opening_move', () => {
  // Verifies: REQ-005-AC3
  fc.assert(
    fc.property(anySquare, (index) => {
      const view = new FakeView();
      const gameController = controller(view);

      // Available before any move ...
      expect(view.hasNewGameHandler).toBe(true);
      view.activateNewGame();
      expect(view.last.cells).toEqual(EMPTY_BOARD);
      expect(view.last.indicator).toBe(X_TURN);

      // ... and still available while the game is in progress.
      gameController.handleSquareClick(index);
      expect(view.hasNewGameHandler).toBe(true);
      view.activateNewGame();
      expect(view.last.cells).toEqual(EMPTY_BOARD);
      expect(view.last.indicator).toBe(X_TURN);
      expect(view.last.highlight).toEqual([]);
    }),
    OPTIONS,
  );
});

// ---------------------------------------------------------------- REQ-006-AC2

test('test_uc04_page_reload_after_any_sequence_gives_a_fresh_game', () => {
  // Verifies: REQ-006-AC2
  fc.assert(
    fc.property(anyMoveSequence, (moves) => {
      const firstView = new FakeView();
      controller(firstView);
      for (const index of moves) {
        firstView.click(index);
      }

      // A reload means a brand-new page: brand-new view and controller, with
      // nothing carried over in memory or storage.
      const reloadedView = new FakeView();
      controller(reloadedView);

      expect(reloadedView.last.cells).toEqual(EMPTY_BOARD);
      expect(reloadedView.last.indicator).toBe(X_TURN);
      expect(reloadedView.last.highlight).toEqual([]);
    }),
    OPTIONS,
  );
});

// ---------------------------------------------------------------- REQ-007-AC1

test('test_uc04_game_plays_locally_without_a_server_for_any_opening_move', () => {
  // Verifies: REQ-007-AC1
  const originalFetch = (globalThis as Record<string, unknown>)['fetch'];
  fc.assert(
    fc.property(anySquare, (index) => {
      // No network call is made: the game runs entirely in local objects.
      let fetchCalls = 0;
      (globalThis as Record<string, unknown>)['fetch'] = () => {
        fetchCalls += 1;
        throw new Error('no network is available');
      };
      try {
        const view = new FakeView();
        const gameController = controller(view);

        expect(view.last.cells).toEqual(EMPTY_BOARD);
        expect(view.last.indicator).toBe(X_TURN);

        gameController.handleSquareClick(index);
        expect(view.last.cells[index]).toBe('X');
        expect(view.last.indicator).toBe(O_TURN);

        gameController.handleNewGame();
        expect(cellSymbols(view.last.cells)).toEqual(EMPTY_BOARD);
        expect(fetchCalls).toBe(0);
      } finally {
        (globalThis as Record<string, unknown>)['fetch'] = originalFetch;
      }
    }),
    OPTIONS,
  );
});
