import '@/lib/monaco'

import Editor, { DiffEditor, type OnMount } from '@monaco-editor/react'
import { useEffect, useRef } from 'react'

import { languageOf } from '@/lib/monaco'
import { useTheme } from '@/lib/theme-context'

type MonacoEditor = Parameters<OnMount>[0]

const OPTIONS = {
  fontFamily: "'Geist Mono Variable', ui-monospace, Menlo, monospace",
  fontSize: 13,
  lineHeight: 20,
  minimap: { enabled: false },
  scrollBeyondLastLine: false,
  renderLineHighlight: 'none' as const,
  padding: { top: 12, bottom: 12 },
  automaticLayout: true,
}

/**
 * A file in Monaco: read-only for viewing, editable for the developer's edits (R3). `line`
 * marks and scrolls to a line (a jump from the trace view or an element list).
 */
export function CodeEditor({
  path,
  value,
  onChange,
  readOnly = true,
  line,
  height = 480,
}: {
  path: string
  value: string
  onChange?: (value: string) => void
  readOnly?: boolean
  line?: number | null
  height?: number | string
}) {
  const { theme } = useTheme()
  const editor = useRef<MonacoEditor | null>(null)
  const decorations = useRef<{ clear: () => void } | null>(null)

  useEffect(() => {
    const current = editor.current
    decorations.current?.clear()
    if (!current || !line) return
    current.revealLineInCenter(line)
    current.setPosition({ lineNumber: line, column: 1 })
    decorations.current = current.createDecorationsCollection([
      {
        range: { startLineNumber: line, startColumn: 1, endLineNumber: line, endColumn: 1 },
        options: { isWholeLine: true, className: 'monaco-marked-line' },
      },
    ])
  }, [line, value])

  return (
    <div className="overflow-hidden rounded-xl border bg-background">
      <Editor
        height={height}
        path={path}
        language={languageOf(path)}
        value={value}
        theme={theme === 'dark' ? 'vs-dark' : 'vs'}
        onChange={(next) => onChange?.(next ?? '')}
        onMount={(mounted) => {
          editor.current = mounted
          if (line) {
            mounted.revealLineInCenter(line)
            decorations.current = mounted.createDecorationsCollection([
              {
                range: { startLineNumber: line, startColumn: 1, endLineNumber: line, endColumn: 1 },
                options: { isWholeLine: true, className: 'monaco-marked-line' },
              },
            ])
          }
        }}
        options={{ ...OPTIONS, readOnly, domReadOnly: readOnly }}
      />
    </div>
  )
}

/** Current and proposed side by side (R5: every later change is shown before Accept). */
export function FileDiff({
  path,
  original,
  modified,
  height = 360,
}: {
  path: string
  original: string
  modified: string
  height?: number
}) {
  const { theme } = useTheme()
  // N8: the library disposed the models before the diff editor ("TextModel got disposed
  // before DiffEditorWidget model got reset"); it keeps them, and they go right after it.
  const models = useRef<{ original: { dispose(): void }; modified: { dispose(): void } } | null>(null)
  useEffect(
    () => () => {
      const kept = models.current
      setTimeout(() => {
        kept?.original.dispose()
        kept?.modified.dispose()
      }, 0)
    },
    [],
  )
  return (
    <div className="overflow-hidden rounded-xl border bg-background">
      <DiffEditor
        keepCurrentOriginalModel
        keepCurrentModifiedModel
        onMount={(editor) => {
          models.current = editor.getModel()
        }}
        height={height}
        language={languageOf(path)}
        original={original}
        modified={modified}
        theme={theme === 'dark' ? 'vs-dark' : 'vs'}
        options={{ ...OPTIONS, readOnly: true, renderSideBySide: true, originalEditable: false }}
      />
    </div>
  )
}
