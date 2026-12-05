import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { formatRelative } from '../../lib/format'
import type { FeedItem, LiveSummary } from '../../lib/types'
import { HazardIcon } from '../ui/HazardIcon'

/** Re-renders every few seconds so "x min ago" labels keep moving. */
function useNow(everyMs = 5000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), everyMs)
    return () => window.clearInterval(id)
  }, [everyMs])
  return now
}

/** "● Live · updated 12 s ago": the map polls, and this shows it. */
export function LiveBadge({ updatedAt }: { updatedAt: number }) {
  const { t } = useTranslation()
  const now = useNow(1000)
  const seconds = updatedAt ? Math.max(0, Math.round((now - updatedAt) / 1000)) : null
  const ago = seconds === null ? '—' : seconds < 60 ? `${seconds} s` : formatRelative(new Date(updatedAt).toISOString(), now)
  return (
    <span className="inline-flex items-center gap-2 rounded-full border border-hairline bg-kerb px-3 py-1 text-sm" aria-live="off">
      <span className="relative inline-flex h-2.5 w-2.5">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#2E8540] opacity-60" />
        <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-[#2E8540]" />
      </span>
      <span className="font-semibold">{t('map.live')}</span>
      <span className="text-road">{t('map.updatedAgo', { ago })}</span>
    </span>
  )
}

function Stat({ label, value, tone }: { label: string; value: string | number; tone?: 'alert' }) {
  return (
    <div className="min-w-[7.5rem] shrink-0 px-3 py-1.5">
      <p className={`font-condensed text-2xl font-semibold leading-none ${tone === 'alert' ? 'text-overdue' : ''}`}>{value}</p>
      <p className="mt-0.5 text-xs text-road">{label}</p>
    </div>
  )
}

/** Perak at a glance, above the map. Real records only. Scrolls sideways on a phone. */
export function SummaryStrip({ data }: { data: LiveSummary }) {
  const { t } = useTranslation()
  useNow(30_000)
  const warnings = data.warnings.FLOOD + data.warnings.WEATHER
  return (
    <section aria-label={t('map.summary.label')}
      className="flex items-stretch divide-x divide-hairline overflow-x-auto border-b border-hairline bg-kerb">
      <Stat label={t('map.summary.openPotholes')} value={data.open.POTHOLE} />
      <Stat label={t('map.summary.openOther')} value={data.open.FALLEN_TREE + data.open.SINKHOLE} />
      <Stat label={t('map.summary.overdue')} value={data.overdue} tone={data.overdue ? 'alert' : undefined} />
      <Stat label={t('map.summary.potholes12mo')} value={data.potholes_12mo} />
      <Stat label={t('map.summary.today')} value={data.recorded_today} />
      <Stat label={t('map.summary.driveKm')} value={data.drive_km_today} />
      {data.drive_to_verify > 0 && <Stat label={t('map.summary.toVerify')} value={data.drive_to_verify} tone="alert" />}
      <Stat label={t('map.summary.warnings')} value={warnings} tone={warnings ? 'alert' : undefined} />
      <p className="flex shrink-0 items-center px-3 text-xs text-road">
        {t('map.summary.dataUpdated', { ago: formatRelative(data.data_updated_at) })}
      </p>
    </section>
  )
}

function FeedText({ item }: { item: FeedItem }) {
  const { t } = useTranslation()
  if (item.kind === 'incident') {
    const road = item.road_name ?? item.road_ref ?? t('common.unnamedRoad')
    const hazard = t(`hazard.${item.hazard_type}`)
    return (
      <>
        {t(`map.feed.${item.action}`, { hazard, road, status: item.to_status ? t(`status.${item.to_status}`).toLowerCase() : '' })}
        <span className="block text-xs text-road">{item.ref_no} · {t('map.feed.via', { source: t(`source.${item.source}`) })}</span>
      </>
    )
  }
  if (item.kind === 'warning') return <>{t('map.feed.warning', { severity: item.severity ?? '', area: item.area ?? '' })}</>
  return item.action === 'ACTIVE'
    ? <>{t('map.feed.driveActive', { km: item.km })}</>
    : <>{t('map.feed.driveEnded', { km: item.km, count: item.detections })}</>
}

function FeedIcon({ item }: { item: FeedItem }) {
  if (item.kind === 'incident') return <HazardIcon type={item.hazard_type} size={22} />
  const glyph = item.kind === 'warning' ? '!' : '▶'
  const tone = item.kind === 'warning' ? 'bg-[#C98A00] text-kerb' : 'bg-asphalt text-kerb'
  return <span aria-hidden="true" className={`grid h-[22px] w-[22px] place-items-center rounded-full text-xs font-bold ${tone}`}>{glyph}</span>
}

/** Newest first; picking one flies the map there (and opens an incident's details). */
export function LiveFeed({ items, onPick, onClose }: {
  items: FeedItem[]
  onPick: (item: FeedItem) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const now = useNow(15_000)
  return (
    <aside aria-label={t('map.feedTitle')}
      className="absolute inset-x-0 bottom-0 z-[1100] flex max-h-[45%] flex-col border-t border-hairline bg-kerb shadow-lg md:inset-x-auto md:bottom-auto md:right-0 md:top-0 md:h-full md:max-h-none md:w-80 md:border-l md:border-t-0">
      <div className="flex items-center justify-between border-b border-hairline px-4 py-2">
        <h2 className="font-semibold">{t('map.feedTitle')}</h2>
        <button type="button" onClick={onClose} className="min-h-11 px-2 text-sm underline underline-offset-4">{t('map.hideFeed')}</button>
      </div>
      {items.length === 0 ? (
        <p className="p-4 text-sm text-road">{t('map.feedEmpty')}</p>
      ) : (
        <ol className="min-h-0 flex-1 divide-y divide-hairline overflow-y-auto">
          {items.map((item, i) => (
            <li key={`${item.kind}-${item.at}-${i}`}>
              <button type="button" onClick={() => onPick(item)} disabled={item.lat === null}
                className="flex w-full items-start gap-3 px-4 py-2.5 text-left text-sm hover:bg-concrete disabled:cursor-default">
                <span className="mt-0.5 shrink-0"><FeedIcon item={item} /></span>
                <span className="min-w-0 flex-1"><FeedText item={item} /></span>
                <time dateTime={item.at} className="shrink-0 text-xs text-road">{formatRelative(item.at, now)}</time>
              </button>
            </li>
          ))}
        </ol>
      )}
    </aside>
  )
}
