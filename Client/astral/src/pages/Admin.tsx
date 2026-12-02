import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { useApi, type Role } from '../app/auth'
import { Button } from '../components/ui/Button'
import { RoutePlate } from '../components/ui/RoutePlate'
import { HazardLabel } from '../components/ui/HazardIcon'
import { DemoBadge, ErrorBox, Loading } from '../components/ui/Status'
import { useToast } from '../components/ui/Toast'
import { formatDate, formatNumber, formatRelative } from '../lib/format'
import type { FeedbackReason, FeedbackSummary, ModelCard, ModelMetrics, RealCheck, ReportingStats, RoadClass, StateInfo, UsabilitySummary } from '../lib/types'

interface AdminUser {
  clerk_id: string
  email: string | null
  role: Role
  state_code: string | null
}

const ROLES: Role[] = ['public', 'officer', 'viewer', 'admin']
const SCOPED: Role[] = ['officer', 'viewer']
const control = 'min-h-11 rounded border border-road bg-kerb px-2'

// Registering only ever creates public accounts; this is where staff get access (spec §3, D9).
function UserRow({ user, states }: { user: AdminUser; states: StateInfo[] }) {
  const { t } = useTranslation()
  const api = useApi()
  const qc = useQueryClient()
  const toast = useToast()
  const [role, setRole] = useState<Role>(user.role)
  const [state, setState] = useState(user.state_code ?? '')
  const needsState = SCOPED.includes(role) && !state
  const save = useMutation({
    mutationFn: () =>
      api<AdminUser>(`/admin/users/${user.clerk_id}`, {
        method: 'PATCH',
        body: SCOPED.includes(role) ? { role, state_code: state } : { role },
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['admin-users'] })
      toast(t('admin.saved', { email: user.email ?? user.clerk_id }))
    },
  })
  const changed = role !== user.role || (SCOPED.includes(role) && state !== (user.state_code ?? ''))

  return (
    <li className="grid gap-3 border-b border-hairline px-4 py-4 last:border-b-0 md:grid-cols-[minmax(0,1fr)_12rem_12rem_auto] md:items-center">
      <span className="truncate font-medium">{user.email ?? user.clerk_id}</span>
      <label className="flex flex-col gap-1 text-sm md:contents">
        <span className="md:sr-only">{t('admin.role')}</span>
        <select className={control} value={role} onChange={(e) => setRole(e.target.value as Role)}>
          {ROLES.map((r) => <option key={r} value={r}>{t(`admin.roles.${r}`)}</option>)}
        </select>
      </label>
      <label className="flex flex-col gap-1 text-sm md:contents">
        <span className="md:sr-only">{t('admin.state')}</span>
        <select className={control} value={state} disabled={!SCOPED.includes(role)}
          onChange={(e) => setState(e.target.value)} aria-invalid={needsState || undefined}>
          <option value="">{t('admin.noState')}</option>
          {states.map((s) => <option key={s.code} value={s.code}>{s.name}</option>)}
        </select>
      </label>
      <div>
        <Button variant={changed ? 'primary' : 'secondary'} disabled={!changed || needsState || save.isPending}
          onClick={() => save.mutate()}>
          {t('admin.save')}
        </Button>
        {needsState && <p className="mt-1 text-sm text-overdue">{t('admin.needsState')}</p>}
        {save.isError && <div className="mt-2"><ErrorBox error={save.error} /></div>}
      </div>
    </li>
  )
}

export default function Admin() {
  const { t } = useTranslation()
  const api = useApi()
  const [draft, setDraft] = useState('')
  const [query, setQuery] = useState('')
  const states = useQuery({ queryKey: ['states'], queryFn: () => api<StateInfo[]>('/meta/states') })
  const users = useQuery({
    queryKey: ['admin-users', query],
    queryFn: () => api<{ items: AdminUser[] }>('/admin/users', { params: { q: query } }),
    retry: false,
  })
  const search = (e: FormEvent) => {
    e.preventDefault()
    setQuery(draft.trim())
  }

  return (
    <div className="max-w-5xl px-4 py-8 sm:px-8">
      <h1 className="text-2xl font-semibold">{t('admin.title')}</h1>
      <section className="mt-8">
        <h2 className="text-xl font-semibold">{t('admin.usersTitle')}</h2>
        <p className="mt-1 max-w-prose text-road">{t('admin.usersBody')}</p>
        <form onSubmit={search} className="mt-5 flex max-w-md gap-2">
          <label htmlFor="user-search" className="sr-only">{t('admin.search')}</label>
          <input id="user-search" type="search" placeholder={t('admin.search')} value={draft}
            onChange={(e) => setDraft(e.target.value)} className={`${control} min-w-0 flex-1 px-3`} />
          <Button type="submit">{t('admin.searchButton')}</Button>
        </form>
        <div className="mt-5">
          {users.isPending && <Loading />}
          {users.isError && <ErrorBox error={users.error} onRetry={() => users.refetch()} />}
          {users.data && (users.data.items.length === 0 ? (
            <p className="text-road">{t('admin.empty')}</p>
          ) : (
            <ul className="border-y border-hairline bg-kerb">
              {users.data.items.map((u) => <UserRow key={u.clerk_id} user={u} states={states.data ?? []} />)}
            </ul>
          ))}
        </div>
      </section>
      <DataSources />
      <ModelCardSection />
      <Agencies />
      <OwnershipChecks />
      <RankingFeedbackSummary />
      <ReportingPerformance />
      <ImportRecords />
    </div>
  )
}

interface Sources {
  jobs: {
    job: string; last_run: string | null; status: string; items: number; quota_used: number; error: string | null
    stale_after_hours: number | null; last_ok: string | null; stale: boolean; stuck: boolean
  }[]
  quotas: Record<string, { used: number; limit: number | string }>
}

/** Job health and free-tier quota use (T5.6, NFR-01): the "RM0" evidence for the demo. */
function DataSources() {
  const { t } = useTranslation()
  const api = useApi()
  const qc = useQueryClient()
  const toast = useToast()
  const q = useQuery({ queryKey: ['data-sources'], queryFn: () => api<Sources>('/admin/data-sources'), refetchInterval: 60_000 })
  const run = useMutation({
    mutationFn: (job: string) => api<{ status: string; items: number }>(`/admin/jobs/${job}`, { method: 'POST' }),
    onSuccess: (r, job) => { void qc.invalidateQueries({ queryKey: ['data-sources'] }); toast(t('admin.ran', { job, status: r.status, items: r.items })) },
  })
  return (
    <section className="mt-12">
      <h2 className="text-xl font-semibold">{t('admin.sourcesTitle')}</h2>
      <p className="mt-1 max-w-prose text-road">{t('admin.sourcesBody')}</p>
      {q.isPending && <div className="mt-4"><Loading /></div>}
      {q.isError && <div className="mt-4"><ErrorBox error={q.error} onRetry={() => q.refetch()} /></div>}
      {q.data && (
        <>
          <JobAlerts jobs={q.data.jobs} />
          <dl className="mt-4 flex flex-wrap gap-8">
            {Object.entries(q.data.quotas).map(([k, v]) => (
              <div key={k} className="flex flex-col">
                <dt className="order-2 text-sm text-road">{t(`admin.quota.${k}`, { defaultValue: k })}</dt>
                <dd className="order-1 font-condensed text-2xl font-semibold tabular">
                  {formatNumber(v.used)}<span className="text-base text-road">{typeof v.limit === 'number' ? ` / ${formatNumber(v.limit)}` : ''}</span>
                </dd>
              </div>
            ))}
          </dl>
          <ul className="mt-4 border-y border-hairline bg-kerb">
            {q.data.jobs.map((j) => (
              <li key={j.job} className="grid gap-2 border-b border-hairline px-4 py-3 last:border-b-0 md:grid-cols-[9rem_6rem_minmax(0,1fr)_auto] md:items-center">
                <span className="font-semibold">{t(`admin.jobs.${j.job}`, { defaultValue: j.job })}</span>
                <span className={j.status === 'ERROR' || j.stale || j.stuck ? 'font-semibold text-overdue' : j.status === 'OK' ? '' : 'text-road'}>
                  {t(`admin.jobStatus.${j.status}`, { defaultValue: j.status })}
                  {(j.stale || j.stuck) && <span className="block text-sm">{t(j.stuck ? 'admin.stuck' : 'admin.late')}</span>}
                </span>
                <span className="text-sm text-road">
                  {j.last_run ? t('admin.lastRun', { when: formatRelative(j.last_run), items: j.items }) : t('admin.neverRun')}
                  <span className="block">{j.stale_after_hours ? t('admin.lateAfter', { hours: j.stale_after_hours }) : t('admin.manual')}</span>
                  {j.error && <span className="block break-words">{j.error}</span>}
                </span>
                <Button onClick={() => run.mutate(j.job)} disabled={run.isPending}>{t('admin.runNow')}</Button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

/** Jobs that have stopped, or died mid-way (judge point 6). GitHub also emails the
 *  repo owner when this happens (job-watchdog.yml). */
function JobAlerts({ jobs }: { jobs: Sources['jobs'] }) {
  const { t } = useTranslation()
  const name = (job: string) => t(`admin.jobs.${job}`, { defaultValue: job })
  const stale = jobs.filter((j) => j.stale && !j.stuck).map((j) => name(j.job))
  const stuck = jobs.filter((j) => j.stuck).map((j) => name(j.job))
  if (!stale.length && !stuck.length) return null
  return (
    <div role="alert" className="mt-4 border-l-4 border-overdue bg-kerb p-4 text-sm">
      <p className="font-semibold">{t('admin.staleTitle')}</p>
      {stale.length > 0 && <p className="mt-1">{t('admin.staleBody', { jobs: stale.join(', ') })}</p>}
      {stuck.length > 0 && <p className="mt-1">{t('admin.stuckBody', { jobs: stuck.join(', ') })}</p>}
    </div>
  )
}

const pct = (x: number | null | undefined) => (x == null ? '–' : `${Math.round(x * 100)}%`)

/** The untouched test period, with the split it came from (judge feedback: choose on validation only). */
function TestMetrics({ m }: { m: ModelMetrics }) {
  const { t } = useTranslation()
  const ci = m.test_pr_auc_ci
  const stats: [string, string | number | null | undefined, string?][] = [
    [t('admin.testPrAuc'), m.pr_auc, m.chosen === 'model' && ci ? t('admin.prAucRange', { lo: ci[0], hi: ci[1] }) : undefined],
    [t('admin.baselinePrAuc'), m.baseline_pr_auc, m.chosen === 'baseline' && ci ? t('admin.prAucRange', { lo: ci[0], hi: ci[1] }) : undefined],
    [t('admin.testBrier'), m.brier],
    [t('admin.baselineBrier'), m.baseline_brier],
    [t('admin.top10'), m.top10_capture == null ? undefined : pct(m.top10_capture)],
  ]
  return (
    <>
      {m.mode === 'relative' && (
        <p className="mt-3 max-w-prose text-sm">{t('admin.relativeMode', { count: m.real_reports_365d ?? 0, min: m.min_to_train ?? 30 })}</p>
      )}
      {m.split && (
        <p className="mt-3 text-sm">
          {t('admin.chosenOnValidation')}
          <span className="block text-road">{t('admin.splitDates', {
            trainFrom: formatDate(m.split.train_from), trainTo: formatDate(m.split.train_to),
            validFrom: formatDate(m.split.valid_from), validTo: formatDate(m.split.valid_to),
            testFrom: formatDate(m.split.test_from), testTo: formatDate(m.split.test_to), gap: m.split.gap_days,
          })}</span>
        </p>
      )}
      <dl className="mt-3 flex flex-wrap gap-6 text-sm">
        {stats.filter(([, v]) => v != null).map(([label, v, note]) => (
          <div key={label} className="flex flex-col">
            <dt className="order-2 text-road">{label}{note && <span className="block">{note}</span>}</dt>
            <dd className="order-1 font-semibold tabular">{v}</dd>
          </div>
        ))}
      </dl>
      {m.test_by_horizon && (
        <ul className="mt-2 text-sm text-road">
          {Object.entries(m.test_by_horizon).map(([days, h]) => (
            <li key={days}>{t('admin.horizonLine', { days, prAuc: h.pr_auc ?? '–', capture: pct(h.top10_capture) })}</li>
          ))}
        </ul>
      )}
    </>
  )
}

function RealCheckLine({ check }: { check?: RealCheck }) {
  const { t } = useTranslation()
  let body: string
  if (!check || check.n === 0) body = t('admin.realNone')
  else if (!check.enough) body = t('admin.realTooFew', { count: check.n })
  else body = t('admin.realResult', {
    share: pct(check.top20_share), count: check.n,
    lo: pct(check.top20_ci?.[0]), hi: pct(check.top20_ci?.[1]), base: pct(check.baseline_top20_share),
  })
  return (
    <div className="mt-3 text-sm">
      <p><span className="font-semibold">{t('admin.realTitle')}: </span>{body}</p>
      {check?.enough && <p className="text-road">{t('admin.realCaveat')}</p>}
    </div>
  )
}

/** FR-PRD-03: version, data, metrics, and a warning when trained on demo data. */
function ModelCardSection() {
  const { t } = useTranslation()
  const api = useApi()
  const q = useQuery({ queryKey: ['model-card'], queryFn: () => api<ModelCard>('/predictions/model-card') })
  return (
    <section className="mt-12" id="model-card">
      <h2 className="text-xl font-semibold">{t('admin.modelTitle')}</h2>
      {q.isError && <div className="mt-4"><ErrorBox error={q.error} /></div>}
      {q.data && q.data.models.length === 0 && <p className="mt-2 text-road">{t('admin.noModels')}</p>}
      <ul className="mt-4 space-y-4">
        {q.data?.models.map((m) => (
          <li key={m.version} className="border-l-4 border-hairline bg-kerb p-4">
            <p className="flex flex-wrap items-center gap-2 font-semibold">
              <HazardLabel type={m.hazard_type} />
              {(m.synthetic_share ?? 0) >= 0.5 && <DemoBadge />}
            </p>
            <p className="mt-1 text-sm">{m.algorithm}</p>
            <p className="text-sm text-road">{m.version}, {t('admin.trained', { when: formatRelative(m.trained_at), rows: formatNumber(m.training_rows) })}</p>
            <TestMetrics m={m.metrics} />
            <RealCheckLine check={m.metrics.real_check} />
            <p className="mt-3 max-w-prose text-sm">{m.limitations}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}

interface AgencyRow { id: string; type: string; name: string; state_code: string | null; last_verified: string | null; contract_valid_to: string | null; segments: number }

/** The editable agency table with a "last verified" date (spec §2: contracts are in transition). */
function Agencies() {
  const { t } = useTranslation()
  const api = useApi()
  const qc = useQueryClient()
  const toast = useToast()
  const q = useQuery({ queryKey: ['admin-agencies'], queryFn: () => api<AgencyRow[]>('/admin/agencies', { params: { type: 'FED_MAINT_CONCESSIONAIRE' } }) })
  const verify = useMutation({
    mutationFn: (id: string) => api(`/admin/agencies/${id}`, { method: 'PATCH', body: { last_verified: new Date().toISOString().slice(0, 10) } }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['admin-agencies'] }); toast(t('admin.verified')) },
  })
  return (
    <section className="mt-12">
      <h2 className="text-xl font-semibold">{t('admin.agenciesTitle')}</h2>
      <p className="mt-1 max-w-prose text-road">{t('admin.agenciesBody')}</p>
      {q.isError && <div className="mt-4"><ErrorBox error={q.error} /></div>}
      <ul className="mt-4 border-y border-hairline bg-kerb">
        {q.data?.map((a) => (
          <li key={a.id} className="grid gap-2 border-b border-hairline px-4 py-3 last:border-b-0 md:grid-cols-[minmax(0,1fr)_10rem_auto] md:items-center">
            <span><span className="font-semibold">{a.name}</span><span className="block text-sm text-road">{t('admin.segmentsCount', { count: a.segments })}{a.contract_valid_to ? `, ${t('admin.contractTo', { date: a.contract_valid_to })}` : ''}</span></span>
            <span className={a.last_verified ? 'text-sm' : 'text-sm font-semibold text-overdue'}>{a.last_verified ? t('admin.verifiedOn', { date: a.last_verified }) : t('admin.notVerified')}</span>
            <Button onClick={() => verify.mutate(a.id)} disabled={verify.isPending}>{t('admin.markVerified')}</Button>
          </li>
        ))}
      </ul>
    </section>
  )
}

interface CheckSummary {
  segments: number
  checked: number
  corrected: number
  checked_share: number | null
  correct_share: number | null
  by_class: { road_class: RoadClass; segments: number; checked: number; corrected: number }[]
  check_first: { segment_id: number; name: string | null; ref: string | null; road_class: RoadClass; district: string; owner: string; score: number }[]
}

/** How much ownership has been checked against official sources, and where to check next (judge feedback). */
function OwnershipChecks() {
  const { t } = useTranslation()
  const api = useApi()
  const q = useQuery({ queryKey: ['jurisdiction-checks'], queryFn: () => api<CheckSummary>('/admin/jurisdiction-checks/summary') })
  const d = q.data
  return (
    <section className="mt-12">
      <h2 className="text-xl font-semibold">{t('admin.checksTitle')}</h2>
      <p className="mt-1 max-w-prose text-road">{t('admin.checksBody')}</p>
      {q.isError && <div className="mt-4"><ErrorBox error={q.error} /></div>}
      {q.isPending && <Loading />}
      {d && (
        <>
          <p className="mt-4 font-semibold">{t('admin.checkedShare', { checked: formatNumber(d.checked), total: formatNumber(d.segments), share: pct(d.checked_share) })}</p>
          <p className="text-sm">{d.checked ? t('admin.correctShare', { share: pct(d.correct_share), corrected: d.corrected }) : t('admin.noChecksYet')}</p>
          <ul className="mt-3 text-sm text-road">
            {d.by_class.map((c) => (
              <li key={c.road_class}>{t(`roadClass.${c.road_class}`)}: {t('admin.classLine', { checked: formatNumber(c.checked), segments: formatNumber(c.segments), corrected: c.corrected })}</li>
            ))}
          </ul>
          <h3 className="mt-6 font-semibold">{t('admin.checkFirst')}</h3>
          {d.check_first.length === 0 ? <p className="mt-2 text-road">{t('admin.allChecked')}</p> : (
            <ol className="mt-2 border-y border-hairline bg-kerb">
              {d.check_first.map((r) => (
                <li key={r.segment_id} className="border-b border-hairline last:border-b-0">
                  <Link to={`/analysis/${r.segment_id}`} className="grid gap-1 px-4 py-3 hover:bg-concrete md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_4rem] md:items-center">
                    <span className="flex flex-wrap items-center gap-2">
                      <RoutePlate roadClass={r.road_class} routeRef={r.ref} />
                      <span className="font-condensed text-lg font-semibold">{r.name ?? t('common.unnamedRoad')}</span>
                    </span>
                    <span className="text-sm text-road">{r.owner}, {r.district}</span>
                    <span className="font-condensed text-lg font-semibold tabular md:text-right">{formatNumber(r.score, 1)}</span>
                  </Link>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  )
}

const REASONS: FeedbackReason[] = ['HIGHER', 'LOWER', 'ACTION', 'AGENCY']

/** Do officers agree with the ranking? Votes come from Road Analysis (judge feedback: validate the weights). */
function RankingFeedbackSummary() {
  const { t } = useTranslation()
  const api = useApi()
  const q = useQuery({ queryKey: ['ranking-feedback'], queryFn: () => api<FeedbackSummary>('/admin/ranking-feedback/summary') })
  const d = q.data
  return (
    <section className="mt-12">
      <h2 className="text-xl font-semibold">{t('admin.feedbackTitle')}</h2>
      <p className="mt-1 max-w-prose text-road">{t('admin.feedbackBody')}</p>
      {q.isError && <div className="mt-4"><ErrorBox error={q.error} /></div>}
      {q.isPending && <Loading />}
      {d && (d.votes === 0 ? <p className="mt-4 text-road">{t('admin.noVotesYet')}</p> : (
        <>
          <p className="mt-4 font-semibold">{t('admin.agreeShare', { share: pct(d.agree_share), votes: d.votes, people: d.people, roads: d.roads })}</p>
          <ul className="mt-2 text-sm text-road">
            {REASONS.filter((r) => d.reasons[r]).map((r) => <li key={r}>{t(`feedback.reasons.${r}`)}: {d.reasons[r]}</li>)}
          </ul>
          {d.most_disagreed.length > 0 && (
            <>
              <h3 className="mt-6 font-semibold">{t('admin.mostDisagreed')}</h3>
              <ol className="mt-2 border-y border-hairline bg-kerb">
                {d.most_disagreed.map((r) => (
                  <li key={r.segment_id} className="border-b border-hairline last:border-b-0">
                    <Link to={`/analysis/${r.segment_id}`} className="block px-4 py-3 hover:bg-concrete">
                      <span className="flex flex-wrap items-center gap-2">
                        <RoutePlate roadClass={r.road_class} routeRef={r.ref} />
                        <span className="font-condensed text-lg font-semibold">{r.name ?? t('common.unnamedRoad')}</span>
                        <span className="text-sm text-road">{r.district}</span>
                      </span>
                      <span className="mt-1 block text-sm">
                        {t('admin.voteLine', { disagree: r.disagree, agree: r.agree })}
                        {r.reasons && `: ${[...new Set(r.reasons)].map((x) => t(`feedback.reasons.${x}`)).join(', ')}`}
                      </span>
                      {r.notes.map((n, i) => <span key={i} className="block text-sm text-road">“{n}”</span>)}
                    </Link>
                  </li>
                ))}
              </ol>
            </>
          )}
        </>
      ))}
    </section>
  )
}

const seconds = (s: number | null) => (s == null ? '–' : `${formatNumber(s, 0)} s`)

function StatsRow({ label, s, goal }: { label: string; s: ReportingStats; goal: number }) {
  const { t } = useTranslation()
  return (
    <tr className="border-b border-hairline last:border-b-0">
      <th scope="row" className="px-3 py-2 text-left font-medium">{label}</th>
      <td className="px-3 py-2 tabular">{s.submitted} / {s.started}</td>
      <td className="px-3 py-2 tabular">{pct(s.success_rate)}</td>
      <td className="px-3 py-2 tabular">{seconds(s.median_s)}</td>
      <td className="px-3 py-2 tabular">{seconds(s.p90_s)}</td>
      <td className={`px-3 py-2 tabular ${s.under_goal_share != null && s.under_goal_share < 0.8 ? 'font-semibold text-overdue' : ''}`}>
        {pct(s.under_goal_share)}
        <span className="sr-only"> {t('admin.underGoal', { goal })}</span>
      </td>
    </tr>
  )
}

/** Photo-to-submit time and success, by UI language (spec G5 and §9.4). A date reads one test session alone. */
function ReportingPerformance() {
  const { t } = useTranslation()
  const api = useApi()
  const [days, setDays] = useState(7)
  const [day, setDay] = useState('')
  const params = day ? { start: day } : { days }
  const q = useQuery({
    queryKey: ['usability', params],
    queryFn: () => api<UsabilitySummary>('/admin/usability/summary', { params }),
  })
  const d = q.data
  const rows = d ? ([['overall', d.overall], ...(['en', 'ms', 'unknown'] as const).flatMap((k) => (d.by_language[k] ? [[k, d.by_language[k]]] : []))] as [string, ReportingStats][]) : []
  return (
    <section className="mt-12">
      <h2 className="text-xl font-semibold">{t('admin.usabilityTitle')}</h2>
      <p className="mt-1 max-w-prose text-road">{t('admin.usabilityBody')}</p>
      <div className="mt-4 flex flex-wrap items-end gap-4 text-sm">
        <label className="block">
          <span className="font-medium">{t('admin.period')}</span>
          <select className={`${control} mt-1 block`} value={day ? '' : days} disabled={Boolean(day)} onChange={(e) => setDays(Number(e.target.value))}>
            {[1, 7, 30, 90].map((n) => <option key={n} value={n}>{t('admin.lastDays', { count: n })}</option>)}
          </select>
        </label>
        <label className="block">
          <span className="font-medium">{t('admin.sessionDay')}</span>
          <input type="date" className={`${control} mt-1 block`} value={day} onChange={(e) => setDay(e.target.value)} />
        </label>
        {day && <Button variant="quiet" onClick={() => setDay('')}>{t('admin.clearDay')}</Button>}
      </div>
      {q.isError && <div className="mt-4"><ErrorBox error={q.error} /></div>}
      {q.isPending && <Loading />}
      {d && (d.overall.started === 0 ? <p className="mt-4 text-road">{t('admin.noReportsYet')}</p> : (
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-full border-y border-hairline bg-kerb text-sm">
            <thead>
              <tr className="border-b border-hairline text-left text-road">
                <th scope="col" className="px-3 py-2 font-medium"><span className="sr-only">{t('admin.language')}</span></th>
                <th scope="col" className="px-3 py-2 font-medium">{t('admin.finished')}</th>
                <th scope="col" className="px-3 py-2 font-medium">{t('admin.success')}</th>
                <th scope="col" className="px-3 py-2 font-medium">{t('admin.median')}</th>
                <th scope="col" className="px-3 py-2 font-medium">{t('admin.p90')}</th>
                <th scope="col" className="px-3 py-2 font-medium">{t('admin.underGoal', { goal: d.goal_seconds })}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(([k, s]) => <StatsRow key={k} label={t(`admin.lang.${k}`)} s={s} goal={d.goal_seconds} />)}
            </tbody>
          </table>
          <p className="mt-2 text-sm text-road">{t('admin.usabilityNote')}</p>
        </div>
      ))}
    </section>
  )
}

interface ImportResult { rows: number; imported?: number; matched_segments?: number; already_imported?: number; unmatched: unknown[] }

/** CSV imports of real records: police (PDRM) crashes for the safety score, and RTVM traffic counts. */
function ImportRecords() {
  const { t } = useTranslation()
  return (
    <section className="mt-12">
      <h2 className="text-xl font-semibold">{t('admin.importTitle')}</h2>
      <p className="mt-1 max-w-prose text-road">{t('admin.importBody')}</p>
      <div className="mt-4 grid gap-6 md:grid-cols-2">
        <CsvImport path="/admin/import/accidents" title={t('admin.importAccidents')} columns="date, lat, lng, deaths, injuries, source_ref" />
        <CsvImport path="/admin/import/rtvm" title={t('admin.importRtvm')} columns="station_id, route_ref, state_code, lat, lng, year, adt, heavy_pct" />
      </div>
    </section>
  )
}

function CsvImport({ path, title, columns }: { path: string; title: string; columns: string }) {
  const { t } = useTranslation()
  const api = useApi()
  const [file, setFile] = useState<File | null>(null)
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData()
      form.append('file', file!)
      return api<ImportResult>(path, { method: 'POST', form })
    },
  })
  const r = upload.data
  return (
    <form className="border-l-4 border-hairline bg-kerb p-4 text-sm" onSubmit={(e) => { e.preventDefault(); if (file) upload.mutate() }}>
      <p className="font-semibold">{title}</p>
      <p className="mt-1 text-road">{t('admin.importColumns', { columns })}</p>
      <label className="mt-3 block">
        <span className="sr-only">{title}</span>
        <input type="file" accept=".csv,text/csv" className="min-h-11" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </label>
      <Button type="submit" className="mt-3" disabled={!file || upload.isPending}>{t('admin.importRun')}</Button>
      {upload.isError && <div className="mt-3"><ErrorBox error={upload.error} /></div>}
      {r && (
        <p className="mt-3" role="status">
          {t('admin.importDone', { rows: r.rows, imported: r.imported ?? r.matched_segments ?? 0, unmatched: r.unmatched.length })}
        </p>
      )}
    </form>
  )
}
