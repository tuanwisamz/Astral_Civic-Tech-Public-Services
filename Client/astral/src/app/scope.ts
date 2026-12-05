import { createContext, useContext } from 'react'

// State › District scope, remembered between sessions (spec §9.1 Memory). The provider is ScopeProvider.tsx.
export interface Scope {
  state: string
  district: string
}

const KEY = 'scope'
// The focus area (plan A2): Perak › Perak Tengah, where UTP Seri Iskandar is. District IDs are stable uuid5s.
const PERAK_TENGAH = 'fb490628-e926-5cdd-a695-047e862a4bc0'
const DEFAULT: Scope = { state: 'A', district: PERAK_TENGAH }

export function loadScope(): Scope {
  try {
    return { ...DEFAULT, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') }
  } catch {
    return DEFAULT
  }
}

export function saveScope(scope: Scope) {
  try {
    localStorage.setItem(KEY, JSON.stringify(scope))
  } catch {
    // storage blocked: scope just isn't remembered
  }
}

export const ScopeContext = createContext<[Scope, (s: Scope) => void]>([DEFAULT, () => {}])

export const useScope = () => useContext(ScopeContext)
