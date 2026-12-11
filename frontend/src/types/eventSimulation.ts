export type SimulationView = 'oblique' | 'overview' | 'follow'
export type EventSimulationStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'needs_evidence' | 'deleting'

export interface EventSimulationSource {
  event_id: number | null
  source_kind?: 'event' | 'upload'
  source_name?: string | null
  title: string
  event_type: string
  event_status: string
  device_id: string | null
  timestamp: string
  ready: boolean
  message: string
  video_url: string | null
  trigger_seconds: number | null
  source_target_id: string | null
  target_mode: string
  tracking_available: boolean
}

export interface EventSimulationJob {
  id: string
  event_id: number | null
  source_kind?: 'event' | 'upload'
  source_name?: string | null
  algorithm_version: string
  status: EventSimulationStatus
  stage: string
  progress: number
  message: string
  cancel_requested: boolean
  created_at: string
  updated_at: string
  views: Partial<Record<SimulationView, string>>
  target: { status: string; vehicle_ids: string[]; note: string } | null
  warnings: string[]
}

export interface SimulationHistoryItem {
  id: string
  event_id: number | null
  source_kind?: 'event' | 'upload'
  title: string
  device_id: string | null
  status: EventSimulationStatus
  progress: number
  created_at: string
  updated_at: string
}

export interface SimulationHistoryPage {
  items: SimulationHistoryItem[]
  total: number
  offset: number
  limit: number
  has_more: boolean
}

// x/y are ground-plane metres; heading is radians from +x, counterclockwise.
export type ReplaySample = [number, number, number, number | null] | null
export interface ReplayVehicle {
  id: string
  class_name: string
  dimensions_m: { width: number; length: number; height: number }
  is_event_target: boolean
  samples: ReplaySample[]
}
export interface SimulationPlayback {
  schema_version: 1
  job_id: string
  event_id: number | null
  times: number[]
  duration_seconds: number
  bounds_m: [[number, number], [number, number]]
  vehicles: ReplayVehicle[]
  road: { surfaces: number[][]; context: { kind: string; rectangles: number[][] }[] }
  estimation: { metric_validated: false; note: string }
}
