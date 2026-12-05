import { ClerkProvider, useAuth, useClerk, useUser } from '@clerk/clerk-react'
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'

import { AuthStateContext, CLERK_KEY, DEV_STATE, noToken, STAFF, TokenContext, type AuthState, type Role } from './auth'

function ClerkBridge({ children }: { children: ReactNode }) {
  const { getToken, isLoaded, isSignedIn } = useAuth()
  const { user } = useUser()
  const clerk = useClerk()
  const queryClient = useQueryClient()

  const signOut = useCallback(async (redirectUrl = '/sign-in') => {
    await clerk.signOut({ redirectUrl })
    queryClient.clear() // nothing from the last account stays on screen
  }, [clerk, queryClient])

  // A role an admin just changed shows up when the person comes back to the tab (U2).
  useEffect(() => {
    if (!user) return
    const refresh = () => { void user.reload().catch(() => {}) }
    window.addEventListener('focus', refresh)
    return () => window.removeEventListener('focus', refresh)
  }, [user])

  const { i18n } = useTranslation()
  const savedLang = user?.unsafeMetadata?.lang as string | undefined
  const saveLanguage = useCallback(async (lang: string) => {
    if (user && savedLang !== lang) await user.update({ unsafeMetadata: { ...user.unsafeMetadata, lang } })
  }, [user, savedLang])
  const savedName = user?.unsafeMetadata?.reporterName as string | undefined
  const saveReporterName = useCallback(async (reporterName: string) => {
    if (user && savedName !== reporterName) {
      await user.update({ unsafeMetadata: { ...user.unsafeMetadata, reporterName } })
    }
  }, [user, savedName])
  // On sign-in, the account's language wins over this browser's.
  useEffect(() => {
    if (savedLang && savedLang !== i18n.language) {
      void i18n.changeLanguage(savedLang)
      try {
        localStorage.setItem('lang', savedLang)
      } catch {
        // not remembered on this device; the account still has it
      }
    }
  }, [savedLang, i18n])

  // The role is read for display and routing only; the API enforces it (spec NFR-08).
  const metaRole = user?.publicMetadata?.role as Role | undefined
  const state = useMemo<AuthState>(
    () => ({
      configured: true,
      isLoaded,
      isSignedIn: Boolean(isSignedIn),
      role: metaRole && (['public', ...STAFF] as string[]).includes(metaRole) ? metaRole : 'public',
      email: user?.primaryEmailAddress?.emailAddress ?? null,
      name: savedName || user?.fullName || null,
      signOut,
      saveLanguage,
      saveReporterName,
    }),
    [isLoaded, isSignedIn, metaRole, user, savedName, signOut, saveLanguage, saveReporterName],
  )

  return (
    <TokenContext.Provider value={getToken}>
      <AuthStateContext.Provider value={state}>{children}</AuthStateContext.Provider>
    </TokenContext.Provider>
  )
}

/** Must sit inside the router, so Clerk navigates with React Router (architechture.md §4.6). */
export function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate()
  if (!CLERK_KEY) {
    return (
      <TokenContext.Provider value={noToken}>
        <AuthStateContext.Provider value={DEV_STATE}>{children}</AuthStateContext.Provider>
      </TokenContext.Provider>
    )
  }
  return (
    <ClerkProvider
      publishableKey={CLERK_KEY}
      routerPush={(to) => navigate(to)}
      routerReplace={(to) => navigate(to, { replace: true })}
      signInUrl="/sign-in"
      signUpUrl="/register"
      signInFallbackRedirectUrl="/"
      signUpFallbackRedirectUrl="/"
    >
      <ClerkBridge>{children}</ClerkBridge>
    </ClerkProvider>
  )
}
