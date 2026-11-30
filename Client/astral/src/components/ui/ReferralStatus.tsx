import { useTranslation } from 'react-i18next'

import type { ReferralStatus as Status } from '../../lib/types'

/** "Provisional" while a road's owner comes only from OpenStreetMap tags or fallback rules. The
 *  dashed outline and the word carry the meaning, never colour alone. Checked roads show nothing
 *  in lists, so the tag only draws attention where a check is still missing. */
export function ReferralStatus({ status }: { status?: Status | null }) {
  const { t } = useTranslation()
  if (status !== 'PROVISIONAL') return null
  return (
    <span title={t('referral.provisionalHint')}
      className="inline-flex items-center rounded-[3px] border border-dashed border-asphalt px-1.5 text-xs font-semibold">
      {t('referral.provisional')}
    </span>
  )
}
