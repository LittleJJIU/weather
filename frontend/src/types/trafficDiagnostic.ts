export const diagnosticStages = ['capture', 'inference', 'preview', 'rules', 'event_store', 'traffic_stats', 'congestion_sample'] as const
export type DiagnosticStage = typeof diagnosticStages[number]
type Severity = 'problem' | 'warning' | 'info' | 'ok'
type Timestamp = string

export interface TrafficBrowserFrame {
  device_id: string
  view: 'dashboard' | 'monitor'
  generation: string
  frame_id: number
  captured_at: number
  observed_at: number
  counts: Record<string, number>
  enabled: boolean
}

export interface DiagnosticObservation {
  status: string
  at?: Timestamp
  last_ok_at?: Timestamp
  captured_at?: Timestamp
  frame_id?: number
  basis_frame_id?: number
  service_counts?: Record<string, number>
  service_counts_total?: number
  detector_counts?: Record<string, number>
  detector_counts_total?: number
  tracked_counts?: Record<string, number>
  tracked_counts_total?: number
  overlay_counts?: Record<string, number>
  overlay_counts_total?: number
  visible_counts?: Record<string, number>
  visible_counts_total?: number
  lane_vehicle_count?: number
}

export interface DiagnosticCamera {
  id: string
  name: string
  configured_status: string
  configured_model: string
  ai_enabled: boolean
  runtime_model?: string
  source?: string
  observed_since?: Timestamp
  timeline_start?: Timestamp
  omitted_transitions: number
  findings: { stage: DiagnosticStage; code: string; severity: Severity; message: string }[]
  stages: Partial<Record<DiagnosticStage, DiagnosticObservation>>
  configuration: {
    lane_regions?: number
    rule_pre_roll_seconds?: number
    rules_enabled?: boolean
    detector_class_profile_applies?: boolean
    detector_threshold?: number
    target?: { inference: boolean; visible: boolean; analytics: boolean; threshold?: number }
  }
  scheduler?: { actual_fps?: number; target_fps?: number; latency_ms?: number; expired_frames?: number }
  websocket: Partial<Record<'sent' | 'send_failed' | 'dispatch', { at?: Timestamp; frame_id?: number; subscribers?: number }>>
  browser?: { view: TrafficBrowserFrame['view']; frame_id: number; captured_at: Timestamp; observed_at: Timestamp;
    counts: Record<string, number>; same_preview: boolean; enabled: boolean }
  persisted: Partial<Record<DiagnosticStage, { status: string; count?: number; latest_at?: Timestamp }>>
  timeline: { stage: DiagnosticStage; status: string; at: Timestamp }[]
}

export interface TrafficDiagnostic {
  checked_at: Timestamp
  start: Timestamp
  end: Timestamp
  historical: boolean
  target_class?: string
  camera_count: number
  omitted_cameras: number
  cameras: DiagnosticCamera[]
  visual_status: string
  visual?: { device_id: string; frame_id: number; captured_at: Timestamp; kind: string; preview_id?: string }
}

const record = (value: unknown): Record<string, unknown> =>
  value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
const string = (value: unknown, max = 120) => typeof value === 'string' ? value.slice(0, max) : undefined
const numeric = (value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : undefined
const timestamp = (value: unknown) => typeof value === 'string' && value.length <= 36 && Number.isFinite(Date.parse(value)) ? value : undefined
const stage = (value: unknown): value is DiagnosticStage => diagnosticStages.some(item => item === value)
const severity = (value: unknown): value is Severity => ['problem', 'warning', 'info', 'ok'].some(item => item === value)
const items = (value: unknown, limit: number): unknown[] => Array.isArray(value) ? value.slice(0, limit) : []

function counts(value: unknown) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
  return Object.fromEntries(Object.entries(record(value)).slice(0, 32).flatMap(([key, raw]) => {
    const count = numeric(raw)
    return count === undefined || key.length > 40 ? [] : [[key, count]]
  }))
}

function camera(value: unknown): DiagnosticCamera[] {
  const data = record(value)
  const id = string(data.id, 50)
  const name = string(data.name, 100)
  if (!id || !name) return []
  const stages: DiagnosticCamera['stages'] = {}
  const persisted: DiagnosticCamera['persisted'] = {}
  for (const key of diagnosticStages) {
    const raw = record(record(data.stages)[key])
    const status = string(raw.status, 50)
    if (status) stages[key] = {
      status, at: timestamp(raw.at), last_ok_at: timestamp(raw.last_ok_at), captured_at: timestamp(raw.captured_at),
      frame_id: numeric(raw.frame_id), basis_frame_id: numeric(raw.basis_frame_id),
      service_counts: counts(raw.service_counts), service_counts_total: numeric(raw.service_counts_total),
      detector_counts: counts(raw.detector_counts), detector_counts_total: numeric(raw.detector_counts_total),
      tracked_counts: counts(raw.tracked_counts), overlay_counts: counts(raw.overlay_counts),
      tracked_counts_total: numeric(raw.tracked_counts_total), overlay_counts_total: numeric(raw.overlay_counts_total),
      visible_counts: counts(raw.visible_counts), lane_vehicle_count: numeric(raw.lane_vehicle_count),
      visible_counts_total: numeric(raw.visible_counts_total),
    }
    const stored = record(record(data.persisted)[key])
    const storedStatus = string(stored.status, 50)
    if (storedStatus) persisted[key] = { status: storedStatus, count: numeric(stored.count), latest_at: timestamp(stored.latest_at) }
  }
  const config = record(data.configuration)
  const target = record(config.target)
  const scheduler = record(data.scheduler)
  const websocket: DiagnosticCamera['websocket'] = {}
  const rawBrowser = record(data.browser)
  const captured = timestamp(rawBrowser.captured_at)
  const observed = timestamp(rawBrowser.observed_at)
  const browserFrameId = numeric(rawBrowser.frame_id)
  const browserView = rawBrowser.view
  for (const key of ['sent', 'send_failed', 'dispatch'] as const) {
    const raw = record(record(data.websocket)[key])
    const at = timestamp(raw.at)
    if (at) websocket[key] = { at, frame_id: numeric(raw.frame_id), subscribers: numeric(raw.subscribers) }
  }
  return [{
    id, name, configured_status: string(data.configured_status, 32) ?? '',
    configured_model: string(data.configured_model, 12) ?? '', ai_enabled: data.ai_enabled === true,
    runtime_model: string(data.runtime_model, 12), source: string(data.source, 20),
    observed_since: timestamp(data.observed_since), timeline_start: timestamp(data.timeline_start),
    omitted_transitions: numeric(data.omitted_transitions) ?? 0, stages, persisted, websocket,
    browser: captured && observed && browserFrameId && (browserView === 'dashboard' || browserView === 'monitor')
      ? { view: browserView, frame_id: browserFrameId, captured_at: captured, observed_at: observed,
        counts: counts(rawBrowser.counts) ?? {}, same_preview: rawBrowser.same_preview === true,
        enabled: rawBrowser.enabled === true } : undefined,
    configuration: {
      lane_regions: numeric(config.lane_regions), rule_pre_roll_seconds: numeric(config.rule_pre_roll_seconds),
      rules_enabled: typeof config.rules_enabled === 'boolean' ? config.rules_enabled : undefined,
      detector_class_profile_applies: typeof config.detector_class_profile_applies === 'boolean'
        ? config.detector_class_profile_applies : undefined,
      detector_threshold: numeric(config.detector_threshold),
      target: typeof target.inference === 'boolean' ? { inference: target.inference, visible: target.visible === true,
        analytics: target.analytics === true, threshold: numeric(target.threshold) } : undefined,
    },
    scheduler: data.scheduler ? { actual_fps: numeric(scheduler.actual_fps), target_fps: numeric(scheduler.target_fps),
      latency_ms: numeric(scheduler.latency_ms), expired_frames: numeric(scheduler.expired_frames) } : undefined,
    timeline: items(data.timeline, 12).flatMap(value => {
      const row = record(value)
      const at = timestamp(row.at)
      const status = string(row.status, 50)
      return stage(row.stage) && at && status ? [{ stage: row.stage, at, status }] : []
    }),
    findings: items(data.findings, 24).flatMap(value => {
      const row = record(value)
      const message = string(row.message, 240)
      const code = string(row.code, 60)
      return stage(row.stage) && severity(row.severity) && message && code
        ? [{ stage: row.stage, severity: row.severity, message, code }] : []
    }),
  }]
}

export function readTrafficDiagnostics(value: unknown): TrafficDiagnostic[] {
  return items(value, 4).flatMap(value => {
    const data = record(value)
    const checked_at = timestamp(data.checked_at)
    const start = timestamp(data.start)
    const end = timestamp(data.end)
    if (!checked_at || !start || !end) return []
    const frame = record(data.visual)
    const device_id = string(frame.device_id, 50)
    const frame_id = numeric(frame.frame_id)
    const captured_at = timestamp(frame.captured_at)
    const kind = frame.kind === 'preview' || frame.kind === 'matched' ? frame.kind : undefined
    const preview_id = typeof frame.preview_id === 'string' && /^[a-f0-9]{32}$/.test(frame.preview_id) ? frame.preview_id : undefined
    return [{
      checked_at, start, end, historical: data.historical === true, target_class: string(data.target_class, 32),
      camera_count: numeric(data.camera_count) ?? 0, omitted_cameras: numeric(data.omitted_cameras) ?? 0,
      visual_status: string(data.visual_status, 24) ?? 'not_requested',
      cameras: items(data.cameras, 4).flatMap(camera),
      visual: device_id && frame_id && captured_at && kind ? { device_id, frame_id, captured_at, kind, preview_id } : undefined,
    }]
  })
}
