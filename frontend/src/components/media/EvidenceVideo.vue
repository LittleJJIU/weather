<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getEventTracking } from '../../api/eventEvidence'
import { useAuthStore } from '../../store/auth'
import { containedVideoRect, targetFrameAt, trackingIndex } from '../../utils/evidenceTracking'
import type { EvidenceTargetFrame, EvidenceTracking } from '../../types/evidence'

const props = defineProps<{ src: string; eventId?: number | null; initialTime?: number }>()
const emit = defineEmits<{ (event: 'error', value: Event): void; (event: 'loadedmetadata', value: Event): void }>()
const auth = useAuthStore()
const root = ref<HTMLElement>()
const stage = ref<HTMLElement>()
const video = ref<HTMLVideoElement>()
const canvas = ref<HTMLCanvasElement>()
const tracking = ref<EvidenceTracking | null>(null)
const showTarget = ref(true)
const loading = ref(false)
const notice = ref('')
const targetPresent = ref(false)
const modeLabel = computed(() => tracking.value?.mode === 'trigger_only' ? 'T1 · 触发时刻定位' : 'T1 · 待核对目标')
let index = new Map<number, EvidenceTargetFrame>()
let controller: AbortController | null = null
let revision = 0, attempts = 0, seekApplied = false
let frameCallback: number | null = null, animation: number | null = null
let observer: ResizeObserver | null = null
let disposed = false

function draw(seconds = video.value?.currentTime || 0) {
  const element = video.value, layer = canvas.value, container = stage.value
  if (!element || !layer || !container) return
  const width = container.clientWidth, height = container.clientHeight
  const ratio = Math.min(window.devicePixelRatio || 1, 2)
  if (layer.width !== Math.round(width * ratio) || layer.height !== Math.round(height * ratio)) {
    layer.width = Math.round(width * ratio); layer.height = Math.round(height * ratio)
  }
  const ctx = layer.getContext('2d')
  if (!ctx) return
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
  ctx.clearRect(0, 0, width, height)
  const frame = tracking.value ? targetFrameAt(index, tracking.value.fps, seconds) : null
  targetPresent.value = !!frame?.bbox
  if (!showTarget.value || !frame?.bbox || element.seeking || !element.videoWidth) return
  const rect = containedVideoRect(width, height, element.videoWidth, element.videoHeight)
  const [x1, y1, x2, y2] = frame.bbox
  const left = rect.x + x1 * rect.width, top = rect.y + y1 * rect.height
  ctx.strokeStyle = '#ffd666'; ctx.lineWidth = 2
  ctx.setLineDash(frame.state === 'trigger_hint' ? [5, 4] : [])
  ctx.strokeRect(left, top, (x2 - x1) * rect.width, (y2 - y1) * rect.height)
  ctx.setLineDash([])
  ctx.font = '14px sans-serif'
  ctx.fillStyle = 'rgba(12, 24, 36, .85)'
  ctx.fillRect(left, Math.max(rect.y, top - 22), 32, 21)
  ctx.fillStyle = '#ffd666'; ctx.fillText('T1', left + 6, Math.max(rect.y + 16, top - 7))
}

function stop() {
  if (frameCallback !== null) video.value?.cancelVideoFrameCallback?.(frameCallback)
  if (animation !== null) cancelAnimationFrame(animation)
  frameCallback = null; animation = null
}
function play() {
  stop()
  const element = video.value
  if (!element || element.paused || element.ended) return
  if (element.requestVideoFrameCallback) {
    frameCallback = element.requestVideoFrameCallback((_now, data) => { frameCallback = null; draw(data.mediaTime); play() })
  } else animation = requestAnimationFrame(() => { animation = null; draw(); play() })
}
function pause() { stop(); draw() }
function timeupdate() { if (video.value?.paused || !video.value?.requestVideoFrameCallback) draw() }
function seek() {
  const element = video.value
  if (!element || !element.readyState || seekApplied) return
  const requested = props.initialTime ?? (tracking.value?.mode === 'trigger_only' ? tracking.value.triggerSeconds : undefined)
  if (requested != null && element.paused && (props.initialTime !== undefined || element.currentTime === 0)) {
    element.currentTime = Math.max(0, Math.min(requested, element.duration || requested))
    seekApplied = true
  }
}
async function loadTracking() {
  const eventId = props.eventId
  if (!eventId || !Number.isSafeInteger(eventId) || loading.value || attempts >= 3) return
  attempts++
  const current = revision, token = auth.token
  const abort = new AbortController(); controller = abort; loading.value = true
  try {
    const data = await getEventTracking(eventId, abort.signal)
    if (current !== revision || token !== auth.token || props.eventId !== eventId) return
    if (data.eventId !== eventId || !Array.isArray(data.frames)) throw new Error('Invalid tracking data')
    tracking.value = data; index = trackingIndex(data); notice.value = data.note
    seek(); draw()
  } catch {
    if (current === revision) notice.value = '定位资料暂不可用，可继续查看原片。'
  } finally { if (current === revision) loading.value = false }
}
function metadata(event: Event) {
  seek(); draw(); emit('loadedmetadata', event)
  if (!tracking.value) void loadTracking()
}
function reset() {
  revision++; controller?.abort(); controller = null; stop()
  tracking.value = null; index = new Map(); notice.value = ''; loading.value = false
  attempts = 0; seekApplied = false; showTarget.value = true; targetPresent.value = false
  const current = revision
  void nextTick(() => { if (!disposed && current === revision) { draw(); seek(); void loadTracking() } })
}
async function fullscreen() {
  try {
    if (document.fullscreenElement === root.value) await document.exitFullscreen()
    else await root.value?.requestFullscreen()
  } catch { /* Fullscreen is optional; playback remains available. */ }
}
watch([() => props.src, () => props.eventId, () => auth.token], reset, { immediate: true })
watch(showTarget, () => draw())
watch(() => props.initialTime, () => { seekApplied = false; seek(); draw() })
onMounted(() => {
  observer = new ResizeObserver(() => draw())
  if (stage.value) observer.observe(stage.value)
})
onBeforeUnmount(() => { disposed = true; revision++; controller?.abort(); stop(); observer?.disconnect() })
</script>

<template>
  <div ref="root" class="evidence-video">
    <div ref="stage" class="evidence-stage">
      <video ref="video" :src="src" controls playsinline preload="metadata" controlslist="nofullscreen"
        disablepictureinpicture @loadedmetadata="metadata" @play="play" @pause="pause" @ended="pause"
        @seeking="draw()" @seeked="draw()" @timeupdate="timeupdate" @error="emit('error', $event)" />
      <canvas ref="canvas" class="evidence-target-layer" aria-hidden="true"></canvas>
    </div>
    <div class="evidence-toolbar">
      <button v-if="tracking?.available" type="button" :aria-pressed="showTarget" @click="showTarget = !showTarget">
        {{ showTarget ? '隐藏目标框' : '显示目标框' }}
      </button>
      <span v-if="tracking?.available">{{ modeLabel }}{{ showTarget && !targetPresent ? ' · 该时刻无可靠定位' : '' }}</span>
      <span v-else-if="loading">正在读取定位资料…</span>
      <button type="button" class="fullscreen" @click="fullscreen">全屏播放</button>
    </div>
    <p v-if="notice" class="evidence-note">{{ notice }}</p>
    <p v-if="tracking?.legacyAnnotated" class="evidence-note">原录像已烧录标注，开关只能隐藏新增定位框。</p>
  </div>
</template>

<style scoped>
.evidence-video { width: 100%; min-width: 0; color: #a8c8e8; background: #071727; }
.evidence-stage { position: relative; width: 100%; aspect-ratio: 16 / 9; max-height: 60vh; min-height: 120px; }
video { display: block; width: 100%; height: 100%; object-fit: contain; }
.evidence-target-layer { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.evidence-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 7px 10px; font-size: 11px; }
button { color: #b9e5ff; background: rgba(0, 135, 190, .16); border: 1px solid #3b6a8a; border-radius: 4px; padding: 4px 8px; cursor: pointer; }
.fullscreen { margin-left: auto; }
.evidence-note { margin: 0; padding: 2px 10px 7px; font-size: 11px; line-height: 1.5; }
.evidence-video:fullscreen { display: flex; flex-direction: column; height: 100%; }
.evidence-video:fullscreen .evidence-stage { flex: 1; aspect-ratio: auto; max-height: none; }
</style>
