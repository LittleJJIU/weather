<script setup lang="ts">
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { parseSimulationEventId, parseSimulationJobId } from '../../api/eventSimulation'
import EvidenceVideo from '../media/EvidenceVideo.vue'
import { useEventSimulation } from './useEventSimulation'
import ReconstructionHistory from './ReconstructionHistory.vue'
import ReconstructionUpload from './ReconstructionUpload.vue'
import { Upload, VideoCamera } from '@element-plus/icons-vue'
import { useSimulationStore } from '../../store/simulation'
import VehicleMetrics from './replay/VehicleMetrics.vue'
import { frameAt, posesAt } from './replay/kinematics'
import { useReplayClock } from './replay/useReplayClock'
import type { EventSimulationJob, EventSimulationStatus, SimulationView, SimulationHistoryItem } from '../../types/eventSimulation'

const SceneViewport = defineAsyncComponent(() => import('./replay/SceneViewport.vue'))
const route = useRoute()
const router = useRouter()
const simulationStore = useSimulationStore()
const requestedJobId = computed(() => parseSimulationJobId(route.query.jobId))
const eventId = computed(() => route.query.jobId !== undefined && !requestedJobId.value ? null : parseSimulationEventId(route.query.eventId))
const hasSelection = computed(() => !!eventId.value || !!requestedJobId.value)
const uploadOpen = ref(false)
const sourceMeta = computed(() => [source.value?.source_kind === 'upload' ? '手动上传' : source.value?.device_id, source.value?.timestamp?.replace('T', ' ').slice(0,19),
  source.value?.source_target_id ? `原记录目标 #${source.value.source_target_id}` : null].filter(Boolean))
const { source, job, loading, error, videoError, sourceUrl, resultUrl, view, mediaLoading, active, load, cancel, selectView,
  playback, playbackLoading, playbackError, loadPlayback, sourceError } = useEventSimulation(() => eventId.value, () => requestedJobId.value)
function openHistory(item: SimulationHistoryItem) {
  void router.replace({ path: '/simulation', query: { mode: 'reconstruction', ...(item.event_id ? {eventId: String(item.event_id)} : {}), jobId: item.id } })
}
function uploadedVideo(value: EventSimulationJob) {
  void router.replace({ path: '/simulation', query: { mode: 'reconstruction', jobId: value.id } })
}
async function retryReconstruction() {
  await load(true)
  if (job.value) void router.replace({ path: '/simulation', query: { mode: 'reconstruction', ...(job.value.event_id ? {eventId: String(job.value.event_id)} : {}), jobId: job.value.id } })
}
function deletedHistory(item: SimulationHistoryItem, next: SimulationHistoryItem | null) {
  simulationStore.forgetSelection(item.id)
  if ((job.value?.id || requestedJobId.value) !== item.id) return
  if (next) openHistory(next)
  else void router.replace({ path: '/simulation', query: { mode: 'reconstruction' } })
}
const display = ref<'interactive' | 'video'>('interactive')
const selected = ref(''), compare = ref('nearest'), neighbor = ref('')
const originalDuration = ref(0)
const workspace = ref<HTMLElement>()
const duration = computed(() => playback.value?.duration_seconds || originalDuration.value)
const { time, playing, rate, toggle, seek, stop } = useReplayClock(() => duration.value)
const poses = computed(() => playback.value ? posesAt(playback.value, time.value) : [])
const evidence = ref<InstanceType<typeof EvidenceVideo>>()
const video = ref<HTMLVideoElement>()
let videoPlayPending = false
const statusLabels: Record<EventSimulationStatus, string> = {
  queued: '排队中', running: '重建中', completed: '重建完成', failed: '重建失败', cancelled: '已取消', needs_evidence: '证据不足', deleting: '清理中',
}
const statusLabel = computed(() => job.value ? statusLabels[job.value.status] : '准备中')
const views: { key: SimulationView; label: string }[] = [
  { key: 'oblique', label: '三维斜视' }, { key: 'overview', label: '全场俯视' }, { key: 'follow', label: '车辆跟随' },
]
const timeLabel = (seconds: number) => `${Math.floor(seconds / 60).toString().padStart(2, '0')}:${(seconds % 60).toFixed(2).padStart(5, '0')}`
const triggerAvailable = computed(() => source.value?.trigger_seconds != null && source.value.trigger_seconds <= duration.value)
watch(playback, data => {
  if (!data) { selected.value = ''; neighbor.value = ''; return }
  selected.value = (data.vehicles.find(v => v.is_event_target) || data.vehicles.find(v => v.samples[0]) || data.vehicles[0])?.id || ''
  compare.value = 'nearest'
})
watch(source, value => { if (!value) { stop(); originalDuration.value = 0 } })
watch(selected, id => { if (compare.value === id) compare.value = 'nearest' })
watch(eventId, () => { stop(); seek(0); display.value = 'interactive'; originalDuration.value = 0 })
watch(requestedJobId, () => { stop(); seek(0); display.value = 'interactive' })
function syncMedia() {
  evidence.value?.syncPlayback(time.value, playing.value, rate.value)
  const element = video.value
  if (!element || element.readyState < 1) return
  if (Math.abs(element.currentTime - time.value) > (playing.value ? .3 : .015)) element.currentTime = Math.min(time.value, element.duration)
  element.playbackRate = rate.value
  if (playing.value && element.paused && !videoPlayPending) {
    videoPlayPending = true
    void element.play().catch(() => {}).finally(() => { videoPlayPending = false })
  } else if (!playing.value && !element.paused) element.pause()
}
watch([time, playing, rate], syncMedia, { flush: 'post' })
function sourceMetadata(event: Event) {
  originalDuration.value = (event.target as HTMLVideoElement).duration || 0
  syncMedia()
}
function resultMetadata(event: Event) {
  if (!duration.value) originalDuration.value = (event.target as HTMLVideoElement).duration || 0
  syncMedia()
}
function step(direction: number) {
  stop()
  const times = playback.value?.times
  if (!times) { seek(time.value + direction / 30); return }
  const index = frameAt(times, time.value + (direction < 0 ? -.00001 : 0))
  seek(times[Math.max(0, Math.min(times.length - 1, index + (direction > 0 ? 1 : 0)))])
}
function switchView(selectedView: SimulationView) { void selectView(selectedView) }
async function fullscreenComparison() {
  try {
    if (document.fullscreenElement === workspace.value) await document.exitFullscreen()
    else await workspace.value?.requestFullscreen()
  } catch { /* The normal comparison layout remains usable. */ }
}
</script>

<template>
  <section ref="workspace" class="event-reconstruction">
    <header class="event-header" :class="{ 'has-event': hasSelection }">
      <div class="event-heading">
        <div class="eyebrow">仿真工厂 <span>/</span> 事件重建</div>
        <h2 v-if="hasSelection">{{ source?.title || job?.source_name || '事件重建' }} <span v-if="eventId">#{{ eventId }}</span></h2>
        <div v-if="hasSelection && sourceMeta.length" class="event-meta"><template v-for="(item,index) in sourceMeta" :key="index"><i v-if="index" /><span>{{item}}</span></template></div>
      </div>
      <div class="header-actions">
        <button class="upload-video-button" @click="uploadOpen=true"><Upload />上传视频</button>
        <ReconstructionHistory :current-id="job?.id || requestedJobId || ''" :auto-restore="!uploadOpen && !hasSelection && route.query.eventId === undefined && route.query.jobId === undefined" @select="openHistory" @deleted="deletedHistory" />
        <span v-if="hasSelection" class="status-badge" :class="job?.status" role="status"><b aria-hidden="true"></b>{{ statusLabel }}</span>
        <router-link v-if="eventId" class="event-back-link" to="/">返回实时告警 ↗</router-link>
      </div>
    </header>
    <div v-if="!hasSelection" class="empty-panel">
      <span class="empty-symbol"><VideoCamera /></span><h2>选择录像开始重建</h2>
      <p>上传本地视频，或从实时告警与重建记录打开录像。</p>
      <div class="empty-actions"><button class="upload-video-button primary-upload" @click="uploadOpen=true"><Upload />上传视频</button><router-link class="primary-link" to="/">前往实时告警 ↗</router-link></div>
    </div>
    <template v-else>
      <div v-if="error" class="notice error" role="alert">{{ error }} <button @click="load()">重新连接</button></div>
      <div class="workspace-grid">
        <main class="scene-column">
          <section class="panel reconstruction-panel">
            <header class="panel-header"><div class="panel-title"><span class="panel-index">01</span><h3>空间重建</h3><span v-if="playback" class="vehicle-count">{{ poses.length }} / {{ playback.vehicles.length }} 辆</span></div>
              <div class="segmented" aria-label="结果显示模式"><button :aria-pressed="display === 'interactive'" @click="display = 'interactive'">自由视角</button><button :aria-pressed="display === 'video'" @click="display = 'video'">导出视频</button></div>
            </header>
            <div class="main-stage">
              <SceneViewport v-if="display === 'interactive' && playback" :key="playback.job_id" :data="playback" :poses="poses" :selected="selected" :compare="neighbor" @select="selected = $event" />
              <template v-else-if="display === 'video' && resultUrl">
                <video ref="video" :src="resultUrl" playsinline preload="metadata" @loadedmetadata="resultMetadata" />
                <div class="export-view-switch"><button v-for="item in views" :key="item.key" :aria-pressed="view === item.key" :disabled="!job?.views[item.key] || mediaLoading" @click="switchView(item.key)">{{ item.label }}</button></div>
                <span v-if="mediaLoading" class="stage-tag">正在读取视角…</span>
              </template>
              <div v-else class="stage-placeholder">
                <div class="placeholder-orbit" aria-hidden="true"><span></span></div>
                <h3>{{ playbackError && display === 'interactive' ? '交互场景暂不可用' : job?.message || (loading ? '正在准备重建任务' : '等待事件录像') }}</h3>
                <p v-if="playbackLoading">正在读取车辆轨迹与道路表面…</p>
                <p v-else-if="playbackError && display === 'interactive'">{{ playbackError }}</p>
                <p v-else-if="source && !source.ready">{{ source.message }}</p>
                <p v-else>自动完成道路估计、轨迹重建与三维回放</p>
                <div v-if="active && job" class="progress"><span :style="{width: `${job.progress}%`}"></span></div>
                <div v-if="active && job" class="progress-label">{{ job.progress }}% <button :disabled="job.cancel_requested" @click="cancel">{{ job.cancel_requested ? '取消中…' : '取消任务' }}</button></div>
                <div v-if="playbackError" class="placeholder-actions"><button @click="loadPlayback">重试交互场景</button><button @click="display = 'video'">查看导出视频</button></div>
                <button v-if="job && !active && job.status !== 'completed' && job.status !== 'deleting'" @click="retryReconstruction" :disabled="loading">重新重建</button>
              </div>
            </div>
            <div class="timeline">
              <div class="timeline-track"><span>{{ timeLabel(time) }}</span><input type="range" min="0" :max="duration || 1" step="0.001" :value="time" :disabled="!duration" aria-label="事件回放时间" @input="seek(Number(($event.target as HTMLInputElement).value))"/><span>{{ timeLabel(duration) }}</span></div>
              <div class="playback-toolbar"><div class="transport"><button :disabled="!duration" aria-label="上一帧" @click="step(-1)">|‹</button><button class="play-button" :disabled="!duration" :aria-label="playing ? '暂停回放' : '播放回放'" @click="toggle">{{ playing ? 'Ⅱ 暂停' : '▶ 播放' }}</button><button :disabled="!duration" aria-label="下一帧" @click="step(1)">›|</button></div>
                <div class="timeline-options"><button v-if="triggerAvailable" @click="seek(source!.trigger_seconds!)">定位触发时刻</button><label>倍速 <select v-model.number="rate" aria-label="回放倍速"><option :value=".5">0.5×</option><option :value="1">1×</option><option :value="2">2×</option></select></label><span>原片与重建同步</span></div>
              </div>
            </div>
          </section>
          <p v-if="videoError" class="notice error" role="alert">{{ videoError }} <button @click="switchView(view)">重试视频</button></p>
          <section class="panel reconstruction-info">
            <div class="info-summary"><div><span class="info-dot"></span><strong>{{ active ? '后台正在处理视频' : playback ? '已加载完整时序轨迹' : statusLabel }}</strong><span v-if="playback">{{ playback.times.length }} 帧 · {{ playback.duration_seconds.toFixed(2) }} 秒</span></div><span v-if="source?.trigger_seconds != null">事件触发 {{ source.trigger_seconds.toFixed(2) }} s</span></div>
          </section>
        </main>
        <aside class="analysis-column">
          <div v-if="playback" class="panel"><VehicleMetrics :data="playback" :poses="poses" :time="time" :selected="selected" :compare="compare" @select="selected = $event" @compare="compare = $event" @neighbor="neighbor = $event" /></div>
          <section v-else class="panel analysis-empty"><div class="panel-title"><span class="panel-index">02</span><h3>车辆分析</h3></div><p>重建完成后可点选车辆，查看速度曲线、行程与车辆间距。</p><span>速度 / km/h</span><strong>—</strong><div class="empty-chart"></div></section>
          <section class="panel source-panel"><header class="panel-header"><div class="panel-title"><span class="panel-index">02</span><h3>{{job?.source_kind === 'upload' ? '原始视频' : '原始事件录像'}}</h3></div><button class="comparison-fullscreen" @click="fullscreenComparison">全屏对照</button></header>
            <template v-if="sourceUrl">
              <EvidenceVideo ref="evidence" :src="sourceUrl" :event-id="eventId" :initial-time="0" :controls="false" @loadedmetadata="sourceMetadata" @error="sourceError='浏览器无法播放该原片编码，可继续查看重建结果。'" />
              <p v-if="sourceError" class="source-playback-error" role="alert">{{sourceError}}</p>
            </template>
            <div v-else class="source-placeholder">{{ sourceError || source?.message || '正在读取事件录像…' }}<button v-if="source && !source.ready" @click="load()" :disabled="loading">重新读取</button></div>
          </section>
        </aside>
      </div>
    </template>
    <ReconstructionUpload v-if="uploadOpen" @close="uploadOpen=false" @uploaded="uploadedVideo" />
  </section>
</template>

<style scoped src="./eventReconstruction.css"></style>
