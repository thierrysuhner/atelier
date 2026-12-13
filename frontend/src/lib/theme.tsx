import { type ReactNode, useEffect, useMemo, useState } from 'react'

import { type Theme, type ThemeChoice, ThemeContext, type ThemeState } from './theme-context'

const STORAGE_KEY = 'se-env-theme'

function systemTheme(): Theme {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function storedChoice(): ThemeChoice {
  const stored = window.localStorage.getItem(STORAGE_KEY)
  return stored === 'light' || stored === 'dark' ? stored : 'system'
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [choice, setChoiceState] = useState<ThemeChoice>(storedChoice)
  const [system, setSystem] = useState<Theme>(systemTheme)

  useEffect(() => {
    const query = window.matchMedia?.('(prefers-color-scheme: dark)')
    if (!query) return
    const update = () => setSystem(query.matches ? 'dark' : 'light')
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])

  const theme: Theme = choice === 'system' ? system : choice

  useEffect(() => {
    // The .dark class drives Tailwind's dark variant, shadcn/ui, and thinking-orbs' "auto".
    document.documentElement.classList.toggle('dark', theme === 'dark')
    document.documentElement.style.colorScheme = theme
  }, [theme])

  const value = useMemo<ThemeState>(
    () => ({
      choice,
      theme,
      setChoice: (next) => {
        if (next === 'system') window.localStorage.removeItem(STORAGE_KEY)
        else window.localStorage.setItem(STORAGE_KEY, next)
        setChoiceState(next)
      },
    }),
    [choice, theme],
  )
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}
