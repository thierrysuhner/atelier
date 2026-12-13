import { Cell } from './cell.ts';
import { GameStatus } from './game-status.ts';
import { MoveResult } from './move-result.ts';
import { PlayerSymbol } from './player-symbol.ts';
import { WinChecker } from './win-checker.ts';
import { WinKind } from './win-kind.ts';

/** The nine indices of a full board, used to highlight a draw. */
const ALL_SQUARES: readonly number[] = [0, 1, 2, 3, 4, 5, 6, 7, 8];

/**
 * Implements: UC-01, UC-02, UC-03
 *
 * Game holds the whole in-memory state of one game: the nine cells, whose turn
 * it is, the status and the indices that must be highlighted.
 */
export class Game {
  cells: Cell[];
  currentPlayer: PlayerSymbol;
  status: GameStatus;
  highlight: number[];
  #winChecker: WinChecker = new WinChecker();

  /**
   * Implements: UC-04, UC-01, UC-03, SC-04, REQ-001-AC3, REQ-002-AC1, REQ-006-AC2
   *
   * POST: all nine cells are EMPTY, currentPlayer is X (player 1), status is
   * IN_PROGRESS and highlight is empty.
   */
  constructor() {
    this.cells = [];
    this.currentPlayer = PlayerSymbol.X;
    this.status = GameStatus.IN_PROGRESS;
    this.highlight = [];
    this.Game();
  }

  /**
   * Implements: UC-04, UC-01, UC-03, SC-04, REQ-001-AC3, REQ-002-AC1, REQ-006-AC2
   *
   * Creates a fresh game: empty board, X to move, no highlight.
   * POST: all nine cells are EMPTY, currentPlayer is X (player 1), status is
   * IN_PROGRESS and highlight is empty.
   */
  Game(): void {
    this.cells = [
      Cell.EMPTY,
      Cell.EMPTY,
      Cell.EMPTY,
      Cell.EMPTY,
      Cell.EMPTY,
      Cell.EMPTY,
      Cell.EMPTY,
      Cell.EMPTY,
      Cell.EMPTY,
    ];
    this.currentPlayer = PlayerSymbol.X;
    this.status = GameStatus.IN_PROGRESS;
    this.highlight = [];
  }

  /**
   * Implements: UC-01, UC-02, SC-01, SC-02, REQ-001-AC1, REQ-002-AC2, REQ-002-AC3, REQ-002-AC4, REQ-003-AC1, REQ-003-AC2, REQ-003-AC4, REQ-004-AC1, REQ-004-AC2
   *
   * PRE: index is an integer 0..8.
   * POST: the current player's symbol is placed on the square, the status is
   * the result of WinChecker.evaluate over the updated cells, highlight becomes
   * the three winning indices (WIN), all nine indices (DRAW) or empty
   * (IN_PROGRESS); the turn passes only while the game is IN_PROGRESS.
   * If the game is not IN_PROGRESS or the square is not EMPTY, a MoveResult
   * with ignored = true is returned and no state changes.
   */
  playMove(index: number): MoveResult {
    if (this.status !== GameStatus.IN_PROGRESS) {
      return new MoveResult(true, this.status, this.currentPlayer, [
        ...this.highlight,
      ]);
    }

    if (this.cells[index] !== Cell.EMPTY) {
      return new MoveResult(true, this.status, this.currentPlayer, [
        ...this.highlight,
      ]);
    }

    this.cells[index] =
      this.currentPlayer === PlayerSymbol.X ? Cell.X : Cell.O;

    const winResult = this.#winChecker.evaluate(this.cells);

    if (winResult.kind === WinKind.WIN) {
      this.status = GameStatus.WIN;
      this.highlight = [...winResult.line];
    } else if (winResult.kind === WinKind.DRAW) {
      this.status = GameStatus.DRAW;
      this.highlight = [...ALL_SQUARES];
    } else {
      this.status = GameStatus.IN_PROGRESS;
      this.highlight = [];
      this.currentPlayer =
        this.currentPlayer === PlayerSymbol.X ? PlayerSymbol.O : PlayerSymbol.X;
    }

    return new MoveResult(false, this.status, this.currentPlayer, [
      ...this.highlight,
    ]);
  }

  /**
   * Implements: UC-03, SC-03, REQ-005-AC1, REQ-005-AC2, REQ-006-AC1
   *
   * POST: all nine cells are EMPTY, currentPlayer is X, status is IN_PROGRESS
   * and highlight is empty; nothing from earlier games is retained.
   */
  reset(): void {
    this.Game();
  }

  /**
   * Implements: UC-01, UC-02, UC-03, UC-04, SC-01, SC-02, SC-03, SC-04, REQ-002-AC1, REQ-002-AC2
   *
   * POST: returns currentPlayer.
   */
  getCurrentPlayer(): PlayerSymbol {
    return this.currentPlayer;
  }

  /**
   * Implements: UC-01, UC-02, SC-01, SC-02, REQ-003-AC3, REQ-002-AC4
   *
   * POST: returns status.
   */
  getStatus(): GameStatus {
    return this.status;
  }

  /**
   * Implements: UC-01, UC-02, UC-03, UC-04, SC-01, SC-02, SC-03, SC-04, REQ-003-AC3, REQ-001-AC1
   *
   * POST: returns a copy of cells.
   */
  getCells(): Cell[] {
    return [...this.cells];
  }

  /**
   * Implements: UC-01, UC-02, UC-03, UC-04, SC-01, SC-02, SC-03, SC-04, REQ-003-AC1, REQ-003-AC2, REQ-003-AC3
   *
   * POST: returns a copy of highlight: the three winning indices on a WIN, all
   * nine indices on a DRAW, and an empty list while the game is in progress and
   * after reset.
   */
  getHighlight(): number[] {
    return [...this.highlight];
  }
}
