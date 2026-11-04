export type EvidenceTargetState = 'observed' | 'tracked' | 'trigger_hint' | 'missing'
export interface EvidenceTargetFrame {
  frameIndex: number
  timestampSeconds: number
  bbox: [number, number, number, number] | null
  state: EvidenceTargetState
}
export interface EvidenceTracking {
  eventId: number | null
  available: boolean
  mode: 'tracked' | 'trigger_only' | 'unavailable' | 'scene'
  fps: number
  triggerSeconds: number | null
  legacyAnnotated: boolean
  note: string
  frames: EvidenceTargetFrame[]
}
