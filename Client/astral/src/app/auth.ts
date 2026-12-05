import { createContext, useCallback, useContext } from 'react'

import { apiFetch, type TokenGetter } from '../lib/api'

// The provider lives in AuthProvider.tsx; this module holds what pages import (hooks, role rules).

export const CLERK_KEY: string | undefined = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY || undefined

/** True when sign-in is connected. Without a key, local development relies on the API's DEV_AUTH_ROLE. */
export const AUTH_CONFIGURED = Boolean(CLERK_KEY)

export type Role = 'public' | 'officer' | 'viewer' | 'admin'
export const STAFF: Role[] = ['officer', 'viewer', 'admin']

export interface AuthState {
  configured: boolean
  isLoaded: boolean
  isSignedIn: boolean
  /** 'dev' only in local development without Clerk: every page is reachable. */
  role: Role | 'dev'
  email: string | null
  /** Name for hazard reports: the one last used to report, else the account's full name (U3b). */
  name: string | null
  signOut: (redirectUrl?: string) => Promise<void>
  /** Saves the language to the account so it follows the person to other devices (plan A3). */
  saveLanguage: (lang: string) => Promise<void>
  /** Saves the name used on a hazard report, so the next report is already filled in (U3b). */
  saveReporterName: (name: string) => Promise<void>
}

export const DEV_STATE: AuthState = {
  configured: false,
  isLoaded: true,
  isSignedIn: false,
  role: import.meta.env.DEV ? 'dev' : 'public',
  email: null,
  name: null,
  signOut: async () => {},
  saveLanguage: async () => {},
  saveReporterName: async () => {},
}

export const noToken: TokenGetter = async () => null
export const TokenContext = createContext<TokenGetter>(noToken)
export const AuthStateContext = createContext<AuthState>(DEV_STATE)

export const isStaff = (role: AuthState['role']) => role === 'dev' || STAFF.includes(role)

/** Where a person lands after signing in, or when they open "/" (spec FR-ACC-05). */
export const landingFor = (role: AuthState['role']) => (isStaff(role) ? '/' : '/map')

export const useAuthState = () => useContext(AuthStateContext)

export function useApi() {
  const getToken = useContext(TokenContext)
  return useCallback(
    <T>(path: string, options?: Parameters<typeof apiFetch>[2]) => apiFetch<T>(path, getToken, options),
    [getToken],
  )
}
