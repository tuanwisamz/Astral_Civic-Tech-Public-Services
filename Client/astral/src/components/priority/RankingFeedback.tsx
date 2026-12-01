import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { useApi } from '../../app/auth'
import type { FeedbackReason, RankingVote } from '../../lib/types'
import { Button } from '../ui/Button'
import { Field } from '../ui/Field'
import { ErrorBox } from '../ui/Status'
import { useToast } from '../ui/Toast'

const REASONS: FeedbackReason[] = ['HIGHER', 'LOWER', 'ACTION', 'AGENCY']

/** "Does this road's priority look right?" (judge feedback: validate the weights). The server
 *  records the rank and score the officer saw; the Admin page sums the votes. */
export function RankingFeedback({ segmentId }: { segmentId: number }) {
  const { t } = useTranslation()
  const api = useApi()
  const qc = useQueryClient()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState<FeedbackReason | null>(null)
  const [note, setNote] = useState('')
  const key = ['ranking-vote', segmentId]
  const mine = useQuery({ queryKey: key, queryFn: () => api<RankingVote | null>(`/priority/feedback/${segmentId}`) })
  const vote = useMutation({
    mutationFn: (agrees: boolean) => api<RankingVote>('/priority/feedback', {
      method: 'POST',
      body: { segment_id: segmentId, agrees, reason: agrees ? null : reason, note: agrees ? null : note.trim() || null },
    }),
    onSuccess: (saved) => {
      qc.setQueryData(key, saved)
      setOpen(false)
      toast(t('feedback.thanks'))
    },
  })
  const submit = (e: FormEvent) => { e.preventDefault(); if (reason) vote.mutate(false) }
  const start = () => { setOpen(true); setReason(mine.data?.reason ?? null); setNote(mine.data?.note ?? '') }

  return (
    <section className="mt-4 border-t border-hairline pt-4 text-sm" aria-labelledby={`feedback-${segmentId}`}>
      <p id={`feedback-${segmentId}`} className="font-medium">{t('feedback.question')}</p>
      {mine.data && !open && (
        <p className="mt-1 text-road">
          {mine.data.agrees ? t('feedback.youAgreed') : t('feedback.youDisagreed', { reason: t(`feedback.reasons.${mine.data.reason}`) })}
        </p>
      )}
      {!open && (
        <div className="mt-2 flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => vote.mutate(true)} disabled={vote.isPending}>{t('feedback.agree')}</Button>
          <Button variant="secondary" onClick={start}>{t('feedback.disagree')}</Button>
        </div>
      )}
      {open && (
        <form onSubmit={submit} className="mt-3 space-y-3 border-l-4 border-hairline pl-3">
          <fieldset>
            <legend className="font-medium">{t('feedback.why')}</legend>
            <div className="mt-1 space-y-1">
              {REASONS.map((r) => (
                <label key={r} className="flex min-h-11 items-center gap-2">
                  <input type="radio" name={`reason-${segmentId}`} value={r} checked={reason === r} onChange={() => setReason(r)} />
                  {t(`feedback.reasons.${r}`)}
                </label>
              ))}
            </div>
          </fieldset>
          <Field label={t('feedback.note')} value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} hint={t('feedback.noteHint')} />
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={!reason || vote.isPending}>{t('feedback.send')}</Button>
            <Button type="button" variant="quiet" onClick={() => setOpen(false)}>{t('referral.cancel')}</Button>
          </div>
        </form>
      )}
      {vote.isError && <div className="mt-2"><ErrorBox error={vote.error} /></div>}
    </section>
  )
}
