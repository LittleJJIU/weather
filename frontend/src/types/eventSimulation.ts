export type SimulationView = 'oblique' | 'overview' | 'follow'
export type EventSimulationStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'needs_evidence'

export interface EventSimulationSource {
  event_id: number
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
  event_id: number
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
  event_id: number
  times: number[]
  duration_seconds: number
  bounds_m: [[number, number], [number, number]]
  vehicles: ReplayVehicle[]
  road: { surfaces: number[][]; context: { kind: string; rectangles: number[][] }[] }
  estimation: { metric_validated: false; note: string }
}
