import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { useLanguage } from '../i18n/useLanguage'
import { buttonClass } from './ui/buttonClass'

/** EN / BM switch (T8.5). The button names the language you switch to, in that language. */
export function LanguageToggle({ className = '' }: { className?: string }) {
  const { t, i18n } = useTranslation()
  const [lang, setLanguage] = useLanguage()
  const next = lang === 'ms' ? 'en' : 'ms'

  useEffect(() => {
    document.documentElement.lang = i18n.language
  }, [i18n.language])

  return (
    <button type="button" onClick={() => setLanguage(next)} lang={next} className={buttonClass('quiet', `px-2 ${className}`)}
      aria-label={t('common.language')}>
      <span aria-hidden="true">{t('common.languageShort')}</span>
    </button>
  )
}
