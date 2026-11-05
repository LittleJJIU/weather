import axios from 'axios'

// JWT decoding is only a UI expiry check. /auth/me remains authoritative.
export function jwtExpiresAt(token: string): number | null {
  try {
    const pieces = token.split('.')
    if (pieces.length !== 3) return null
    const encoded = pieces[1].replace(/-/g, '+').replace(/_/g, '/')
    const payload = JSON.parse(atob(encoded.padEnd(Math.ceil(encoded.length / 4) * 4, '=')))
    return typeof payload.exp === 'number' && Number.isFinite(payload.exp) && payload.exp > 0
      ? payload.exp * 1000 : null
  } catch { return null }
}
export const jwtExpired = (token: string, now = Date.now()) => {
  const expiry = jwtExpiresAt(token)
  return !expiry || now >= expiry
}
export function loginPath(path = window.location.pathname + window.location.search + window.location.hash) {
  return path.startsWith('/') && !path.startsWith('//') && !/[\\\r\n]/.test(path) && !/^\/login(?:[/?#]|$)/.test(path)
    ? '/login?redirect=' + encodeURIComponent(path) : '/login'
}
const unauthorized = new Set<(token: string) => void>()
export function onUnauthorized(handler: (token: string) => void) {
  unauthorized.add(handler)
  return () => unauthorized.delete(handler)
}
export function expireSession(expectedToken: string) {
  if (!expectedToken || localStorage.getItem('token') !== expectedToken) return
  if (unauthorized.size) unauthorized.forEach(handler => handler(expectedToken))
  else {
    localStorage.removeItem('token')
    if (window.location.pathname !== '/login') window.location.replace(loginPath())
  }
}

// Access tokens remain in the existing storage slot for Weather/Spring callers.
// Refresh credentials only travel in the HttpOnly cookie.
const authHttp = axios.create({ withCredentials: true, timeout: 10000 })
const changes = new Set<(token: string) => void>()
export const onTokenChanged = (handler: (token: string) => void) => {
  changes.add(handler); return () => changes.delete(handler)
}
export function sessionIdentity(token: string): string {
  try { return JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).sid || token }
  catch { return token }
}
export const sessionEpoch = () => localStorage.getItem('weather:auth:epoch') || ''
export function writeToken(token: string) {
  if (token) localStorage.setItem('token', token)
  else localStorage.removeItem('token')
  changes.forEach(handler => handler(token))
}
export function refreshWindow(token: string): number {
  try {
    const claims = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')))
    const lifetime = claims.exp - claims.iat
    if (Number.isFinite(lifetime) && lifetime > 0) return Math.min(60000, Math.max(1000, lifetime * 200))
  } catch { /* legacy JWTs retain the 60-second window */ }
  return 60000
}
export const needsRefresh = (token: string) => !jwtExpiresAt(token) || jwtExpiresAt(token)! - Date.now() <= refreshWindow(token)
let localLock: Promise<unknown> = Promise.resolve()
export async function withSessionLock<T>(work: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined
  if (locks) return locks.request('weather:auth:session', work)
  const result = localLock.then(work, work)
  localLock = result.catch(() => {})
  return result
}
let refreshing: Promise<string> | null = null
export function refreshAccessToken(expected = localStorage.getItem('token') || ''): Promise<string> {
  if (refreshing) return refreshing
  const epoch = sessionEpoch()
  const run = withSessionLock(async () => {
    if (sessionEpoch() !== epoch) throw new axios.CanceledError('登录会话已改变')
    const current = localStorage.getItem('token') || ''
    if (current !== expected && current && !needsRefresh(current)) return current
    try {
      let result
      for (let attempt = 0; ; attempt++) {
        try {
          result = await authHttp.post('/api/v1/auth/refresh', null, { headers: { 'X-Weather-CSRF': '1' } })
          break
        } catch (error: any) {
          if (error.response?.status !== 409 || attempt >= 3) throw error
          await new Promise(resolve => setTimeout(resolve, 150 * (attempt + 1)))
          if (sessionEpoch() !== epoch) throw new axios.CanceledError('登录会话已改变')
          const shared = localStorage.getItem('token') || ''
          if (shared && shared !== current && sessionIdentity(shared) === sessionIdentity(current) && !needsRefresh(shared)) return shared
        }
      }
      if (sessionEpoch() !== epoch) throw new axios.CanceledError('登录会话已改变')
      const next = result.data.access_token
      if (typeof next !== 'string' || jwtExpired(next)) throw new Error('无效的续期响应')
      writeToken(next)
      return next
    } catch (error: any) {
      if (error.response?.status === 401 && sessionEpoch() === epoch) {
        const latest = localStorage.getItem('token') || ''
        if (latest === current) expireSession(latest)
      }
      throw error
    }
  })
  refreshing = run
  void run.finally(() => { if (refreshing === run) refreshing = null }).catch(() => {})
  return run
}
export const revokeSession = () => authHttp.post('/api/v1/auth/logout', null, { headers: { 'X-Weather-CSRF': '1' } })
