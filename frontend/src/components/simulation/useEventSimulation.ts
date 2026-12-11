import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useAuthStore } from '../../store/auth'
import { useSimulationStore } from '../../store/simulation'
import { cancelEventSimulation, createEventSimulation, getEventSimulation, getSimulationSource, getSimulationJobSource, retrySimulationJob, getSimulationPlayback, simulationMedia } from '../../api/eventSimulation'
import type { EventSimulationJob, EventSimulationSource, SimulationPlayback, SimulationView } from '../../types/eventSimulation'

const activeStatuses = new Set(['queued', 'running'])

function errorMessage(error: any) {
  const status = error.response?.status
  if (status === 401) return '登录已过期，请重新登录。'
  if (status === 403) return '当前账号没有使用事件仿真的权限。'
  const detail = error.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') return '读取重建资料超时，请重新连接。'
  if (status >= 500) return '事件仿真服务处理失败，请检查后端日志后重试。'
  return '无法连接事件仿真服务，请检查后端连接后重试。'
}

export function useEventSimulation(eventId: () => number | null, requestedJobId: () => string | null = () => null) {
  const auth = useAuthStore()
  const workspace = useSimulationStore()
  const source = ref<EventSimulationSource | null>(null)
  const sourceError = ref('')
  const job = ref<EventSimulationJob | null>(null)
  const loading = ref(false), error = ref(''), videoError = ref('')
  const sourceUrl = ref(''), resultUrl = ref(''), view = ref<SimulationView>('oblique')
  const mediaLoading = ref(false)
  const playback = shallowRef<SimulationPlayback | null>(null)
  const playbackLoading = ref(false), playbackError = ref('')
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
    sourceError.value = ''
    loading.value = false; mediaLoading.value = false; view.value = 'oblique'
    playback.value = null; playbackLoading.value = false; playbackError.value = ''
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
    if (current !== revision || eventId() !== null && value.event_id !== eventId()) return
    job.value = value
    workspace.rememberJob(value.event_id, value.id)
    if (value.status === 'completed') {
      if (!playback.value && !playbackLoading.value) void loadPlayback()
      if (!resultUrl.value) await selectView(view.value)
    } else if (activeStatuses.has(value.status)) {
      timer = setTimeout(() => void poll(current), 2000)
    }
  }

  async function loadPlayback() {
    const currentJob = job.value
    if (!currentJob || currentJob.status !== 'completed') return
    const current = revision
    playbackLoading.value = true; playbackError.value = ''
    try {
      const value = await getSimulationPlayback(currentJob.id, controller.signal)
      if (current !== revision) return
      if (value.schema_version !== 1 || value.job_id !== currentJob.id || value.event_id !== currentJob.event_id
          || !Array.isArray(value.times) || value.times.length < 2 || !Array.isArray(value.vehicles)) throw new Error('Invalid replay data')
      playback.value = value
    } catch (cause: any) {
      if (current === revision && !controller.signal.aborted) playbackError.value = cause.response?.status === 404
        ? '该任务暂无可用交互轨迹，可查看导出视频。' : errorMessage(cause)
    } finally { if (current === revision) playbackLoading.value = false }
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

  async function readSource(id: number | null, current: number, jobId?: string) {
    const value = await (jobId ? getSimulationJobSource(jobId, controller.signal) : getSimulationSource(id!, controller.signal))
    if (current !== revision) return null
    source.value = value
    sourceError.value = ''
    if (value.ready && value.video_url) {
      void simulationMedia(value.video_url, controller.signal).then(blob => {
        if (current !== revision) return
        const url = URL.createObjectURL(blob)
        urls.set('source', url)
        sourceUrl.value = url
      }).catch(() => {
        if (current === revision && !controller.signal.aborted) sourceError.value = '原始录像读取失败。'
      })
    }
    return value
  }

  async function load(retry = false) {
    const id = eventId()
    reset()
    const explicitJob = requestedJobId()
    if ((!id && !explicitJob) || !auth.token) return
    if (id) workspace.rememberEvent(id)
    const savedJob = explicitJob || (id ? workspace.jobFor(id) : null)
    const current = revision
    loading.value = true
    try {
      let valueJob: EventSimulationJob
      if (savedJob && retry && !id) {
        valueJob = await retrySimulationJob(savedJob, controller.signal)
        void readSource(null, current, valueJob.id).catch(() => {
          if (current === revision) sourceError.value = '原始录像读取失败。'
        })
      } else if (savedJob && !retry) {
        try {
          valueJob = await getEventSimulation(savedJob, controller.signal)
        } catch (cause: any) {
          if (current !== revision) return
          if (cause.response?.status === 404) {
            if (!explicitJob) workspace.forgetJob(id, savedJob)
            error.value = explicitJob ? '该重建记录已不可用，请选择其他重建记录。' : '此前重建任务已不可用，点击重新连接可重新提交。'
            return
          }
          throw cause
        }
        if (current !== revision) return
        if (id !== null && valueJob.event_id !== id) {
          workspace.forgetJob(id, savedJob)
          error.value = '保存的重建任务与当前事件不一致，请重新连接。'
          return
        }
        // Completed results remain usable when the original event/video was removed.
        void readSource(id, current, valueJob.source_kind === 'upload' || !id ? valueJob.id : undefined).catch(() => {
          if (current === revision) sourceError.value = '原始事件或录像暂不可用，可继续查看重建结果。'
        })
      } else {
        const value = await readSource(id, current)
        if (current !== revision || !value?.ready || !value.video_url) return
        valueJob = await createEventSimulation(id!, retry, controller.signal)
      }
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

  watch([eventId, requestedJobId, () => auth.sessionKey], () => void load(), { immediate: true, flush: 'sync' })
  onBeforeUnmount(reset)
  return { source, job, loading, error, videoError, sourceUrl, resultUrl, view, mediaLoading, active, load, cancel, selectView,
    playback, playbackLoading, playbackError, loadPlayback, sourceError }
}
