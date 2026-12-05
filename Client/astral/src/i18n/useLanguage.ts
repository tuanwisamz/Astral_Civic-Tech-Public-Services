import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'

import { useAuthState } from '../app/auth'

/** Switches the language here, in this browser, and on the account when signed in. */
export function useLanguage() {
  const { i18n } = useTranslation()
  const auth = useAuthState()
  const setLanguage = useCallback((lang: string) => {
    void i18n.changeLanguage(lang)
    try {
      localStorage.setItem('lang', lang)
    } catch {
      // Not remembered in private mode; the switch still works for this visit.
    }
    if (auth.isSignedIn) void auth.saveLanguage(lang).catch(() => {})
  }, [i18n, auth])
  return [i18n.language === 'ms' ? 'ms' : 'en', setLanguage] as const
}
