/**
 * Monaco from this app's own bundle (not a CDN): the editor runs offline, like the rest of
 * the environment. One web worker for the editor; syntax colors need no language worker.
 */
import { loader } from '@monaco-editor/react'
import * as monaco from 'monaco-editor'
import EditorWorker from 'monaco-editor/editor/editor.worker?worker'

self.MonacoEnvironment = { getWorker: () => new EditorWorker() }
loader.config({ monaco })

// N8: the JSON, CSS, HTML and TypeScript services asked that one worker for their own work
// ("Missing requestHandler … resetSchema / getSyntacticDiagnostics" in the console). They
// stay off: the colors come from the tokenizers, and the agents' checks find the errors.
const NOTHING_FROM_A_WORKER = {
  completionItems: false,
  hovers: false,
  documentSymbols: false,
  definitions: false,
  references: false,
  documentHighlights: false,
  rename: false,
  diagnostics: false,
  documentRangeFormattingEdits: false,
  documentFormattingEdits: false,
  signatureHelp: false,
  onTypeFormattingEdits: false,
  codeActions: false,
  inlayHints: false,
  colors: false,
  foldingRanges: false,
  selectionRanges: false,
  links: false,
}
monaco.typescript.typescriptDefaults.setModeConfiguration(NOTHING_FROM_A_WORKER)
monaco.typescript.javascriptDefaults.setModeConfiguration(NOTHING_FROM_A_WORKER)
monaco.json.jsonDefaults.setModeConfiguration({ ...NOTHING_FROM_A_WORKER, tokens: true })
monaco.css.cssDefaults.setModeConfiguration(NOTHING_FROM_A_WORKER)
monaco.html.htmlDefaults.setModeConfiguration(NOTHING_FROM_A_WORKER)

const LANGUAGES: Record<string, string> = {
  py: 'python',
  js: 'javascript',
  mjs: 'javascript',
  cjs: 'javascript',
  ts: 'typescript',
  tsx: 'typescript',
  jsx: 'javascript',
  json: 'json',
  yaml: 'yaml',
  yml: 'yaml',
  md: 'markdown',
  sh: 'shell',
  toml: 'ini',
  ini: 'ini',
  cfg: 'ini',
  html: 'html',
  css: 'css',
  sql: 'sql',
  txt: 'plaintext',
}

/** The editor language of a file (Dockerfile and docker-compose by name). */
export function languageOf(path: string): string {
  const name = path.split('/').pop() ?? path
  if (name === 'Dockerfile' || name.endsWith('.Dockerfile')) return 'dockerfile'
  const extension = name.includes('.') ? name.split('.').pop()!.toLowerCase() : ''
  return LANGUAGES[extension] ?? 'plaintext'
}
