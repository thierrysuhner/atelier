import type { Cell } from './cell.ts';
import type { WinKind } from './win-kind.ts';

/**
 * Implements: UC-02, REQ-003-AC1, REQ-003-AC2
 *
 * WinResult is what WinChecker.evaluate returns: the kind of outcome, the
 * winning symbol (EMPTY when there is no win) and the three winning indices
 * (empty when there is no win).
 */
export class WinResult {
  kind: WinKind;
  symbol: Cell;
  line: number[];

  constructor(kind: WinKind, symbol: Cell, line: number[]) {
    this.kind = kind;
    this.symbol = symbol;
    this.line = line;
  }
}
