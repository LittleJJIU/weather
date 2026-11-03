import { defineStore } from 'pinia'
import { computed, ref, watch, onScopeDispose } from 'vue'
import { login, getUserInfo } from '../api/auth'
import { jwtExpiresAt, jwtExpired, loginPath, onUnauthorized } from '../utils/authSession'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(localStorage.getItem('token') || '')
  const user = ref<any>(null), verifiedToken = ref('')
  const isAuthenticated = computed(() => !!token.value && verifiedToken.value === token.value && !jwtExpired(token.value))
  let timer: ReturnType<typeof setTimeout> | undefined
  let checking: { token: string; promise: Promise<boolean> } | null = null
  let loginRevision = 0

  function logout(options: { expectedToken?: string; redirect?: boolean } = {}) {
    if (options.expectedToken && options.expectedToken !== token.value) return
    if (!token.value && !user.value) return
    clearTimeout(timer); checking = null; loginRevision += 1
    user.value = null; verifiedToken.value = ''; token.value = ''
    localStorage.removeItem('token')
    // Inspection synchronously watches token and aborts/clears account memory.
    // No server-side chat or memory deletion happens during logout.
    if (options.redirect !== false && window.location.pathname !== '/login') window.location.replace(loginPath())
  }
  function checkExpiry() {
    if (token.value && jwtExpired(token.value)) { logout({ expectedToken: token.value }); return false }
    return !!token.value
  }
  function scheduleExpiry() {
    clearTimeout(timer)
    if (!token.value || !checkExpiry()) return
    const captured = token.value
    timer = setTimeout(() => {
      if (token.value === captured) { if (checkExpiry()) scheduleExpiry() }
    }, Math.min(Math.max(1, jwtExpiresAt(captured)! - Date.now()), 2147483647))
    // Avoid keeping Node test processes alive for the full token lifetime.
    ;(timer as any)?.unref?.()
  }
  watch(token, () => {
    user.value = null; verifiedToken.value = ''; checking = null; scheduleExpiry()
  }, { flush: 'sync', immediate: true })

  async function fetchUserInfo(): Promise<boolean> {
    if (!checkExpiry()) return false
    const captured = token.value
    if (checking?.token === captured) return checking.promise
    const promise = (async () => {
      try {
        const identity = await getUserInfo()
        if (token.value !== captured || !checkExpiry()) return false
        if (!identity || !Number.isSafeInteger((identity as any).id) || (identity as any).id < 1) return false
        user.value = identity; verifiedToken.value = captured
        return true
      } catch { return false }
    })()
    checking = { token: captured, promise }
    try { return await promise } finally { if (checking?.promise === promise) checking = null }
  }
  const ensureSession = async () => checkExpiry() && (isAuthenticated.value || await fetchUserInfo())

  async function handleLogin(form: { username: string; password: string }) {
    logout({ redirect: false })
    const revision = ++loginRevision
    try {
      const result: any = await login(form)
      if (revision !== loginRevision || typeof result.access_token !== 'string' || jwtExpired(result.access_token)) return false
      localStorage.setItem('token', result.access_token); token.value = result.access_token
      if (!await fetchUserInfo()) {
        logout({ expectedToken: result.access_token, redirect: false }); return false
      }
      return true
    } catch { return false }
  }
  const unsubscribe = onUnauthorized(expectedToken => logout({ expectedToken }))
  const resume = () => { checkExpiry() }
  const storageChanged = (event: StorageEvent) => {
    if (event.key !== 'token') return
    if (event.newValue === token.value) return
    token.value = event.newValue || ''
    if (!token.value) { if (window.location.pathname !== '/login') window.location.replace(loginPath()) }
    else void fetchUserInfo()
  }
  window.addEventListener?.('focus', resume)
  window.addEventListener?.('storage', storageChanged)
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', resume)
  onScopeDispose(() => {
    clearTimeout(timer); unsubscribe()
    window.removeEventListener?.('focus', resume); window.removeEventListener?.('storage', storageChanged)
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', resume)
  })
  return { token, user, isAuthenticated, handleLogin, fetchUserInfo, ensureSession, checkExpiry, logout }
})
