import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import type { LocationQuery, LocationQueryRaw } from 'vue-router'
import { parseSimulationEventId, parseSimulationJobId } from '../api/eventSimulation'
import { useAuthStore } from './auth'

type FactoryMode = 'generate' | 'reconstruction'

/** Remember navigation identities only; private media and WebGL stay page-owned. */
export const useSimulationStore = defineStore('simulation', () => {
  const auth = useAuthStore()
  const owner = computed(() => auth.isAuthenticated && Number.isSafeInteger(auth.user?.id) && auth.user.id > 0
    ? String(auth.user.id) : '')
  const mode = ref<FactoryMode>('generate')
  const eventId = ref<number | null>(null)
  const jobId = ref<string | null>(null)
  const key = () => `weather:simulation:v1:user:${owner.value}`

  function persist() {
    if (!owner.value) return
    try {
      localStorage.setItem(key(), JSON.stringify({ version: 1, mode: mode.value, eventId: eventId.value, jobId: jobId.value }))
    } catch { /* In-memory navigation still works when browser storage is unavailable. */ }
  }

  watch(owner, () => {
    mode.value = 'generate'; eventId.value = null; jobId.value = null
    if (!owner.value) return
    try {
      const persistent = localStorage.getItem(key())
      const saved = JSON.parse(persistent || sessionStorage.getItem(key()) || 'null')
      if (saved?.version !== 1) return
      mode.value = saved.mode === 'reconstruction' ? 'reconstruction' : 'generate'
      eventId.value = Number.isSafeInteger(saved.eventId) ? parseSimulationEventId(String(saved.eventId)) : null
      jobId.value = parseSimulationJobId(saved.jobId)
      if (!persistent) persist()
    } catch { /* Invalid or inaccessible storage is never treated as a task result. */ }
  }, { immediate: true, flush: 'sync' })

  function restoreQuery(query: LocationQuery): LocationQueryRaw {
    const restored: LocationQueryRaw = { ...query,
      mode: query.mode === undefined ? mode.value : query.mode === 'reconstruction' ? 'reconstruction' : 'generate' }
    // An explicit event link always takes precedence, including an invalid ID.
    if (query.eventId === undefined && query.jobId === undefined) {
      if (eventId.value) restored.eventId = String(eventId.value)
      if (jobId.value) restored.jobId = jobId.value
    }
    return restored
  }

  function rememberEvent(id: number) {
    if (!owner.value || parseSimulationEventId(String(id)) !== id) return
    if (eventId.value !== id) jobId.value = null
    eventId.value = id
    persist()
  }

  function rememberRoute(query: LocationQuery) {
    if (!owner.value) return
    mode.value = query.mode === 'reconstruction' ? 'reconstruction' : 'generate'
    if (query.eventId !== undefined) {
      const id = parseSimulationEventId(query.eventId)
      if (eventId.value !== id) jobId.value = null
      eventId.value = id
    }
    if (query.jobId !== undefined) {
      if (query.eventId === undefined) eventId.value = null
      jobId.value = parseSimulationJobId(query.jobId)
    }
    persist()
  }

  function rememberJob(id: number | null, job: string) {
    if (!owner.value || eventId.value !== id || !parseSimulationJobId(job)) return
    jobId.value = job
    persist()
  }

  function jobFor(id: number) { return owner.value && eventId.value === id ? jobId.value : null }
  function forgetJob(id: number, job: string) {
    if (eventId.value !== id || jobId.value !== job) return
    jobId.value = null
    persist()
  }

  function forgetSelection(job: string) {
    if (jobId.value !== job) return
    eventId.value = null
    jobId.value = null
    persist()
  }

  return { mode, eventId, jobId, restoreQuery, rememberRoute, rememberEvent, rememberJob, jobFor, forgetJob, forgetSelection }
})
