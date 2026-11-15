import { defineStore } from 'pinia'
import { computed, ref, watch, onScopeDispose } from 'vue'
import { login, getUserInfo } from '../api/auth'
import { jwtExpiresAt, jwtExpired, loginPath, onUnauthorized, onTokenChanged, writeToken,
  needsRefresh, refreshWindow, refreshAccessToken, revokeSession, sessionIdentity, sessionEpoch, withSessionLock } from '../utils/authSession'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(localStorage.getItem('token') || '')
  const user = ref<any>(null), verifiedSession = ref('')
  const sessionKey = computed(() => sessionIdentity(token.value))
  const isAuthenticated = computed(() => !!token.value && !!user.value && verifiedSession.value === sessionKey.value)
  let timer: ReturnType<typeof setTimeout> | undefined
  let checking: Promise<boolean> | null = null
  let restoring: Promise<boolean> | null = null
  let revision = 0
  function clear(options: { expectedToken?: string; redirect?: boolean } = {}) {
    if (options.expectedToken && options.expectedToken !== token.value) return
    clearTimeout(timer); revision++; checking = null; restoring = null
    user.value = null; verifiedSession.value = ''; writeToken('')
    if (options.redirect !== false && window.location.pathname !== '/login') window.location.replace(loginPath())
  }
  async function logout(options: { expectedToken?: string; redirect?: boolean } = {}) {
    if (options.expectedToken && options.expectedToken !== token.value) return
    // Serialize cookie mutations with refresh and login, including other tabs.
    localStorage.setItem('weather:auth:epoch', `${Date.now()}:${Math.random()}`)
    await withSessionLock(async () => { await revokeSession() })
    clear(options)
  }
  function checkExpiry() { return !!token.value }
  async function renew() {
    if (!token.value) return
    try { await refreshAccessToken(token.value); schedule() } catch {
      if (token.value) { timer = setTimeout(() => { void renew() }, 30000); (timer as any)?.unref?.() }
    }
  }
  function schedule() {
    clearTimeout(timer)
    if (!token.value) return
    const delay = Math.max(1000, (jwtExpiresAt(token.value) || Date.now()) - Date.now() - refreshWindow(token.value))
    timer = setTimeout(() => { void renew() }, Math.min(delay, 2147483647))
    ;(timer as any)?.unref?.()
  }
  watch(token, (next, previous) => {
    if (sessionIdentity(next) !== sessionIdentity(previous || '')) {
      revision++; user.value = null; verifiedSession.value = ''; checking = null
    }
    schedule()
  }, { flush: 'sync', immediate: true })
  async function fetchUserInfo(): Promise<boolean> {
    if (!token.value) return false
    if (checking) return checking
    const captured = revision
    const promise = (async () => {
      try {
        const identity: any = await getUserInfo()
        if (captured !== revision || !Number.isSafeInteger(identity?.id) || identity.id < 1) return false
        user.value = identity; verifiedSession.value = sessionKey.value
        return true
      } catch { return false }
    })()
    checking = promise
    try { return await promise } finally { if (checking === promise) checking = null }
  }
  async function ensureSession(): Promise<boolean> {
    if (isAuthenticated.value) {
      if (needsRefresh(token.value)) { try { await refreshAccessToken(token.value) } catch { return false } }
      return isAuthenticated.value
    }
    if (restoring) return restoring
    const promise = (async () => {
      try { await refreshAccessToken(token.value) } catch { return false }
      return fetchUserInfo()
    })()
    restoring = promise
    try { return await promise } finally { if (restoring === promise) restoring = null }
  }
  async function handleLogin(form: { username: string; password: string }) {
    let epoch = ''
    try {
      const accepted = await withSessionLock(async () => {
        epoch = `${Date.now()}:${Math.random()}`
        localStorage.setItem('weather:auth:epoch', epoch)
        clear({ redirect: false })
        const result: any = await login(form)
        if (epoch !== sessionEpoch() || typeof result.access_token !== 'string' || jwtExpired(result.access_token)) return false
        writeToken(result.access_token)
        return true
      })
      // /me may itself refresh a short-lived token; never hold the cookie lock
      // while issuing business requests that could need the same lock.
      return accepted && epoch === sessionEpoch() && await fetchUserInfo()
    } catch { return false }
  }

  const unsubscribeToken = onTokenChanged(next => { token.value = next })
  const unsubscribe = onUnauthorized(expectedToken => {
    if (token.value === expectedToken) { localStorage.setItem('weather:auth:epoch', `${Date.now()}:${Math.random()}`); clear({ expectedToken }) }
  })
  const resume = () => { if (token.value && needsRefresh(token.value)) void renew() }
  const storageChanged = (event: StorageEvent) => {
    if (event.key !== 'token') return
    const next = localStorage.getItem('token') || ''
    if (next === token.value) return
    token.value = next
    if (!next) clear()
    else if (!isAuthenticated.value) void fetchUserInfo()
  }
  window.addEventListener?.('focus', resume); window.addEventListener?.('storage', storageChanged)
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', resume)
  onScopeDispose(() => {
    clearTimeout(timer); unsubscribe(); unsubscribeToken()
    window.removeEventListener?.('focus', resume); window.removeEventListener?.('storage', storageChanged)
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', resume)
  })
  return { token, user, sessionKey, isAuthenticated, handleLogin, fetchUserInfo, ensureSession, checkExpiry, logout }
})
