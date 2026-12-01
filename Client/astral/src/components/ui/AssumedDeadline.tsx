import { useQuery } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useApi } from '../../app/auth'
import type { MetaConfig, RoadClass } from '../../lib/types'

/** "(assumed)" after a repair deadline whose hours the owning agency hasn't confirmed yet
 *  (services/sla.py SLA_RULES). Hover, focus or tap says where the figure comes from. */
export function AssumedDeadline({ roadClass }: { roadClass: RoadClass | null | undefined }) {
  const { t } = useTranslation()
  const api = useApi()
  const id = useId()
  const [open, setOpen] = useState(false)
  const config = useQuery({ queryKey: ['config'], queryFn: () => api<MetaConfig>('/meta/config'), staleTime: 300_000 })
  const rule = roadClass ? config.data?.sla_rules?.[roadClass] : undefined
  if (!rule?.assumed) return null
  return (
    <span className="relative ml-1 inline-block">
      <button type="button" aria-describedby={open ? id : undefined} aria-expanded={open}
        onClick={() => setOpen((o) => !o)} onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}
        onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
        onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}
        className="cursor-help text-road underline decoration-dotted underline-offset-4">
        {t('deadline.assumed')}
      </button>
      {open && (
        <span id={id} role="tooltip"
          className="absolute top-full left-0 z-[1600] mt-1 w-64 rounded bg-asphalt px-3 py-2 text-left text-sm font-normal text-kerb shadow-lg">
          {t(`deadline.basis.${roadClass}`)}
        </span>
      )}
    </span>
  )
}
