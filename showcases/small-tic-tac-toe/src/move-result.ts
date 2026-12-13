import type { GameStatus } from './game-status.ts';
import type { PlayerSymbol } from './player-symbol.ts';

/**
 * Implements: UC-01, UC-02, SC-01, SC-02, REQ-001-AC1, REQ-004-AC1, REQ-004-AC2
 *
 * MoveResult is what Game.playMove returns: whether the move was ignored, the
 * resulting status, the player whose turn it is and the highlight of the
 * resulting state (empty unless the game ended in a win or a draw).
 */
export class MoveResult {
  ignored: boolean;
  status: GameStatus;
  currentPlayer: PlayerSymbol;
  highlight: number[];

  constructor(
    ignored: boolean,
    status: GameStatus,
    currentPlayer: PlayerSymbol,
    highlight: number[],
  ) {
    this.ignored = ignored;
    this.status = status;
    this.currentPlayer = currentPlayer;
    this.highlight = highlight;
  }
}
