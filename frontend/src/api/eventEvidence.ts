import request from '../utils/request'
import type { EvidenceTracking } from '../types/evidence'

export function getEventTracking(eventId: number, signal?: AbortSignal) {
  return request.get<EvidenceTracking, EvidenceTracking>(`/api/v1/events/${eventId}/tracking`, { signal })
}
