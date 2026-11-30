import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { useApi } from '../../app/auth'
import { formatDate } from '../../lib/format'
import type { Agency, OwnershipCheck as Check, ReferralStatus as Status } from '../../lib/types'
import { Button } from '../ui/Button'
import { Field } from '../ui/Field'
import { ReferralStatus } from '../ui/ReferralStatus'
import { ErrorBox } from '../ui/Status'
import { useToast } from '../ui/Toast'

// Stored in English whatever the UI language, so the Admin summary and exports read the same.
const SOURCES = {
  register: 'JKR road register',
  stateList: 'State road list',
  councilMap: 'Council boundary map',
  siteVisit: 'Site visit',
  other: 'Other',
} as const
type Source = keyof typeof SOURCES
const control = 'mt-1 block min-h-11 w-full rounded border border-road bg-kerb px-2'

/** Provisional until checked (judge feedback): officers confirm the computed owner against an
 *  authoritative source, or correct it. The server limits officers to roads in their own area. */
export function OwnershipCheck({ segmentId, status, check, basis, canEdit }: {
  segmentId: number; status: Status; check?: Check | null; basis?: string; canEdit: boolean
}) {
  const { t } = useTranslation()
  const api = useApi()
  const qc = useQueryClient()
  const toast = useToast()
  const [current, setCurrent] = useState(status)
  const [mode, setMode] = useState<'confirm' | 'correct' | null>(null)
  const [source, setSource] = useState<Source | ''>('')
  const [note, setNote] = useState('')
  const [owner, setOwner] = useState('')
  const [maintainer, setMaintainer] = useState('')
  const agencies = useQuery({
    queryKey: ['agencies-for-assign'], queryFn: () => api<Agency[]>('/meta/agencies'),
    staleTime: 300_000, enabled: mode === 'correct',
  })
  const evidence = source ? (note.trim() && mode === 'confirm' ? `${SOURCES[source]}: ${note.trim()}` : SOURCES[source]) : ''
  const done = (message: string) => {
    setCurrent('CONFIRMED')
    setMode(null)
    for (const key of ['map-segments', 'priority', 'dashboard', 'segment']) void qc.invalidateQueries({ queryKey: [key] })
    toast(message)
  }
  const save = useMutation({
    mutationFn: () => mode === 'confirm'
      ? api(`/jurisdiction/${segmentId}/confirm`, { method: 'POST', body: { evidence } })
      : api('/admin/jurisdiction-overrides', {
        method: 'POST',
        body: { segment_id: segmentId, owner_agency_id: owner || null, maintainer_agency_id: maintainer || null, reason: note.trim(), evidence },
      }),
    onSuccess: () => done(mode === 'confirm' ? t('referral.confirmed') : t('referral.corrected')),
  })
  const ready = source !== '' && (mode === 'confirm'
    ? source !== 'other' || note.trim().length >= 3
    : note.trim().length >= 3 && Boolean(owner || maintainer))
  const submit = (e: FormEvent) => { e.preventDefault(); if (ready) save.mutate() }
  const open = (m: 'confirm' | 'correct') => { setMode(m); setSource(''); setNote(''); setOwner(''); setMaintainer('') }

  return (
    <section className="mt-4 text-sm">
      {current === 'PROVISIONAL' ? (
        <p><ReferralStatus status="PROVISIONAL" /> <span className="text-road">{t(basis === 'RULE' ? 'referral.provisionalRule' : 'referral.provisionalBody')}</span></p>
      ) : (
        <p className="text-road">
          {check?.evidence
            ? t(check.action === 'CORRECTED' ? 'referral.correctedAgainst' : 'referral.checkedAgainst', { evidence: check.evidence, date: formatDate(check.checked_at) })
            : t('referral.checked')}
        </p>
      )}
      {canEdit && mode === null && (
        <div className="mt-3 flex flex-wrap gap-2">
          {current === 'PROVISIONAL' && <Button variant="primary" onClick={() => open('confirm')}>{t('referral.confirm')}</Button>}
          <Button variant="secondary" onClick={() => open('correct')}>{t('referral.correct')}</Button>
        </div>
      )}
      {canEdit && mode !== null && (
        <form onSubmit={submit} className="mt-3 space-y-3 border-l-4 border-hairline pl-3">
          <label className="block">
            <span className="font-medium">{t('referral.source')}</span>
            <select className={control} value={source} onChange={(e) => setSource(e.target.value as Source | '')} required>
              <option value="">{t('referral.chooseSource')}</option>
              {(Object.keys(SOURCES) as Source[]).map((k) => <option key={k} value={k}>{t(`referral.sources.${k}`)}</option>)}
            </select>
          </label>
          {mode === 'correct' && (
            <>
              {agencies.isError && <ErrorBox error={agencies.error} />}
              <label className="block">
                <span className="font-medium">{t('drawer.owner')}</span>
                <select className={control} value={owner} onChange={(e) => setOwner(e.target.value)}>
                  <option value="">{t('referral.keep')}</option>
                  {agencies.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
              </label>
              <label className="block">
                <span className="font-medium">{t('drawer.maintainer')}</span>
                <select className={control} value={maintainer} onChange={(e) => setMaintainer(e.target.value)}>
                  <option value="">{t('referral.keep')}</option>
                  {agencies.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
              </label>
            </>
          )}
          <Field label={mode === 'confirm' ? t('referral.note') : t('referral.whatWasWrong')} value={note}
            onChange={(e) => setNote(e.target.value)} maxLength={250}
            hint={mode === 'confirm' ? t('referral.noteHint') : t('referral.correctHint')} />
          {save.isError && <ErrorBox error={save.error} />}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={!ready || save.isPending}>{mode === 'confirm' ? t('referral.saveConfirm') : t('referral.saveCorrect')}</Button>
            <Button type="button" variant="quiet" onClick={() => setMode(null)}>{t('referral.cancel')}</Button>
          </div>
        </form>
      )}
    </section>
  )
}
