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
