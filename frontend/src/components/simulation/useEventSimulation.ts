import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useAuthStore } from '../../store/auth'
import { cancelEventSimulation, createEventSimulation, getEventSimulation, getSimulationSource, simulationMedia } from '../../api/eventSimulation'
import type { EventSimulationJob, EventSimulationSource, SimulationView } from '../../types/eventSimulation'

const activeStatuses = new Set(['queued', 'running'])

function errorMessage(error: any) {
  const status = error.response?.status
  if (status === 401) return '登录已过期，请重新登录。'
  if (status === 403) return '当前账号没有使用事件仿真的权限。'
  const detail = error.response?.data?.detail
  return typeof detail === 'string' ? detail : '无法连接事件仿真服务，请稍后重试。'
}

export function useEventSimulation(eventId: () => number | null) {
  const auth = useAuthStore()
  const source = ref<EventSimulationSource | null>(null)
  const job = ref<EventSimulationJob | null>(null)
  const loading = ref(false), error = ref(''), videoError = ref('')
  const sourceUrl = ref(''), resultUrl = ref(''), view = ref<SimulationView>('oblique')
  const mediaLoading = ref(false)
  const active = computed(() => !!job.value && activeStatuses.has(job.value.status))
  let revision = 0, viewRevision = 0
  let timer: ReturnType<typeof setTimeout> | undefined
  let controller = new AbortController(), mediaController = new AbortController()
  const urls = new Map<string, string>()

  function reset() {
    revision++; viewRevision++
    controller.abort(); mediaController.abort(); clearTimeout(timer)
    controller = new AbortController(); mediaController = new AbortController()
    for (const url of urls.values()) URL.revokeObjectURL(url)
    urls.clear(); sourceUrl.value = ''; resultUrl.value = ''
    source.value = null; job.value = null; error.value = ''; videoError.value = ''
    loading.value = false; mediaLoading.value = false; view.value = 'oblique'
  }

  async function selectView(selected: SimulationView) {
    const currentJob = job.value
    if (!currentJob || currentJob.status !== 'completed' || !currentJob.views[selected]) return
    const current = revision, request = ++viewRevision
    mediaController.abort(); mediaController = new AbortController()
    mediaLoading.value = true; videoError.value = ''
    try {
      const key = `${currentJob.id}:${selected}`
      let url = urls.get(key)
      if (!url) {
        const blob = await simulationMedia(currentJob.views[selected]!, mediaController.signal)
        if (current !== revision || request !== viewRevision) return
        url = URL.createObjectURL(blob); urls.set(key, url)
      }
      if (current === revision && request === viewRevision) { resultUrl.value = url; view.value = selected }
    } catch (cause) {
      if (current === revision && request === viewRevision && !mediaController.signal.aborted) videoError.value = errorMessage(cause)
    } finally { if (current === revision && request === viewRevision) mediaLoading.value = false }
  }

  async function acceptJob(value: EventSimulationJob, current: number) {
    if (current !== revision || value.event_id !== eventId()) return
    job.value = value
    if (value.status === 'completed') {
      if (!resultUrl.value) await selectView(view.value)
    } else if (activeStatuses.has(value.status)) {
      timer = setTimeout(() => void poll(current), 2000)
    }
  }

  async function poll(current: number) {
    if (current !== revision || !job.value) return
    try {
      const value = await getEventSimulation(job.value.id, controller.signal)
      await acceptJob(value, current)
    } catch (cause) {
      if (current === revision && !controller.signal.aborted) error.value = errorMessage(cause)
    }
  }

  async function load(retry = false) {
    const id = eventId()
    reset()
    if (!id || !auth.token) return
    const current = revision
    loading.value = true
    try {
      const value = await getSimulationSource(id, controller.signal)
      if (current !== revision) return
      source.value = value
      if (!value.ready || !value.video_url) return
      // Video loading is independent of job creation; a slow download cannot block the queue.
      void simulationMedia(value.video_url, controller.signal).then(blob => {
        if (current !== revision) return
        const url = URL.createObjectURL(blob); urls.set('source', url); sourceUrl.value = url
      }).catch(cause => { if (current === revision && !controller.signal.aborted) videoError.value = errorMessage(cause) })
      const valueJob = await createEventSimulation(id, retry, controller.signal)
      await acceptJob(valueJob, current)
    } catch (cause) {
      if (current === revision && !controller.signal.aborted) error.value = errorMessage(cause)
    } finally { if (current === revision) loading.value = false }
  }

  async function cancel() {
    if (!job.value || !active.value) return
    const current = revision
    try {
      clearTimeout(timer)
      await acceptJob(await cancelEventSimulation(job.value.id, controller.signal), current)
    } catch (cause) { if (current === revision) error.value = errorMessage(cause) }
  }

  watch([eventId, () => auth.sessionKey], () => void load(), { immediate: true, flush: 'sync' })
  onBeforeUnmount(reset)
  return { source, job, loading, error, videoError, sourceUrl, resultUrl, view, mediaLoading, active, load, cancel, selectView }
}
