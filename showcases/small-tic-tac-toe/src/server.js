import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as nodeModule from 'node:module';

/**
 * Tiny dependency-free static server for the local game.
 *
 * It serves the files of this directory (index.html, main.ts and the game's
 * modules) to the browser. TypeScript modules are type-stripped with Node's own
 * `module.stripTypeScriptTypes`, so the browser receives plain JavaScript while
 * the module specifiers keep their `.ts` extension.
 *
 * Start it with: node src/server.js   (Node >= 22.13)
 * Then open:     http://127.0.0.1:3000/
 */

const ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)));
const PORT = Number(process.env.PORT ?? 3000);
const HOST = process.env.HOST ?? '127.0.0.1';

const CONTENT_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.ts': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

/**
 * Turns the request path into an absolute file path inside ROOT.
 * Returns null when the path would leave ROOT.
 */
function resolveRequestPath(pathname) {
  const relative = normalize(decodeURIComponent(pathname)).replace(
    /^[/\\]+/,
    '',
  );
  const filePath = resolve(ROOT, relative);
  if (filePath !== ROOT && !filePath.startsWith(ROOT + sep)) {
    return null;
  }
  return filePath;
}

/**
 * Reads one file and returns its body and content type.
 * TypeScript sources are stripped to JavaScript for the browser.
 */
async function loadFile(filePath) {
  const extension = extname(filePath).toLowerCase();
  const contentType = CONTENT_TYPES[extension] ?? 'application/octet-stream';
  const raw = await readFile(filePath);

  if (extension === '.ts') {
    const strip = nodeModule.stripTypeScriptTypes;
    if (typeof strip !== 'function') {
      throw new Error(
        'This Node.js cannot strip TypeScript types; use Node.js 22.13 or newer.',
      );
    }
    return {
      body: strip(raw.toString('utf8'), { mode: 'strip' }),
      contentType,
    };
  }

  return { body: raw, contentType };
}

/**
 * Creates the HTTP server that serves this directory.
 * Creating it opens nothing; it only starts listening when listen() is called.
 */
export function createGameServer() {
  return createServer((request, response) => {
    const url = new URL(request.url ?? '/', `http://${request.headers.host}`);
    const pathname = url.pathname === '/' ? '/index.html' : url.pathname;
    const filePath = resolveRequestPath(pathname);

    if (filePath === null) {
      response.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' });
      response.end('Forbidden\n');
      return;
    }

    loadFile(filePath).then(
      ({ body, contentType }) => {
        response.writeHead(200, {
          'content-type': contentType,
          'cache-control': 'no-store',
        });
        response.end(body);
      },
      (error) => {
        const notFound = error && error.code === 'ENOENT';
        response.writeHead(notFound ? 404 : 500, {
          'content-type': 'text/plain; charset=utf-8',
        });
        response.end(notFound ? 'Not found\n' : `${error.message}\n`);
      },
    );
  });
}

/**
 * Starts listening. Only called when this file is the program being run, so
 * importing the module never opens a port.
 */
export function startServer() {
  const server = createGameServer();
  server.listen(PORT, HOST, () => {
    console.log(`Tic-tac-toe is running at http://${HOST}:${PORT}/`);
  });
  return server;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  startServer();
}
