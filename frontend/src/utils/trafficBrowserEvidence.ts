import type { TrafficBrowserFrame } from '../types/trafficDiagnostic'

const RETAIN_MS = 5 * 60 * 1000
const latest = new Map<string, TrafficBrowserFrame>()
let owner = ''

export function rememberTrafficBrowserFrame(session: string, view: TrafficBrowserFrame['view'], camera: string | number,
  frame: { stream_generation?: string; frame_id?: number; timestamp?: number }, counts: Record<string, number>, enabled = true) {
  if (!session || document.visibilityState !== 'visible' || !/^[a-f0-9]{32}$/.test(frame.stream_generation ?? '') ||
      !Number.isSafeInteger(frame.frame_id) || !Number.isFinite(frame.timestamp)) return
  if (owner !== session) { latest.clear(); owner = session }
  const id = String(camera)
  const key = `${view}:${id}`
  const now = Date.now()
  const previous = latest.get(key)
  if (previous && previous.generation === frame.stream_generation && previous.enabled === enabled &&
      now - previous.observed_at * 1000 < 500) return
  latest.delete(key)
  latest.set(key, { device_id: id, view, generation: frame.stream_generation!, frame_id: frame.frame_id!,
    captured_at: frame.timestamp!, observed_at: now / 1000,
    counts: Object.fromEntries(Object.entries(counts).slice(0, 32)), enabled })
  while (latest.size > 8) latest.delete(latest.keys().next().value!)
}

export function recentTrafficBrowserFrames(session: string) {
  if (!session || session !== owner) {
    latest.clear()
    owner = session
  }
  const now = Date.now()
  return [...latest.values()].filter(item => now >= item.observed_at * 1000 &&
    now - item.observed_at * 1000 <= RETAIN_MS).reverse().slice(0, 4)
}
