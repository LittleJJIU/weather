<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { parseSimulationEventId } from '../../api/eventSimulation'
import EvidenceVideo from '../media/EvidenceVideo.vue'
import { useEventSimulation } from './useEventSimulation'
import type { EventSimulationStatus, SimulationView } from '../../types/eventSimulation'

const route = useRoute()
const eventId = computed(() => parseSimulationEventId(route.query.eventId))
const { source, job, loading, error, videoError, sourceUrl, resultUrl, view, mediaLoading, active, load, cancel, selectView } = useEventSimulation(() => eventId.value)
const views = computed<{ key: SimulationView; label: string }[]>(() => [
  { key: 'oblique', label: '三维斜视' }, { key: 'overview', label: '全场俯视' },
  { key: 'follow', label: job.value?.target?.status === 'matched' ? '目标跟随' : '车辆跟随' },
])
const video = ref<HTMLVideoElement>()
let savedTime = 0, resumePlayback = false
function changeView(selected: SimulationView) {
  savedTime = video.value?.currentTime || 0
  resumePlayback = !!video.value && !video.value.paused
  video.value?.pause()
  void selectView(selected)
}
watch(eventId, () => { savedTime = 0; resumePlayback = false })
function restorePlayback() {
  if (!video.value) return
  video.value.currentTime = Math.min(savedTime, video.value.duration || savedTime)
  if (resumePlayback) void video.value.play().catch(() => {})
}
const statusLabels: Record<EventSimulationStatus, string> = {
  queued: '排队中', running: '重建中', completed: '已完成', failed: '失败', cancelled: '已取消', needs_evidence: '证据不足',
}
const statusLabel = computed(() => job.value ? statusLabels[job.value.status] : '读取事件')
const targetNote = computed(() => {
  const target = job.value?.target
  if (!target) return ''
  return target.status === 'matched' ? '金色轮廓与EVENT标签表示事件目标。' : target.note
})
</script>

<template>
  <section class="event-reconstruction">
    <div v-if="!eventId" class="empty-panel">
      <h2>真实事件三维重建</h2>
      <p>从实时告警详情点击“3D仿真”，将事件录像带入此处。</p>
      <router-link to="/">前往实时告警</router-link>
    </div>
    <template v-else>
      <header class="event-header">
        <div><span class="eyebrow">真实事件重建</span><h2>事件 #{{ eventId }} <span v-if="source">· {{ source.title }}</span></h2></div>
        <router-link to="/">返回实时告警</router-link>
      </header>
      <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load()">重新连接</button></p>
      <div class="event-grid">
        <aside class="event-details panel">
          <h3>事件资料</h3>
          <p v-if="loading && !source">正在读取录像与任务…</p>
          <dl v-if="source">
            <dt>事件类型</dt><dd>{{ source.title }}</dd>
            <dt>触发时间</dt><dd>{{ source.timestamp.replace('T', ' ') }}</dd>
            <dt>所属设备</dt><dd>{{ source.device_id || '未知设备' }}</dd>
            <dt>录像内触发时刻</dt><dd>{{ source.trigger_seconds == null ? '暂无时间资料' : `${source.trigger_seconds.toFixed(2)} 秒` }}</dd>
            <dt>原记录目标</dt><dd>{{ source.source_target_id ? `#${source.source_target_id}` : '全景事件或无单车定位' }}</dd>
          </dl>
          <p v-if="source && !source.ready" class="notice">{{ source.message }}</p>
          <button v-if="source && !source.ready" @click="load()" :disabled="loading">重新读取录像</button>
          <div v-if="job" class="job-state">
            <h3>重建任务 <span :class="job.status">{{ statusLabel }}</span></h3>
            <p>{{ job.message }}</p>
            <div v-if="active" class="progress" role="progressbar" :aria-valuenow="job.progress" aria-valuemin="0" aria-valuemax="100" aria-label="重建阶段进度"><span :style="{ width: `${job.progress}%` }"></span></div>
            <small>{{ job.algorithm_version }} · 任务 {{ job.id.slice(0, 8) }}</small>
            <button v-if="active" class="cancel" @click="cancel" :disabled="job.cancel_requested">{{ job.cancel_requested ? '正在取消…' : '取消任务' }}</button>
            <button v-else-if="job.status !== 'completed'" @click="load(true)" :disabled="loading">重新重建</button>
          </div>
          <p v-if="targetNote" class="target-note">{{ targetNote }}</p>
        </aside>
        <main class="event-videos">
          <section class="panel result-panel">
            <header class="video-header"><h3>三维重建结果</h3><div class="view-buttons" aria-label="三维视角"><button v-for="item in views" :key="item.key" :disabled="!job?.views[item.key]" :aria-pressed="view === item.key" @click="changeView(item.key)">{{ item.label }}</button></div></header>
            <div class="result-stage">
              <video v-if="resultUrl" ref="video" :src="resultUrl" controls playsinline preload="metadata" @loadedmetadata="restorePlayback" />
              <div v-else class="video-placeholder">{{ job?.message || (loading ? '正在准备事件重建…' : '暂无三维重建结果') }}</div>
              <div v-if="mediaLoading" class="media-loading">正在读取所选视角…</div>
            </div>
            <p v-if="videoError" class="notice error" role="alert">{{ videoError }} <button v-if="job?.status === 'completed'" @click="changeView(view)">重试播放</button></p>
            <p v-for="warning in job?.warnings || []" :key="warning" class="result-warning">{{ warning }}</p>
          </section>
          <section class="panel source-panel">
            <header class="video-header"><h3>原始事件录像</h3><span>与三维结果对应的证据视频</span></header>
            <EvidenceVideo v-if="sourceUrl" :src="sourceUrl" :event-id="eventId" />
            <div v-else class="source-placeholder">{{ source?.message || '正在读取事件录像…' }}</div>
          </section>
        </main>
      </div>
    </template>
  </section>
</template>

<style scoped>
.event-reconstruction {
  height: 100%;
  min-height: 0;
  overflow: auto;
  color: #d8eafa;
  padding: 18px;
  box-sizing: border-box;
}
.event-header, .video-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}
.event-header {
  margin-bottom: 16px;
}
.eyebrow {
  color: #5ed2f4;
  font-size: 12px;
}
h2 {
  margin: 6px 0;
  font-size: 19px;
}
h2 span {
  font-size: 15px;
  font-weight: 400;
}
h3 {
  margin: 0 0 12px;
  font-size: 14px;
}
a {
  color: #69d8ff;
  font-size: 12px;
}
.event-grid {
  display: grid;
  grid-template-columns: minmax(230px, 290px) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.panel {
  border: 1px solid #25445e;
  border-radius: 9px;
  background: rgba(5, 23, 40, .9);
  min-width: 0;
}
.event-details {
  padding: 18px;
}
dl {
  margin: 0;
}
dt {
  font-size: 11px;
  color: #86a9c7;
  margin-top: 16px;
}
dd {
  margin: 5px 0 0;
  font-size: 13px;
  overflow-wrap: anywhere;
  line-height: 1.6;
}
.event-videos {
  display: grid;
  gap: 16px;
}
.video-header {
  padding: 14px;
  border-bottom: 1px solid #25445e;
}
.video-header h3 {
  margin: 0;
}
.video-header span {
  color: #8eacc5;
  font-size: 11px;
}
.result-stage {
  position: relative;
  background: #030d17;
  aspect-ratio: 16 / 9;
}
video {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}
.video-placeholder, .source-placeholder {
  display: grid;
  place-items: center;
  min-height: 180px;
  height: 100%;
  color: #8daccc;
  font-size: 13px;
  padding: 20px;
  box-sizing: border-box;
}
.media-loading {
  position: absolute;
  top: 12px;
  left: 12px;
  background: #07233ce8;
  padding: 8px;
  border-radius: 4px;
  font-size: 12px;
}
button {
  background: #0c3551;
  color: #c4e9ff;
  border: 1px solid #32627e;
  padding: 7px 11px;
  border-radius: 5px;
  cursor: pointer;
  font-size: 12px;
}
button:disabled {
  opacity: .5;
  cursor: not-allowed;
}
button[aria-pressed="true"] {
  border-color: #55c8ee;
  background: #155575;
}
.view-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.job-state {
  border-top: 1px solid #28465f;
  margin-top: 22px;
  padding-top: 18px;
}
.job-state h3 span {
  float: right;
  font-size: 11px;
  color: #80cdec;
}
.job-state p, .notice, .target-note, .result-warning {
  font-size: 12px;
  line-height: 1.7;
}
.job-state small {
  display: block;
  overflow-wrap: anywhere;
  color: #8ba9c0;
  font-size: 10px;
  margin: 12px 0;
}
.job-state .completed {
  color: #73d5ac;
}
.job-state .failed, .job-state .needs_evidence {
  color: #ffc46e;
}
.progress {
  height: 6px;
  background: #18354a;
  border-radius: 3px;
  overflow: hidden;
}
.progress span {
  display: block;
  height: 100%;
  background: #36afda;
}
.notice {
  padding: 10px;
  background: #10314b;
  border-radius: 5px;
}
.error {
  color: #ffc3b3;
}
.target-note {
  color: #ffcf75;
}
.result-warning {
  color: #98afc5;
  padding: 0 14px;
}
.empty-panel {
  display: grid;
  place-content: center;
  height: 100%;
  text-align: center;
}
.empty-panel p {
  color: #8facc4;
  font-size: 13px;
}
@media (max-width: 1000px) {
  .event-grid {
    grid-template-columns: 1fr;
  }
  .event-details dl {
    display: grid;
    grid-template-columns: 130px minmax(0, 1fr);
    align-items: baseline;
  }
  .event-details dt {
    margin-top: 7px;
  }
  .event-details dd {
    margin: 0;
  }
  .event-reconstruction {
    padding: 12px;
  }
}
</style>
