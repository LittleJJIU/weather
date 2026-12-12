import type { AgentChatResponse } from '../../types/agent'
import type { TrafficChatRequest } from './traffic'
import request from '../../utils/request'

const endpoint = '/api/v1/agent/chat/requests'
const pollMs = 1500
const requestMs = 7000
const recoveryMs = 45_000

export type ChatJobStage = 'queued' | 'preparing' | 'model' | 'tools' | 'answer' | 'reviewing' | 'finished' | 'reconnecting'

interface ChatJob {
  requestId: string
  status: 'running' | 'completed' | 'failed'
  stage: Exclude<ChatJobStage, 'reconnecting'>
  result?: AgentChatResponse | null
  error?: { code: string; message: string } | null
}

function delay(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted()
    const abort = () => { clearTimeout(timer); reject(signal.reason) }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort)
      resolve()
    }, ms)
    signal.addEventListener('abort', abort, { once: true })
  })
}

function isRetryable(error: unknown) {
  const failure = (error ?? {}) as { response?: { status?: number }; code?: string }
  const status = failure.response?.status
  return status === 502 || status === 503 || status === 504 || (status === undefined &&
    ['ECONNABORTED', 'ETIMEDOUT', 'ERR_NETWORK'].includes(failure.code ?? ''))
}

function lostConnection(error: unknown): never {
  const path = (error as { config?: { url?: string } })?.config?.url
  if (path?.endsWith('/auth/refresh')) throw error
  throw { code: 'chat_job_connection' }
}

function getJob(id: string, signal: AbortSignal) {
  return request.get<ChatJob, ChatJob>(`${endpoint}/${encodeURIComponent(id)}`, { signal, timeout: requestMs })
}

async function submitOrRecover(body: TrafficChatRequest, signal: AbortSignal, resume: boolean, reconnect: () => void) {
  const until = Date.now() + recoveryMs
  while (true) {
    try {
      if (resume) {
        try {
          return await getJob(body.clientRequestId, signal)
        } catch (error) {
          if ((error as { response?: { status?: number } })?.response?.status !== 404) throw error
        }
      }
      return await request.post<ChatJob, ChatJob>(endpoint, body, { signal, timeout: requestMs })
    } catch (error) {
      if (signal.aborted || !isRetryable(error)) throw error
      if (Date.now() >= until) lostConnection(error)
      resume = true
      reconnect()
      await delay(pollMs, signal)
    }
  }
}

export async function waitForTrafficChat(body: TrafficChatRequest, signal: AbortSignal, resume: boolean,
  timeoutSeconds: number, onStage: (stage: ChatJobStage) => void, onAccepted?: () => void) {
  const giveUpAt = Date.now() + (timeoutSeconds + 60) * 1000
  let job = await submitOrRecover(body, signal, resume, () => onStage('reconnecting'))
  if (job.requestId === body.clientRequestId) onAccepted?.()
  let lastContact = Date.now()
  while (true) {
    signal.throwIfAborted()
    if (job.requestId !== body.clientRequestId) throw new Error('Invalid Traffic job response')
    if (job.status === 'completed' && job.result) return job.result
    if (job.status === 'failed') throw { terminalChatJob: true, detail: job.error }
    if (job.status !== 'running') throw new Error('Invalid Traffic job status')
    if (Date.now() >= giveUpAt) throw { code: 'chat_job_waiting' }
    onStage(job.stage)
    do {
      await delay(pollMs, signal)
      try {
        job = await getJob(body.clientRequestId, signal)
        lastContact = Date.now()
        break
      } catch (error) {
        if (signal.aborted || !isRetryable(error)) throw error
        if (Date.now() - lastContact >= recoveryMs || Date.now() >= giveUpAt) lostConnection(error)
        onStage('reconnecting')
      }
    } while (true)
  }
}

export interface TrafficPreview { steps: string[]; text: string }

// Keep the ordinary job reader authoritative across reconnects and older proxies.
export async function followTrafficPreview(id: string, signal: AbortSignal, onPreview: (value: TrafficPreview) => void) {
  const stream = await request.get<ReadableStream<Uint8Array>, ReadableStream<Uint8Array>>(
    `${endpoint}/${encodeURIComponent(id)}/stream`, { signal, adapter: 'fetch', responseType: 'stream', timeout: 0 })
  return readTrafficPreview(stream, signal, onPreview)
}

export async function readTrafficPreview(stream: ReadableStream<Uint8Array>, signal: AbortSignal,
  onPreview: (value: TrafficPreview) => void) {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (!signal.aborted) {
      const { done, value } = await reader.read()
      if (done || signal.aborted) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split(/\r?\n/)
      buffer = lines.pop() || ''
      for (const line of lines) {
        if (!line.startsWith('data:')) continue
        const event = JSON.parse(line.slice(5))
        if (event.done) return
        if (typeof event.text === 'string' && Array.isArray(event.steps) && event.steps.every((v: unknown) => typeof v === 'string')) {
          onPreview({ steps: event.steps, text: event.text })
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined)
  }
}
