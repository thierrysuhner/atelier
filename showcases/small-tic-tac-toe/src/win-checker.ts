import { Cell } from './cell.ts';
import { WinKind } from './win-kind.ts';
import { WinResult } from './win-result.ts';

/** The eight ways to make three in a row on a 3x3 board. */
const LINES: readonly number[][] = [
  [0, 1, 2],
  [3, 4, 5],
  [6, 7, 8],
  [0, 3, 6],
  [1, 4, 7],
  [2, 5, 8],
  [0, 4, 8],
  [2, 4, 6],
];

/**
 * Implements: UC-02
 *
 * WinChecker checks a board for three in a row or a full board.
 */
export class WinChecker {
  /**
   * Implements: UC-01, UC-02, SC-01, SC-02, REQ-003-AC1, REQ-003-AC2
   *
   * PRE: cells has exactly nine entries.
   * POST: WinResult of kind WIN with the winning symbol and the indices of the
   * three squares when one symbol occupies a row, column or diagonal;
   * WinResult of kind DRAW with no line when no three in a row exist and no
   * cell is EMPTY; WinResult of kind NONE otherwise.
   */
  evaluate(cells: Cell[]): WinResult {
    for (const line of LINES) {
      const [a, b, c] = line;
      const value = cells[a];
      if (value !== Cell.EMPTY && value === cells[b] && value === cells[c]) {
        return new WinResult(WinKind.WIN, value, [a, b, c]);
      }
    }

    if (cells.every((cell) => cell !== Cell.EMPTY)) {
      return new WinResult(WinKind.DRAW, Cell.EMPTY, []);
    }

    return new WinResult(WinKind.NONE, Cell.EMPTY, []);
  }
}
