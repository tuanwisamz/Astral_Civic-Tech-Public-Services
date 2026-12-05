import { useTranslation } from 'react-i18next'

import type { Component, PriorityItem } from '../../lib/types'
import { COMPONENT_COLORS } from './colors'

/** The score shown as a sum of visible parts (spec §9.2 Conceptual model). */
export function BreakdownBar({ item }: { item: PriorityItem }) {
  const { t } = useTranslation()
  const parts = Object.entries(item.components) as [Component, PriorityItem['components'][Component]][]
  const label = parts.map(([k, c]) => `${t(`priority.components.${k}`)} ${c.contribution.toFixed(1)}`).join(', ')
  return (
    <div className="flex h-3 w-full max-w-44 gap-px overflow-hidden rounded-sm bg-concrete" role="img" aria-label={label} title={label}>
      {parts.map(([k, c]) => (
        <div key={k} style={{ width: `${c.contribution}%`, background: COMPONENT_COLORS[k] }}
          className={c.estimated ? 'opacity-50' : ''} />
      ))}
    </div>
  )
}
