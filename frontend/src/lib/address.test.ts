import { describe, expect, it } from 'vitest'

import { atelierAddress } from './address'

describe('atelierAddress', () => {
  it('moves an Atelier opened at localhost to 127.0.0.1, with its port, path and query', () => {
    expect(atelierAddress('http://localhost:5173/')).toBe('http://127.0.0.1:5173/')
    expect(atelierAddress('http://localhost:8010/projects/ski-app/code?file=a.py#L3')).toBe(
      'http://127.0.0.1:8010/projects/ski-app/code?file=a.py#L3',
    )
    // Browsers resolve every *.localhost name to this computer, too.
    expect(atelierAddress('http://atelier.localhost:5173/projects')).toBe('http://127.0.0.1:5173/projects')
  })

  it('leaves every other address alone', () => {
    expect(atelierAddress('http://127.0.0.1:5173/projects/x')).toBeNull()
    expect(atelierAddress('http://[::1]:5173/')).toBeNull()
    expect(atelierAddress('http://notlocalhost:5173/')).toBeNull()
    expect(atelierAddress('http://localhost.example.org/')).toBeNull()
    expect(atelierAddress('not a url')).toBeNull()
  })
})
