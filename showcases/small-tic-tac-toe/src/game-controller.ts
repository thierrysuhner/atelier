import { Game } from './game.ts';
import { GameResult } from './game-result.ts';
import { GameStatus } from './game-status.ts';
import { GameView } from './game-view.ts';
import { PlayerSymbol } from './player-symbol.ts';
import { Score } from './score.ts';

/**
 * Implements: UC-01, UC-02, UC-03, UC-04
 *
 * GameController turns square clicks and the new game control into calls on
 * Game, keeps the running score of the page session and renders the result
 * through GameView.
 */
export class GameController {
  game: Game;
  view: GameView;
  score: Score;

  /**
   * Implements: UC-04, UC-01, UC-03, UC-02, SC-04, REQ-002-AC1, REQ-001-AC2, REQ-005-AC3, REQ-006-AC2, REQ-007-AC1, REQ-008-AC1
   *
   * POST: a new Game is created, a new Score is created whose X wins, O wins
   * and draws are all 0 (the score is never read from storage), the view
   * renders the empty board with the indicator "X's turn", no highlight and the
   * three zero counts, the new game control is bound, and bindSquareClick is
   * called for each index 0..8.
   */
  constructor(view: GameView) {
    this.view = view;
    this.game = new Game();
    this.score = new Score();
    this.GameController(view);
  }

  /**
   * Implements: UC-04, UC-01, UC-03, UC-02, SC-04, REQ-002-AC1, REQ-001-AC2, REQ-005-AC3, REQ-006-AC2, REQ-007-AC1, REQ-008-AC1
   *
   * Wires the page controls to a fresh game and renders it with the running
   * score.
   * POST: a fresh game state is created, the score is kept as it is, the new
   * game control is bound, bindSquareClick is called for each index 0..8 so
   * click and tap both reach handleSquareClick, and the view renders "X's turn"
   * with no highlight and the current score.
   */
  GameController(view: GameView): void {
    this.view = view;
    this.game.Game();
    this.score.Score();

    for (let index = 0; index < 9; index += 1) {
      this.view.bindSquareClick(index, (clicked: number) => {
        this.handleSquareClick(clicked);
      });
    }

    this.view.bindNewGame(() => {
      this.handleNewGame();
    });

    const cells = this.game.getCells();
    const currentPlayer = this.game.getCurrentPlayer();
    const highlight = this.game.getHighlight();

    this.view.render(
      cells,
      this._turnText(currentPlayer),
      highlight,
      this.score,
    );
  }

  /**
   * Implements: UC-01, UC-02, UC-03, SC-01, SC-02, REQ-001-AC1, REQ-001-AC2, REQ-002-AC2, REQ-002-AC4, REQ-003-AC1, REQ-003-AC2, REQ-003-AC3, REQ-004-AC1, REQ-004-AC2, REQ-008-AC2, REQ-008-AC3, REQ-008-AC4
   *
   * PRE: index is an integer 0..8.
   * POST: game.playMove(index) is called for both click and touch input. When
   * the move was not ignored and ended the game, score.record is called exactly
   * once with X_WIN, O_WIN or DRAW; otherwise the score is untouched. The
   * board, turn, status and highlight are read from the game and rendered
   * together with the score: "X's turn" / "O's turn" while in progress, the
   * winner's result text with the three winning indices on a win, and the draw
   * text with all nine indices highlighted on a draw.
   * If playMove returns ignored = true, nothing is re-rendered and the score is
   * left unchanged.
   */
  handleSquareClick(index: number): void {
    const result = this.game.playMove(index);
    if (result.ignored) {
      return;
    }

    const cells = this.game.getCells();
    const currentPlayer = this.game.getCurrentPlayer();
    const status = this.game.getStatus();
    const highlight = this.game.getHighlight();

    let indicatorText: string;
    if (status === GameStatus.WIN) {
      indicatorText = `${currentPlayer.value} wins!`;
      this.score.record(
        currentPlayer === PlayerSymbol.X ? GameResult.X_WIN : GameResult.O_WIN,
      );
    } else if (status === GameStatus.DRAW) {
      indicatorText = "It's a draw!";
      this.score.record(GameResult.DRAW);
    } else {
      indicatorText = this._turnText(currentPlayer);
    }

    this.view.render(cells, indicatorText, highlight, this.score);
  }

  /**
   * Implements: UC-03, SC-03, REQ-005-AC1, REQ-005-AC2, REQ-005-AC3, REQ-006-AC1
   *
   * POST: game.reset() is called, the same Score instance is kept so the three
   * counts stay exactly as they were, the empty board, the turn and the empty
   * highlight are read from the game and rendered with the indicator "X's
   * turn"; any previous highlight or result text is removed and the game is
   * playable again immediately.
   */
  handleNewGame(): void {
    this.game.reset();

    const cells = this.game.getCells();
    const currentPlayer = this.game.getCurrentPlayer();
    const highlight = this.game.getHighlight();

    this.view.render(
      cells,
      this._turnText(currentPlayer),
      highlight,
      this.score,
    );
  }

  /** The turn indicator text for a player. */
  _turnText(player: PlayerSymbol): string {
    return `${player.value}'s turn`;
  }
}
