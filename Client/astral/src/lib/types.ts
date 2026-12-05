// Response shapes from the API (spec-api.md §4). Replace with openapi-typescript output once
// it supports TypeScript 7 (plan §2).
import type { Factor } from './factors'
import type { HazardType, IncidentStatus } from './hazards'

export type RoadClass = 'FEDERAL' | 'STATE' | 'MUNICIPAL' | 'EXPRESSWAY' | 'UNKNOWN'
export type RiskLevel = 'LOW' | 'MEDIUM' | 'HIGH' | 'VERY_HIGH'

export interface StateInfo {
  code: string
  name: string
  federal_zone: string
}

export interface District {
  id: string
  name: string
  state: string
}

export interface TopRoad {
  segment_id: number
  name: string | null
  ref: string | null
  road_class: RoadClass
  district: string
  owner: string
  maintainer: string
  score: number
  recommended_action: string | null
  refer_to: string[]
  referral_status: ReferralStatus
}

/** PROVISIONAL until an officer checks the ownership against an authoritative source (migration 0010). */
export type ReferralStatus = 'PROVISIONAL' | 'CONFIRMED'

export interface OwnershipCheck { action: 'CONFIRMED' | 'CORRECTED'; evidence: string | null; checked_at: string | null }

export interface DashboardSummary {
  scope: { state: string | null; state_name: string | null; district: string | null; district_name: string | null }
  open_incidents: Record<HazardType, number>
  overdue_sla: number
  active_warnings: number
  high_risk_segments: number
  top_roads: TopRoad[]
}

export interface IncidentProps {
  id: string
  ref_no: string
  hazard_type: HazardType
  severity: number
  status: IncidentStatus
  source: string
  confirmations: number
  segment_id: number
  road_name: string | null
  road_ref: string | null
  road_class: RoadClass
  district: string | null
  owner: string
  maintainer: string
  referral_status: ReferralStatus
  sla_due_at: string | null
  sla_overdue: boolean
  is_synthetic: boolean
  reported_at: string
  refer_to?: string[]
  allowed_next?: IncidentStatus[]
  description?: string | null
  source_url?: string | null
  has_photo?: boolean
  assigned_agency?: string | null
  ai_suggested?: boolean
  /** Where a public report was made (U3b). Staff only; the name is for officers and admins only. */
  reporter_name?: string | null
  address?: string | null
  landmark?: string | null
  gps?: { lat: number; lng: number; accuracy_m: number } | null
  captured_at?: string | null
}

export interface Feature<G, P> {
  type: 'Feature'
  geometry: G
  properties: P
}

export interface FeatureCollection<G, P> {
  type: 'FeatureCollection'
  features: Feature<G, P>[]
  meta?: { count: number; truncated: boolean; updated_at?: string | null }
}

export type Point = { type: 'Point'; coordinates: [number, number] }
export type LineString = { type: 'LineString'; coordinates: [number, number][] }
export type Polygonal = { type: 'Polygon' | 'MultiPolygon'; coordinates: unknown }

export interface SegmentProps {
  segment_id: number
  name: string | null
  ref: string | null
  road_class: RoadClass
  district: string
  owner: string
  maintainer: string
  referral_status: ReferralStatus
}

export interface PredictionProps {
  segment_id: number
  name: string | null
  hazard_type: HazardType
  horizon_days: number
  probability: number
  risk_level: RiskLevel
  top_factors: Factor[]
  trained_on_demo_data: boolean
  model_version: string
  /** Rule-based mode: probability is the road's percentile across Perak, not a chance. */
  relative?: boolean
}

export interface WarningProps {
  id: string
  kind: string
  severity: string
  area: string
  valid_from: string | null
  valid_to: string | null
}

export type Component = 'safety' | 'usage' | 'severity' | 'predicted' | 'recurrence' | 'criticality' | 'sla'

export interface PriorityItem {
  rank: number
  rank_in_district: number
  rank_change?: number | null
  segment_id: number
  name: string | null
  ref: string | null
  road_class: RoadClass
  district: string
  owner: string
  maintainer: string
  score: number
  components: Record<Component, { value: number; contribution: number; estimated: boolean }>
  recommended_action: string | null
  refer_to: string[]
  referral_status: ReferralStatus
}

export interface PriorityList {
  profile: { id: string | null; name: string; weights: Record<Component, number> }
  items: PriorityItem[]
  total: number
  computed_at: string
}

export interface SlaRule {
  temporary_hours: number
  permanent_hours: number
  assumed: boolean
  basis: string
}

export type FeedbackReason = 'HIGHER' | 'LOWER' | 'ACTION' | 'AGENCY'

export interface RankingVote {
  segment_id: number
  agrees: boolean
  reason: FeedbackReason | null
  note: string | null
  rank: number | null
  score: number | null
  created_at: string
}

export interface FeedbackSummary {
  votes: number
  people: number
  roads: number
  agree_share: number | null
  reasons: Partial<Record<FeedbackReason, number>>
  most_disagreed: {
    segment_id: number; name: string | null; ref: string | null; road_class: RoadClass; district: string | null
    disagree: number; agree: number; reasons: FeedbackReason[] | null; notes: string[]
  }[]
}

export interface ReportingStats {
  started: number
  submitted: number
  success_rate: number | null
  median_s: number | null
  p90_s: number | null
  under_goal_share: number | null
}

export interface UsabilitySummary {
  goal_seconds: number
  overall: ReportingStats
  by_language: Partial<Record<'en' | 'ms' | 'unknown', ReportingStats>>
}

export interface MetaConfig {
  data_freshness: Record<string, string | null>
  synthetic_data_present: boolean
  sla_rules?: Partial<Record<RoadClass, SlaRule>>
}

export interface Agency {
  id: string
  name: string | null
  type: string | null
  contact?: Record<string, string> | null
  last_verified?: string | null
  contract_valid_to?: string | null
}

export interface LocateResult {
  segment_id: number
  distance_m: number
  name: string | null
  ref: string | null
  road_class: RoadClass
  district: string
  state: { code: string; name: string }
  owner: Agency
  maintainer: Agency
  jurisdiction_source: string
  referral_status: ReferralStatus
  check: OwnershipCheck | null
}

export interface SegmentAnalysis {
  segment_id: number
  name: string | null
  ref: string | null
  road_class: RoadClass
  district: string
  state: { code: string; name: string }
  owner: string
  maintainer: string
  referral_status: ReferralStatus
  jurisdiction_source: string
  check: OwnershipCheck | null
  length_km: number
  pothole_frequency: { per_km_per_month: number; recurrence_days: number | null; series: { month: string; count: number }[] }
  traffic: { adt: number; heavy_pct: number | null; adt_source: string; estimated: boolean; congestion_series: { date: string; avg_ratio: number }[] }
  natural_events: {
    flood_available: boolean
    series: { month: string; fallen_tree: number; sinkhole: number; weather_warnings: number; flood_warnings: number | null }[]
  }
  weather: { rain_7d: number | null; rain_30d: number | null; forecast_7d: number | null } | null
  safety: { deaths_3y: number; injuries_3y: number; sources: { type: string; url: string | null }[] }
  predictions: { hazard_type: HazardType; horizon_days: number; probability: number; risk_level: RiskLevel; top_factors: Factor[]; relative?: boolean }[]
  priority: { score: number; rank_in_district: number; components: PriorityItem['components']; recommended_action: string | null; refer_to: string[] } | null
  geology: { karst: boolean; ex_mining: boolean; tree_cover: number | null }
}

export interface SearchResult {
  segment_id: number
  name: string | null
  ref: string | null
  road_class: RoadClass
  district: string
  owner: string
  state: { code: string; name: string }
  segments: number
  length_km: number
}

export interface ZoneSummary {
  zone: { id: string; type: string; name: string; state: string }
  open_incidents: Record<HazardType, number>
  overdue_sla: number
  high_risk_segments: number
  segments: number
  avg_top_priority: number | null
  top_roads: { segment_id: number; name: string | null; ref: string | null; road_class: RoadClass; owner: string; score: number; recommended_action: string | null }[]
  agencies: string[]
}

export interface ReportResult {
  ref_no: string
  status: IncidentStatus
  merged_into: string | null
  confirmations?: number
  segment: { id: number; name: string | null; ref: string | null; road_class: RoadClass }
  responsible: { owner: string; maintainer: string }
  sla_due_at?: string | null
}

export interface PhotoAnalysis {
  analysis_id: string
  is_road_hazard: boolean
  suggested_type: HazardType | null
  suggested_severity: number
  confidence: number
  uncertain: boolean
  reasons: string[]
  privacy_flags: { faces_visible: boolean; plates_visible: boolean }
  nearest_road: { segment_id: number; name: string | null; ref: string | null; road_class: RoadClass; distance_m: number }
}

export interface ReportStatus {
  ref_no: string
  hazard_type: HazardType
  status: IncidentStatus
  road_name: string | null
  road_ref: string | null
  road_class: RoadClass
  owner: string
  maintainer: string
  sla_due_at: string | null
  reported_at: string
  confirmations: number
  timeline: { status: IncidentStatus; at: string }[]
}

interface Metric { pr_auc: number; brier: number }

/** model_versions.metrics: top-level numbers are the untouched test period (models.py train_hazard). */
export interface ModelMetrics {
  pr_auc?: number
  brier?: number
  baseline_pr_auc?: number | null
  baseline_brier?: number | null
  chosen?: 'model' | 'baseline' | 'rules'
  selected_on?: string
  /** 'relative': too few real reports to train; rule-based percentile risk (models.py). */
  mode?: 'relative'
  real_reports_365d?: number
  min_to_train?: number
  split?: { train_from: string; train_to: string; valid_from: string; valid_to: string; test_from: string; test_to: string; gap_days: number }
  valid?: { model: Metric | null; baseline: Metric | null }
  test_by_horizon?: Record<string, Partial<Metric> & { base_rate: number | null; top10_capture: number | null }>
  test_pr_auc_ci?: [number, number] | null
  top10_capture?: number | null
  real_check?: RealCheck
}

/** Real hazards from the news backfill, scored with past data only (models.py real_check). */
export interface RealCheck {
  n: number
  enough: boolean
  median_percentile: number | null
  top20_share: number | null
  top20_ci: [number, number] | null
  baseline_top20_share: number | null
}

export interface ModelCard {
  models: {
    hazard_type: HazardType
    version: string
    algorithm: string
    trained_at: string | null
    training_rows: number
    synthetic_share: number | null
    metrics: ModelMetrics
    features: string[]
    limitations: string
  }[]
}

/** GET /map/summary: Perak at a glance, real records only. */
export interface LiveSummary {
  open: Record<HazardType, number>
  overdue: number
  potholes_12mo: number
  recorded_today: number
  drive_to_verify: number
  drive_km_today: number
  drives_active: number
  warnings: { FLOOD: number; WEATHER: number }
  data_updated_at: string | null
}

/** GET /map/feed: what just happened, newest first. */
export type FeedItem = { at: string; lat: number | null; lng: number | null } & (
  | { kind: 'incident'; action: 'CREATE' | 'CONFIRM' | 'STATUS' | 'MERGE'; to_status: IncidentStatus | null; incident_id: string;
      ref_no: string; hazard_type: HazardType; source: string; severity: number; road_name: string | null; road_ref: string | null }
  | { kind: 'warning'; severity: string | null; area: string | null }
  | { kind: 'drive'; action: 'ACTIVE' | 'ENDED'; km: number; detections: number }
)

export interface TrafficProps {
  segment_id: number
  name: string | null
  ref: string | null
  speed: number
  freeflow: number
  ratio: number | null
  ts: string
}

/** Drive & Record: one checked frame. */
export interface DriveFrameResult {
  index: number
  hazard_type: HazardType | null
  confidence: number
  reason: string
  outcome: 'none' | 'created' | 'confirmed' | 'off_road' | 'gps_too_coarse'
  ref_no?: string
  incident_id?: string
}
