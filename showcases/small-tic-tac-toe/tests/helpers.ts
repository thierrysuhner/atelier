// Test helpers: read the public value of the small value objects and provide a
// stand-in GameView that records what the controller renders.

export function valueText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  const asRecord = value as Record<string, unknown>;
  if (typeof asRecord['value'] === 'string') return asRecord['value'];
  if (asRecord['value'] !== undefined && asRecord['value'] !== null) {
    return String(asRecord['value']);
  }
  const rendered = String(value);
  return rendered === '[object Object]' ? '' : rendered;
}

/** A cell's symbol as a plain upper-case string; empty squares give ''. */
export function cellSymbol(cell: unknown): string {
  const symbol = valueText(cell).trim().toUpperCase();
  // An empty square may be spelled with a sentinel such as 'EMPTY'.
  return symbol === 'EMPTY' || symbol === '-' ? '' : symbol;
}

export function cellSymbols(cells: readonly unknown[]): string[] {
  return cells.map(cellSymbol);
}

export function playerText(player: unknown): string {
  return valueText(player).trim().toUpperCase();
}

export function statusText(status: unknown): string {
  return valueText(status).trim().toUpperCase();
}

export function sortedIndices(line: readonly number[] | undefined | null): number[] {
  return [...(line ?? [])].map(Number).sort((a, b) => a - b);
}

export const X_TURN = "X's turn";
export const O_TURN = "O's turn";

export interface Rendered {
  cells: string[];
  indicator: string;
  highlight: number[];
  /** The running page-session score as it was when this render happened. */
  xWins: number;
  oWins: number;
  draws: number;
}

/** Reads the three counts of a Score without assuming how it stores them. */
export function scoreCounts(score: unknown): { xWins: number; oWins: number; draws: number } {
  const asScore = score as Record<string, unknown> | null | undefined;
  const read = (name: string): number => {
    const getter = asScore?.[name];
    if (typeof getter !== 'function') return -1;
    const value = (getter as () => unknown).call(score);
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : -1;
  };
  return { xWins: read('getXWins'), oWins: read('getOWins'), draws: read('getDraws') };
}

type SquareHandler = (index: number) => void;
type NewGameHandler = () => void;

/**
 * Records every render call and every bound handler, so a test can drive the
 * controller through the same entry point the browser uses.
 */
export class FakeView {
  readonly renders: Rendered[] = [];
  private readonly squareHandlers = new Map<number, SquareHandler>();
  private newGameHandler: NewGameHandler | undefined;

  render(cells: any[], indicatorText: string, highlight: number[], score?: unknown): void {
    const counts = scoreCounts(score);
    this.renders.push({
      cells: cellSymbols(cells ?? []),
      indicator: valueText(indicatorText),
      highlight: sortedIndices(highlight),
      xWins: counts.xWins,
      oWins: counts.oWins,
      draws: counts.draws,
    });
  }

  bindSquareClick(index: number, handler: SquareHandler): void {
    this.squareHandlers.set(index, handler);
  }

  bindNewGame(handler: NewGameHandler): void {
    this.newGameHandler = handler;
  }

  get last(): Rendered {
    if (this.renders.length === 0) {
      throw new Error('the view was never rendered');
    }
    return this.renders[this.renders.length - 1];
  }

  hasSquareHandler(index: number): boolean {
    return this.squareHandlers.has(index);
  }

  get hasNewGameHandler(): boolean {
    return typeof this.newGameHandler === 'function';
  }

  /** A click or tap on the square, through the handler the controller bound. */
  click(index: number): void {
    const handler = this.squareHandlers.get(index);
    if (!handler) {
      throw new Error(`no square click handler was bound for square ${index}`);
    }
    handler(index);
  }

  /** A click or tap on a square, ignoring whether a handler was bound. */
  tap(index: number): void {
    const handler = this.squareHandlers.get(index);
    if (!handler) {
      throw new Error(`no square click handler was bound for square ${index}`);
    }
    handler(index);
  }

  activateNewGame(): void {
    if (typeof this.newGameHandler !== 'function') {
      throw new Error('no new game handler was bound');
    }
    this.newGameHandler();
  }
}

/** Plays the given moves one after the other, all on the same view. */
export function playAll(view: FakeView, indices: readonly number[]): void {
  for (const index of indices) {
    view.click(index);
  }
}
