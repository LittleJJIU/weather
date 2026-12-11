import request from '../utils/request'
import type { EventSimulationJob, EventSimulationSource, SimulationPlayback, SimulationHistoryPage, EventSimulationStatus } from '../types/eventSimulation'

export function parseSimulationEventId(value: unknown): number | null {
  if (typeof value !== 'string' || !/^[1-9][0-9]{0,9}$/.test(value)) return null
  const id = Number(value)
  return id <= 2147483647 ? id : null
}

export function parseSimulationJobId(value: unknown): string | null {
  return typeof value === 'string' && /^[a-f0-9]{32}$/.test(value) ? value : null
}

export const getSimulationHistory = (params: { offset?: number; limit?: number; status?: EventSimulationStatus; event_id?: number }, signal?: AbortSignal) =>
  request.get<SimulationHistoryPage, SimulationHistoryPage>('/api/v1/event-simulations/jobs', { params, signal })

export function eventSimulationLocation(eventId: number) {
  if (!Number.isSafeInteger(eventId) || eventId <= 0 || eventId > 2147483647) {
    throw new Error('事件编号无效')
  }
  return { path: '/simulation', query: { mode: 'reconstruction', eventId: String(eventId) } }
}

export const getSimulationSource = (eventId: number, signal?: AbortSignal) =>
  request.get<EventSimulationSource, EventSimulationSource>(`/api/v1/event-simulations/source/${eventId}`, { signal })

export const createEventSimulation = (eventId: number, retry = false, signal?: AbortSignal) =>
  request.post<EventSimulationJob, EventSimulationJob>('/api/v1/event-simulations/jobs', { event_id: eventId, retry }, { signal })

export const getEventSimulation = (id: string, signal?: AbortSignal) =>
  request.get<EventSimulationJob, EventSimulationJob>(`/api/v1/event-simulations/jobs/${id}`, { signal })

export const getSimulationJobSource = (id: string, signal?: AbortSignal) =>
  request.get<EventSimulationSource, EventSimulationSource>(`/api/v1/event-simulations/jobs/${id}/source`, { signal })

export const retrySimulationJob = (id: string, signal?: AbortSignal) =>
  request.post<EventSimulationJob, EventSimulationJob>(`/api/v1/event-simulations/jobs/${id}/retry`, {}, { signal })

export function uploadSimulationVideo(file: File, signal: AbortSignal, progress: (percent: number) => void) {
  const data = new FormData()
  data.append('file', file)
  return request.post<EventSimulationJob, EventSimulationJob>('/api/v1/event-simulations/uploads', data, {
    signal, timeout: 120000,
    onUploadProgress: event => { if (event.total) progress(Math.min(100, Math.round(event.loaded / event.total * 100))) },
  })
}

export const cancelEventSimulation = (id: string, signal?: AbortSignal) =>
  request.post<EventSimulationJob, EventSimulationJob>(`/api/v1/event-simulations/jobs/${id}/cancel`, {}, { signal })

export const deleteEventSimulation = (id: string, signal?: AbortSignal) =>
  request.delete(`/api/v1/event-simulations/jobs/${id}`, { signal, timeout: 60000 })

export const getSimulationPlayback = (id: string, signal?: AbortSignal) =>
  request.get<SimulationPlayback, SimulationPlayback>(`/api/v1/event-simulations/jobs/${id}/playback`, { signal, timeout: 30000 })

export function simulationMedia(url: string, signal?: AbortSignal) {
  if (!/^\/api\/v1\/event-simulations\/(?:source\/[1-9][0-9]*\/video|jobs\/[a-f0-9]{32}\/(?:source\/video|video\/(?:oblique|overview|follow)))$/.test(url)) {
    throw new Error('视频地址无效')
  }
  return request.get<Blob, Blob>(url, { responseType: 'blob', timeout: 60000, signal })
}
