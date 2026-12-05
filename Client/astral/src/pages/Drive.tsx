import 'leaflet/dist/leaflet.css'

import { type RefObject, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { CircleMarker, MapContainer, Polyline, TileLayer, useMap } from 'react-leaflet'

import { useApi } from '../app/auth'
import { Button } from '../components/ui/Button'
import { buttonClass } from '../components/ui/buttonClass'
import { useToast } from '../components/ui/Toast'
import { ApiError } from '../lib/api'
import { grabFrame, metresBetween } from '../lib/frame'
import type { HazardType } from '../lib/hazards'
import type { DriveFrameResult } from '../lib/types'

const TILE_URL: string = import.meta.env.VITE_MAP_TILE_URL ?? 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const FRAME_EVERY_M = 25 // one frame per 25 m driven
const BATCH = 6 // frames per AI check (the server's MAX_FRAMES)
const MAX_BUFFER = 12 // frames waiting while a check is in flight; more are skipped, not queued forever
const FLUSH_AFTER_MS = 20_000 // send a part batch when driving slowly
const GOOD_GPS_M = 30
const JITTER_M = 5 // ignore GPS wobble smaller than this when parked
const STILL_MS = 1 // m/s: below this the car is treated as stopped
const FRAME_SIDE = 960 // auto frames; the manual button sends 1280

type Fix = { lat: number; lng: number; accuracy: number; speed: number | null; at: number }
type Pending = { blob: Blob; meta: { lat: number; lng: number; accuracy_m: number; captured_at: string } }
type Found = { key: string; text: string; lat: number; lng: number }
type Budget = { used: number; limit: number }

function Follow({ at }: { at: [number, number] | null }) {
  const map = useMap()
  useEffect(() => {
    if (at) map.setView(at, Math.max(map.getZoom(), 16), { animate: false })
  }, [map, at])
  return null
}

/** Camera preview that keeps running for the whole drive. */
function useCamera(video: RefObject<HTMLVideoElement | null>) {
  const [state, setState] = useState<'starting' | 'live' | 'denied' | 'unavailable' | 'insecure'>(
    () => (!window.isSecureContext ? 'insecure' : 'getUserMedia' in (navigator.mediaDevices ?? {}) ? 'starting' : 'unavailable'),
  )
  useEffect(() => {
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) return
    let stream: MediaStream | null = null
    let cancelled = false
    navigator.mediaDevices
      .getUserMedia({ video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false })
      .then(async (s) => {
        if (cancelled) { s.getTracks().forEach((tr) => tr.stop()); return }
        stream = s
        if (video.current) {
          video.current.srcObject = s
          await video.current.play().catch(() => {})
        }
        setState('live')
      })
      .catch((err: unknown) => {
        if (!cancelled) setState(err instanceof DOMException && err.name === 'NotAllowedError' ? 'denied' : 'unavailable')
      })
    return () => {
      cancelled = true
      stream?.getTracks().forEach((tr) => tr.stop())
    }
  }, [video])
  return state
}

export default function Drive() {
  const { t } = useTranslation()
  const api = useApi()
  const toast = useToast()
  const video = useRef<HTMLVideoElement>(null)
  const camera = useCamera(video)

  const [phase, setPhase] = useState<'idle' | 'starting' | 'driving' | 'done'>('idle')
  const [fix, setFix] = useState<Fix | null>(null)
  const [gpsError, setGpsError] = useState<'denied' | 'unavailable' | null>(() => ('geolocation' in navigator ? null : 'unavailable'))
  const [distance, setDistance] = useState(0)
  const [checked, setChecked] = useState(0)
  const [found, setFound] = useState<Found[]>([])
  const [budget, setBudget] = useState<Budget | null>(null)
  const [aiOff, setAiOff] = useState(false)
  const [aiError, setAiError] = useState(false)
  const [sending, setSending] = useState(false)
  const [moving, setMoving] = useState(false)
  const [trail, setTrail] = useState<[number, number][]>([])
  const [summary, setSummary] = useState<{ distance_m: number; frames_checked: number; detections: number } | null>(null)

  // Mutable drive state the GPS callback reads without re-subscribing.
  const drive = useRef({
    id: null as string | null,
    last: null as [number, number] | null, // last trail point [lat, lng]
    sinceFrame: 0,
    pendingTrail: [] as [number, number][], // [lng, lat] not yet sent
    lastSent: null as [number, number] | null, // [lng, lat]
    buffer: [] as Pending[],
    sending: false,
    aiOff: false,
    grabbing: false,
  })
  const wakeLock = useRef<{ release: () => Promise<void> } | null>(null)

  const hazardName = (h: HazardType | null) => (h ? t(`hazard.${h}`) : '')

  async function flush(force = false) {
    const d = drive.current
    if (!d.id || d.sending) return
    const frames = d.aiOff ? [] : d.buffer.splice(0, BATCH)
    const trailPart = [...(d.lastSent ? [d.lastSent] : []), ...d.pendingTrail]
    if (!frames.length && trailPart.length < 2 && !force) return
    d.pendingTrail = []
    if (trailPart.length) d.lastSent = trailPart[trailPart.length - 1]
    const form = new FormData()
    frames.forEach((f, i) => form.append('images', f.blob, `f${i}.${f.blob.type === 'image/webp' ? 'webp' : 'jpg'}`))
    form.append('meta', JSON.stringify({ frames: frames.map((f) => f.meta), trail: trailPart }))
    d.sending = true
    setSending(frames.length > 0)
    try {
      const r = await api<{ results: DriveFrameResult[]; budget: Budget }>(`/drive/sessions/${d.id}/frames`, { form })
      setBudget(r.budget)
      setAiError(false)
      setChecked((n) => n + frames.length)
      const kept = r.results.filter((x) => x.outcome !== 'none')
      if (kept.length) {
        setFound((list) => [
          ...kept.map((x) => ({
            key: `${x.index}-${Date.now()}-${x.ref_no ?? ''}`,
            text: t(`drive.outcome.${x.outcome}`, { hazard: hazardName(x.hazard_type), ref: x.ref_no ?? '' }),
            lat: frames[x.index].meta.lat,
            lng: frames[x.index].meta.lng,
          })),
          ...list,
        ].slice(0, 30))
        for (const x of kept) if (x.outcome === 'created') toast(t('drive.outcome.created', { hazard: hazardName(x.hazard_type), ref: x.ref_no }))
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === 'AI_BUDGET') {
        d.aiOff = true
        setAiOff(true)
        d.buffer = []
      } else {
        setAiError(true)
      }
    } finally {
      d.sending = false
      setSending(false)
    }
  }

  async function captureAuto(at: Fix) {
    const d = drive.current
    if (d.aiOff || d.grabbing || !video.current || camera !== 'live' || d.buffer.length >= MAX_BUFFER) return
    d.grabbing = true
    try {
      const blob = await grabFrame(video.current, FRAME_SIDE, 0.8)
      d.buffer.push({ blob, meta: { lat: at.lat, lng: at.lng, accuracy_m: Math.round(at.accuracy), captured_at: new Date(at.at).toISOString() } })
      if (d.buffer.length >= BATCH) void flush()
    } catch {
      // a dropped frame is fine; the next one comes 25 m later
    } finally {
      d.grabbing = false
    }
  }

  // GPS for the whole page; frames and the trail only while driving.
  useEffect(() => {
    if (!('geolocation' in navigator)) return
    const id = navigator.geolocation.watchPosition(
      (p) => {
        const next: Fix = { lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy, speed: p.coords.speed, at: p.timestamp }
        setFix(next)
        setGpsError(null)
        const d = drive.current
        if (!d.id || next.accuracy > GOOD_GPS_M) return
        const here: [number, number] = [next.lat, next.lng]
        if (!d.last) {
          d.last = here
          d.pendingTrail.push([next.lng, next.lat])
          setTrail((tr) => [...tr, here])
          return
        }
        const stopped = next.speed !== null && next.speed < STILL_MS
        const step = metresBetween(d.last, here)
        setMoving(!stopped && step >= JITTER_M)
        if (stopped || step < JITTER_M) return
        d.last = here
        d.pendingTrail.push([next.lng, next.lat])
        d.sinceFrame += step
        setDistance((m) => m + step)
        setTrail((tr) => [...tr.slice(-2000), here])
        if (d.sinceFrame >= FRAME_EVERY_M) {
          d.sinceFrame = 0
          void captureAuto(next)
        }
      },
      (err) => setGpsError(err.code === err.PERMISSION_DENIED ? 'denied' : 'unavailable'),
      { enableHighAccuracy: true, maximumAge: 0, timeout: 20_000 },
    )
    return () => navigator.geolocation.clearWatch(id)
    // captureAuto reads refs and the camera state; re-subscribing GPS on every render would drop fixes.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [camera])

  // Slow driving: send a part batch (and the trail) every so often.
  useEffect(() => {
    if (phase !== 'driving') return
    const id = window.setInterval(() => { void flush() }, FLUSH_AFTER_MS)
    return () => window.clearInterval(id)
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [phase])

  async function start() {
    setPhase('starting')
    try {
      const r = await api<{ id: string; budget: Budget }>('/drive/sessions', { method: 'POST' })
      Object.assign(drive.current, { id: r.id, last: null, sinceFrame: 0, pendingTrail: [], lastSent: null, buffer: [], aiOff: r.budget.used >= r.budget.limit })
      setBudget(r.budget)
      setAiOff(r.budget.used >= r.budget.limit)
      setDistance(0); setChecked(0); setFound([]); setTrail([]); setSummary(null)
      setPhase('driving')
      try {
        wakeLock.current = await (navigator as Navigator & { wakeLock?: { request: (t: 'screen') => Promise<{ release: () => Promise<void> }> } })
          .wakeLock?.request('screen') ?? null
      } catch {
        // the screen may dim; the drive still works while the page is open
      }
    } catch (err) {
      setPhase('idle')
      toast(err instanceof ApiError ? err.message : String(err))
    }
  }

  async function end() {
    const d = drive.current
    if (!d.id) return
    while (d.sending) await new Promise((r) => setTimeout(r, 200))
    await flush(true)
    try {
      setSummary(await api(`/drive/sessions/${d.id}/end`, { method: 'POST' }))
    } catch {
      // the drive is kept as it is; the server marks it inactive after a few minutes
    }
    d.id = null
    setPhase('done')
    void wakeLock.current?.release().catch(() => {})
    wakeLock.current = null
  }

  async function markPothole() {
    const d = drive.current
    if (!d.id || !video.current || !fix) return
    try {
      const blob = await grabFrame(video.current, 1280, 0.85)
      const form = new FormData()
      form.append('image', blob, blob.type === 'image/webp' ? 'm.webp' : 'm.jpg')
      form.append('lat', String(fix.lat))
      form.append('lng', String(fix.lng))
      form.append('accuracy_m', String(Math.round(fix.accuracy)))
      const r = await api<{ outcome: string; ref_no: string }>(`/drive/sessions/${d.id}/manual`, { form })
      const text = t(r.outcome === 'created' ? 'drive.manualSaved' : 'drive.manualConfirmed', { ref: r.ref_no })
      toast(text)
      setFound((list) => [{ key: `m-${Date.now()}`, text, lat: fix.lat, lng: fix.lng }, ...list].slice(0, 30))
    } catch (err) {
      toast(err instanceof ApiError ? err.message : String(err))
    }
  }

  // Leaving the page ends nothing on the server; release the screen lock at least.
  useEffect(() => () => { void wakeLock.current?.release().catch(() => {}) }, [])

  const gpsText = gpsError ? t(`drive.gps.${gpsError}`)
    : !fix ? t('drive.gps.waiting')
    : fix.accuracy <= GOOD_GPS_M ? t('drive.gps.ok', { m: Math.round(fix.accuracy) })
    : t('drive.gps.coarse', { m: Math.round(fix.accuracy) })
  const status = aiOff ? t('drive.status.aiOff') : aiError ? t('drive.status.aiError')
    : sending ? t('drive.status.sending') : moving ? t('drive.status.scanning') : t('drive.status.paused')
  const here: [number, number] | null = fix ? [fix.lat, fix.lng] : null
  const canMark = phase === 'driving' && camera === 'live' && Boolean(fix) && (fix?.accuracy ?? 99) <= 50

  return (
    <div className="mx-auto max-w-5xl p-4 md:p-6">
      <h1 className="text-2xl font-semibold">{t('drive.title')}</h1>
      <p className="mt-1 max-w-prose text-road">{t('drive.intro')}</p>
      <p role="note" className="mt-3 border-l-4 border-marking bg-kerb py-2 pl-3 text-sm font-medium">{t('drive.safety')}</p>

      <div className="mt-4 grid gap-4 md:grid-cols-[3fr_2fr]">
        <div>
          <div className="relative aspect-video w-full overflow-hidden rounded border-2 border-asphalt bg-asphalt">
            <video ref={video} playsInline muted autoPlay aria-label={t('report.camera.preview')} className="h-full w-full object-cover" />
            {camera !== 'live' && (
              <div role="alert" className="absolute inset-0 grid place-items-center p-6 text-center text-kerb">
                {camera === 'starting' ? t('report.camera.starting') : (
                  <div>
                    <p className="text-lg font-semibold">{t(`report.camera.${camera}Title`)}</p>
                    <p className="mt-1 text-sm text-kerb/80">{t(`report.camera.${camera}Body`)}</p>
                  </div>
                )}
              </div>
            )}
            {phase === 'driving' && (
              <p className="absolute left-2 top-2 rounded bg-asphalt/80 px-2 py-1 text-xs text-kerb">{status}</p>
            )}
          </div>
          <p className="mt-2 text-sm text-road">{gpsText}</p>

          {phase === 'driving' ? (
            <div className="mt-3 grid gap-3 sm:grid-cols-[2fr_1fr]">
              <button type="button" onClick={() => void markPothole()} disabled={!canMark}
                className="flex min-h-20 items-center justify-center rounded border-2 border-asphalt bg-marking text-2xl font-semibold text-asphalt disabled:opacity-60">
                {t('drive.pothole')}
              </button>
              <Button onClick={() => void end()}>{t('drive.end')}</Button>
              <p className="text-xs text-road sm:col-span-2">{t('drive.potholeHint')}</p>
            </div>
          ) : (
            <div className="mt-3">
              <Button variant="primary" className="min-h-14 w-full text-lg" onClick={() => void start()}
                disabled={phase === 'starting' || camera !== 'live' || Boolean(gpsError)}>
                {phase === 'starting' ? t('drive.starting') : t('drive.start')}
              </Button>
              <p className="mt-2 text-xs text-road">{t('drive.wakeLock')}</p>
            </div>
          )}

          {summary && (
            <div role="status" className="mt-4 rounded border border-hairline bg-kerb p-3">
              <p className="font-semibold">
                {t('drive.ended', { km: (summary.distance_m / 1000).toFixed(1), frames: summary.frames_checked, found: summary.detections })}
              </p>
              <p className="mt-1 text-sm text-road">{t('drive.verifyHint')}</p>
              <Link to="/map?source=DRIVE" className={buttonClass('secondary', 'mt-3')}>{t('drive.openMap')}</Link>
            </div>
          )}
        </div>

        <div className="space-y-4">
          <dl className="grid grid-cols-2 gap-2">
            {[
              [t('drive.stats.distance'), `${(distance / 1000).toFixed(2)} km`],
              [t('drive.stats.checked'), checked],
              [t('drive.stats.found'), found.length],
              [t('drive.stats.budget'), budget ? Math.max(0, budget.limit - budget.used) : '—'],
            ].map(([label, value]) => (
              <div key={String(label)} className="rounded border border-hairline bg-kerb p-2">
                <dt className="text-xs text-road">{label}</dt>
                <dd className="font-condensed text-2xl font-semibold">{value}</dd>
              </div>
            ))}
          </dl>
          <div className="h-56 overflow-hidden rounded border border-hairline">
            <MapContainer center={here ?? [4.6, 101.08]} zoom={16} className="h-full w-full" zoomControl={false} attributionControl={false}>
              <TileLayer url={TILE_URL} />
              <Follow at={phase === 'driving' ? here : null} />
              {trail.length > 1 && <Polyline positions={trail} pathOptions={{ color: '#1F6FB2', weight: 5 }} />}
              {found.map((f) => <CircleMarker key={f.key} center={[f.lat, f.lng]} radius={7} pathOptions={{ color: '#B3261E', fillOpacity: 0.9 }} />)}
              {here && <CircleMarker center={here} radius={6} pathOptions={{ color: '#2E3236', fillColor: '#F5C400', fillOpacity: 1 }} />}
            </MapContainer>
          </div>
          <section aria-label={t('drive.recent')}>
            <h2 className="font-semibold">{t('drive.recent')}</h2>
            {found.length === 0 ? <p className="mt-1 text-sm text-road">{t('drive.none')}</p> : (
              <ul className="mt-1 divide-y divide-hairline text-sm">
                {found.map((f) => <li key={f.key} className="py-1.5">{f.text}</li>)}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  )
}
