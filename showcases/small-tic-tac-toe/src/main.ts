import { GameController } from './game-controller.ts';
import { GameView } from './game-view.ts';

/**
 * Implements: UC-04, SC-04, REQ-007-AC1
 *
 * Connects the classes and starts the program: builds the view inside the page
 * root and lets the controller wire the controls to a fresh game.
 */
function start(): void {
  const root = document.getElementById('app') ?? document.body;
  const view = new GameView(root);
  new GameController(view);
}

/*
 * Starts the game when the page loads. main.ts is loaded as a module from
 * index.html, so in the browser this is the entry point; nothing here touches
 * the file system or a server. When the module is imported outside a browser
 * (there is no document) it does nothing, so importing never starts the game.
 */
if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      start();
    });
  } else {
    start();
  }
}
