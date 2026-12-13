import { Cell } from './cell.ts';
import { Score } from './score.ts';

/** A handler invoked with the index of the square that was clicked or tapped. */
export type SquareClickHandler = (index: number) => void;

/** A handler invoked when the new game control is activated. */
export type NewGameHandler = () => void;

/** Number of squares on the board. */
const SQUARE_COUNT = 9;

/**
 * Implements: UC-01, UC-02, UC-03
 *
 * GameView owns the DOM of the game page: the indicator, the nine squares, the
 * always-available new game control and the score inside root.
 */
export class GameView {
  root: HTMLElement;
  #squares: HTMLButtonElement[];
  #indicator: HTMLElement;
  #newGameButton: HTMLButtonElement;
  #scoreElement: HTMLElement;
  #xWinsCount: HTMLElement;
  #oWinsCount: HTMLElement;
  #drawsCount: HTMLElement;

  /**
   * Implements: UC-04, REQ-007-AC1
   *
   * Builds the indicator, the nine squares, the new game control and the score
   * inside root, replacing whatever root contained before. A score container
   * that already exists in the page markup is reused so the score is visible
   * from the first render.
   */
  constructor(root: HTMLElement) {
    this.root = root;

    const existingScore =
      this.root.querySelector<HTMLElement>('#score') ??
      document.getElementById('score');
    this.root.textContent = '';

    this.#indicator = document.createElement('div');
    this.#indicator.className = 'indicator';
    this.#indicator.setAttribute('role', 'status');

    const board = document.createElement('div');
    board.className = 'board';

    this.#squares = [];
    for (let index = 0; index < SQUARE_COUNT; index += 1) {
      const square = document.createElement('button');
      square.type = 'button';
      square.className = 'square';
      square.dataset.index = String(index);
      board.appendChild(square);
      this.#squares.push(square);
    }

    this.#newGameButton = document.createElement('button');
    this.#newGameButton.type = 'button';
    this.#newGameButton.className = 'new-game';
    this.#newGameButton.textContent = 'New game';

    this.#scoreElement = existingScore ?? document.createElement('div');
    this.#scoreElement.id = 'score';
    this.#scoreElement.className = 'score';
    this.#scoreElement.hidden = false;

    this.#xWinsCount = document.createElement('span');
    this.#xWinsCount.className = 'score-x';
    this.#oWinsCount = document.createElement('span');
    this.#oWinsCount.className = 'score-o';
    this.#drawsCount = document.createElement('span');
    this.#drawsCount.className = 'score-draws';
    this.#scoreElement.textContent = '';
    this.#scoreElement.append(
      this.#xWinsCount,
      this.#oWinsCount,
      this.#drawsCount,
    );

    this.root.append(
      this.#indicator,
      board,
      this.#newGameButton,
      this.#scoreElement,
    );
  }

  /**
   * Implements: UC-01, UC-02, UC-03, UC-04, SC-01, SC-02, SC-03, SC-04, REQ-002-AC1, REQ-002-AC2, REQ-003-AC1, REQ-003-AC2, REQ-003-AC3, REQ-008-AC1, REQ-008-AC2, REQ-008-AC3, REQ-008-AC4
   *
   * PRE: cells has exactly nine entries; score is not null.
   * POST: each square shows its cell symbol or stays empty, the indicator shows
   * indicatorText, exactly the squares whose indices are in highlight are
   * highlighted (all nine for a draw, none when highlight is empty), and the
   * score element shows score.getXWins(), score.getOWins() and
   * score.getDraws(). The score element is never hidden, disabled or removed.
   */
  render(
    cells: Cell[],
    indicatorText: string,
    highlight: number[],
    score: Score,
  ): void {
    const highlighted = new Set(highlight);

    this.#squares.forEach((square, index) => {
      const cell = cells[index];
      square.textContent =
        cell === undefined || cell === Cell.EMPTY ? '' : cell.value;
      if (highlighted.has(index)) {
        square.classList.add('highlight');
      } else {
        square.classList.remove('highlight');
      }
    });

    this.#indicator.textContent = indicatorText;

    this.#xWinsCount.textContent = `X wins: ${score.getXWins()}`;
    this.#oWinsCount.textContent = `O wins: ${score.getOWins()}`;
    this.#drawsCount.textContent = `Draws: ${score.getDraws()}`;
    this.#scoreElement.hidden = false;
  }

  /**
   * Implements: UC-04, UC-01, SC-04, REQ-001-AC2
   *
   * PRE: index is an integer 0..8.
   * POST: a click on the square calls handler(index); a tap on the square calls
   * handler(index) exactly as a click does.
   */
  bindSquareClick(index: number, handler: SquareClickHandler): void {
    const square = this.#squares[index];
    if (square === undefined) {
      return;
    }

    square.addEventListener('click', () => {
      handler(index);
    });

    square.addEventListener(
      'touchend',
      (event: Event) => {
        event.preventDefault();
        handler(index);
      },
      { passive: false },
    );
  }

  /**
   * Implements: UC-04, UC-03, SC-04, REQ-005-AC3
   *
   * POST: activating the new game control calls handler(); the control is
   * neither disabled nor hidden by the view.
   */
  bindNewGame(handler: NewGameHandler): void {
    this.#newGameButton.disabled = false;
    this.#newGameButton.hidden = false;
    this.#newGameButton.addEventListener('click', () => {
      handler();
    });
  }
}
