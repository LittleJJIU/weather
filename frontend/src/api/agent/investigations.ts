import type { AgentChatResponse } from '../../types/agent'
import request from '../../utils/request'

const runsPath = '/api/v1/agent/workflows/runs'
const pollIntervalMs = 2000
const maxWaitMs = 46 * 60 * 1000

export type InvestigationStatus = 'queued' | 'running' | 'cancel_requested' | 'cancelled' |
  'completed' | 'partial' | 'needs_evidence' | 'failed'

export interface InvestigationRequest {
  clientRequestId: string
  eventId: number
  question: string
}

export interface InvestigationRun {
  id: string
  eventId: number
  question: string
  event: {
    kind: string
    deviceId: string | null
    recordedAt: string | null
    ruleSource: 'event_snapshot' | 'current_reference' | 'unavailable'
    ruleSnapshotId: string | null
    directions: { label: string; lane: string; imageDirection: string; start: number[]; end: number[] }[]
  }
  status: InvestigationStatus
  stage: string
  createdAt: string
  updatedAt: string
  verdict: 'supports_alert' | 'contradicts_alert' | 'insufficient_evidence' | null
  result: AgentChatResponse | null
  citedFrames: number[]
  error: { code: string; message: string } | null
}

export function listInvestigations(offset: number, limit: number, signal: AbortSignal) {
  return request.get<InvestigationRun[], InvestigationRun[]>(runsPath, { params: { offset, limit }, signal })
}

export function getInvestigation(id: string, signal: AbortSignal) {
  return request.get<InvestigationRun, InvestigationRun>(`${runsPath}/${encodeURIComponent(id)}`, { signal })
}

export function submitInvestigation(body: InvestigationRequest, signal: AbortSignal) {
  return request.post<InvestigationRun, InvestigationRun>(runsPath, body, { signal, timeout: 20000 })
}

export function cancelInvestigation(id: string, signal: AbortSignal) {
  return request.post<InvestigationRun, InvestigationRun>(`${runsPath}/${encodeURIComponent(id)}/cancel`, undefined, { signal })
}

export function isActiveInvestigation(status: InvestigationStatus) {
  return status === 'queued' || status === 'running' || status === 'cancel_requested'
}

function waitForPoll(signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted()
    const cancel = () => { clearTimeout(timer); reject(signal.reason) }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel)
      resolve()
    }, pollIntervalMs)
    signal.addEventListener('abort', cancel, { once: true })
  })
}

export async function waitForInvestigation(run: InvestigationRun, signal: AbortSignal) {
  const deadline = Date.now() + maxWaitMs
  while (isActiveInvestigation(run.status)) {
    if (Date.now() >= deadline) {
      throw { code: 'investigation_wait_timeout' }
    }
    await waitForPoll(signal)
    run = await getInvestigation(run.id, signal)
  }
  return run
}
