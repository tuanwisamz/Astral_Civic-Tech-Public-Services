import { useState, type ReactNode } from 'react'

import { loadScope, saveScope, ScopeContext, type Scope } from './scope'

export function ScopeProvider({ children }: { children: ReactNode }) {
  const [scope, setScopeState] = useState<Scope>(loadScope)
  const setScope = (next: Scope) => {
    setScopeState(next)
    saveScope(next)
  }
  return <ScopeContext.Provider value={[scope, setScope]}>{children}</ScopeContext.Provider>
}
