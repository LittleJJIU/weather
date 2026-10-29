<template>
  <main class="preview-column">
    <div class="preview-toolbar">
      <div class="vision-title">
        <span class="preview-kicker">ROBOT VISION</span>
        <h1>机器狗视觉分析</h1>
      </div>

      <div class="mode-switch" aria-label="视觉分析模式">
        <button type="button" :class="{ active: mode === 'realtime' }" @click="setMode('realtime')">
          <component :is="IconMap.VideoCamera" />实时巡检
        </button>
        <button type="button" :class="{ active: mode === 'upload' }" @click="setMode('upload')">
          <component :is="IconMap.UploadFilled" />上传分析
        </button>
      </div>

      <template v-if="mode === 'realtime'">
        <div class="live-indicator" :class="selectedCamera?.status || 'offline'">
          <span></span>{{ statusLabels[selectedCamera?.status || 'offline'] }}
        </div>
      </template>
      <div v-else class="local-analysis-label">
        <component :is="IconMap.Files" /> LOCAL ANALYSIS
      </div>
    </div>

    <div class="vision-stage">
      <div v-show="mode === 'realtime'" class="mode-pane realtime-pane">
        <template v-if="selectedRobot">
          <div class="camera-toolbar">
            <button type="button" :class="{ active: aiEnabled }" :aria-pressed="aiEnabled" @click="aiEnabled = !aiEnabled">
              {{ aiEnabled ? '关闭分割' : '开启分割' }}
            </button>
            <button type="button" @click="connect">重连</button>
          </div>
          <div class="preview-card">
            <img v-if="displayImage" :src="displayImage" class="preview-media" alt="当前摄像头画面" />
            <div v-else class="stream-placeholder">
              <div class="target-reticle"><component :is="IconMap.VideoCamera" /></div>
              <strong>{{ streamError || selectedCamera?.unavailableReason || '等待摄像头视频' }}</strong>
              <small>{{ currentFrame?.model?.message || '摄像头信息会自动更新，可点击重连视频' }}</small>
            </div>
            <button class="camera-arrow previous" type="button" aria-label="上一个摄像头" title="上一个摄像头"
              :disabled="cameras.length < 2" @click="switchCamera(-1)">
              <component :is="IconMap.ArrowLeft" />
            </button>
            <button class="camera-arrow next" type="button" aria-label="下一个摄像头" title="下一个摄像头"
              :disabled="cameras.length < 2" @click="switchCamera(1)">
              <component :is="IconMap.ArrowRight" />
            </button>
            <div class="preview-overlay">
              <i class="corner top-left"></i><i class="corner top-right"></i>
              <i class="corner bottom-left"></i><i class="corner bottom-right"></i>
              <div class="preview-topline">
                <span class="robot-tag">{{ selectedRobot.name }} · {{ selectedCamera ? `${positions[selectedCamera.position]}摄像头` : '未配置摄像头' }}</span>
              </div>
              <div class="preview-metadata">
                <div><span>VIDEO</span><strong>{{ streamError ? 'ERROR' : currentFrame?.status || selectedCamera?.status || 'offline' }}</strong></div>
                <div><span>MODEL</span><strong>{{ aiEnabled ? currentFrame?.model?.status || 'not_loaded' : 'AI OFF' }}</strong></div>
                <div><span>INPUT / AI FPS</span><strong>{{ currentFrame?.inputFps ?? 0 }} / {{ aiEnabled ? currentFrame?.inference?.segmentationFps ?? 0 : 0 }}</strong></div>
                <div><span>INFER / AGE ms</span><strong>{{ currentFrame?.inference?.inferenceMs ?? '—' }} / {{ currentFrame?.inference?.latencyMs ?? '—' }}</strong></div>
              </div>
            </div>
          </div>
          <p class="stream-message">{{ streamError || currentFrame?.unavailableReason || currentFrame?.model?.message || '选择摄像头预览' }}</p>
        </template>
        <div v-else class="preview-card empty-preview">请选择机器狗设备</div>
      </div>

      <div v-show="mode === 'upload'" class="mode-pane upload-pane">
        <UploadAnalysis @alarm-synced="$emit('alarm-synced')" />
      </div>
    </div>
  </main>
</template>

<script setup lang="ts">
import { computed, ref, watch, onUnmounted } from 'vue'
import * as Icons from '@element-plus/icons-vue'
import UploadAnalysis from './UploadAnalysis.vue'
import { getRobotCameras, getRobotVideoTicket, type RobotDevice, type CameraSource, type RealtimeFrame } from '../../api/robotPatrol'

type RobotAnalysisMode = 'realtime' | 'upload'
const props = defineProps<{ selectedRobot: RobotDevice | null; mode: RobotAnalysisMode; connectNonce?: number }>()
const emit = defineEmits<{
  (event: 'update:mode', mode: RobotAnalysisMode): void
  (event: 'alarm-synced'): void
  (event: 'cameras-state', robotId: string, cameras: CameraSource[]): void
}>()
const IconMap = Icons as any
const positions = { left: '左', right: '右', front: '前方', chin: '下巴', bottom: '腹部' }
const statusLabels = { online: '在线', offline: '离线', connecting: '连接中', error: '错误' }
const cameras = ref<CameraSource[]>([])
const selectedCameraId = ref('')
const selectedCamera = computed(() => cameras.value.find(c => c.id === selectedCameraId.value))
const switchCamera = (direction: -1 | 1) => {
  const count = cameras.value.length
  if (count < 2) return
  const index = cameras.value.findIndex(camera => camera.id === selectedCameraId.value)
  const nextIndex = index < 0 ? 0 : (index + direction + count) % count
  selectedCameraId.value = cameras.value[nextIndex].id
}
const aiEnabled = ref(false)
const currentFrame = ref<RealtimeFrame | null>(null)
const streamError = ref('')
const displayImage = computed(() => {
  const f = currentFrame.value
  if (streamError.value || f?.cameraId !== selectedCameraId.value || f?.status !== 'online') return ''
  if (!aiEnabled.value) return f.original || ''
  if (f.model?.status !== 'ready' || f.inference?.cameraId !== selectedCameraId.value) return ''
  // Render the server's complete paired result, never put a mask over a newer raw frame.
  return f.inference.overlay
})
let socket: WebSocket | null = null
let connectVersion = 0
let connectAbort: AbortController | null = null
let listAbort: AbortController | null = null
let poll: ReturnType<typeof setTimeout> | null = null
let disposed = false
const release = () => {
  connectVersion += 1
  connectAbort?.abort()
  connectAbort = null
  if (socket) { socket.onclose = null; socket.onmessage = null; socket.onerror = null; socket.close(); socket = null }
  currentFrame.value = null
}
const publishCameras = () => {
  if (props.selectedRobot) emit('cameras-state', String(props.selectedRobot.id), cameras.value)
}
const connect = async () => {
  release()
  streamError.value = ''
  const camera = selectedCamera.value
  const robot = props.selectedRobot
  if (!robot || !camera || props.mode !== 'realtime') return
  if (!camera.enabled) { streamError.value = camera.unavailableReason || '摄像头未启用'; return }
  const version = connectVersion
  const controller = new AbortController()
  connectAbort = controller
  try {
    const ticket = await getRobotVideoTicket(robot.id, camera.id, aiEnabled.value, controller.signal)
    if (version !== connectVersion || disposed) return
    const url = new URL('/robot-video/ws', window.location.href)
    url.protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    url.searchParams.set('ticket', ticket)
    const ws = new WebSocket(url)
    socket = ws
    ws.onmessage = event => {
      if (version !== connectVersion) return
      try {
        const f = JSON.parse(event.data) as RealtimeFrame
        if (f.cameraId !== selectedCameraId.value) return
        currentFrame.value = f
        cameras.value = cameras.value.map(c => c.id === f.cameraId ? { ...c, sourceType: f.sourceType || c.sourceType, status: f.status, unavailableReason: f.unavailableReason, lastFrameAt: f.lastFrameAt } : c)
        publishCameras()
        streamError.value = ''
      } catch { streamError.value = '视频数据异常，请重连' }
    }
    ws.onerror = () => { if (version === connectVersion) streamError.value = '视频连接失败，请重连' }
    ws.onclose = () => {
      if (version === connectVersion) {
        currentFrame.value = null
        streamError.value = '视频连接已断开，请点击重连（会话最长 30 分钟）'
      }
    }
    ws.onopen = () => ws.send(JSON.stringify({ type: 'ai', enabled: aiEnabled.value }))
  } catch (error) {
    if (version === connectVersion && !controller.signal.aborted) streamError.value = error instanceof Error ? error.message : '视频源未就绪，请重连'
  }
}
const reloadCameras = async () => {
  listAbort?.abort()
  const robotId = props.selectedRobot?.id
  if (robotId == null) return
  const controller = new AbortController()
  listAbort = controller
  try {
    const result = await getRobotCameras(robotId, controller.signal)
    if (disposed || controller.signal.aborted || props.selectedRobot?.id !== robotId) return
    cameras.value = result.cameras.sort((a, b) => ['left', 'right', 'front', 'chin', 'bottom'].indexOf(a.position) - ['left', 'right', 'front', 'chin', 'bottom'].indexOf(b.position))
    publishCameras()
    if (result.error) { streamError.value = result.error; return }
    if (!cameras.value.some(c => c.id === selectedCameraId.value)) {
      const live = cameras.value.find(c => c.enabled && c.sourceType && c.sourceType !== 'demo')
      selectedCameraId.value = live?.id || cameras.value.find(c => c.enabled)?.id || cameras.value[0]?.id || ''
    }
  } catch {
    if (!controller.signal.aborted) streamError.value = '摄像头服务不可达或未登录；请检查服务连接和登录状态'
  }
}
watch(() => props.selectedRobot?.id, () => {
  release(); listAbort?.abort(); cameras.value = []; selectedCameraId.value = ''; streamError.value = ''
  void reloadCameras()
}, { immediate: true })
watch([selectedCameraId, () => props.mode, () => props.connectNonce], () => { void connect() })
watch(aiEnabled, enabled => {
  if (currentFrame.value) currentFrame.value = { ...currentFrame.value, inference: undefined }
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'ai', enabled }))
})
const schedulePoll = () => {
  poll = setTimeout(async () => {
    if (disposed) return
    if (props.mode === 'realtime') await reloadCameras()
    if (!disposed) schedulePoll()
  }, 3000)
}
schedulePoll()
onUnmounted(() => { disposed = true; release(); listAbort?.abort(); if (poll) clearTimeout(poll) })
const setMode = (mode: RobotAnalysisMode) => emit('update:mode', mode)
</script>

<style scoped>
.camera-toolbar { display: flex; flex-wrap: wrap; gap: 6px; padding: 5px; align-items: center; color: #8ccbe8; font-size: 11px; }
.camera-toolbar button, .camera-toolbar select { border: 1px solid #245678; border-radius: 4px; background: #08233c; color: #8ccbe8; padding: 5px 8px; cursor: pointer; }
.camera-toolbar button.active { color: #00eaff; border-color: #00eaff; background: rgba(0,110,160,.35); }
.camera-arrow { position: absolute; top: 50%; z-index: 3; width: 36px; height: 64px; display: grid; place-items: center; transform: translateY(-50%); border: 1px solid rgba(0,234,255,.28); border-radius: 6px; background: rgba(0,20,45,.72); color: #a0e4ff; cursor: pointer; transition: background .15s, border-color .15s; }
.camera-arrow.previous { left: 14px; }.camera-arrow.next { right: 14px; }
.camera-arrow svg { width: 20px; height: 20px; }
.camera-arrow:hover:not(:disabled) { color: #00eaff; border-color: #00eaff; background: rgba(0,70,115,.85); }
.camera-arrow:focus-visible { outline: 2px solid #00eaff; outline-offset: 3px; }
.camera-arrow:disabled { opacity: .3; cursor: default; }
.stream-message { margin: 4px; min-height: 14px; color: #82b5ce; font-size: 11px; }

.preview-column {
  flex: 1; min-width: 0; min-height: 0; padding: 6px; display: flex; flex-direction: column;
  border: 1px solid rgba(0,234,255,.28); border-radius: 8px; background: rgba(0,40,100,.45);
}
.preview-toolbar { height: 50px; flex-shrink: 0; padding: 0 10px; display: flex; align-items: center; gap: 12px; }
.vision-title { margin-right: auto; }
.preview-kicker { display: block; color: #376d8f; font: 8px Consolas,monospace; letter-spacing: 2px; }
.preview-toolbar h1 { margin: 2px 0 0; color: #a0e4ff; font-size: 15px; letter-spacing: 1px; white-space: nowrap; }
.mode-switch { padding: 2px; display: flex; gap: 2px; border: 1px solid rgba(0,180,255,.16); border-radius: 5px; background: rgba(0,26,61,.52); }
.mode-switch button { height: 27px; padding: 0 9px; display: flex; align-items: center; gap: 5px; color: #527d96; cursor: pointer; border: 1px solid transparent; border-radius: 3px; background: transparent; font-size: 9px; font-weight: 600; white-space: nowrap; }
.mode-switch button svg { width: 12px; }.mode-switch button:hover { color: #a7ddeb; }.mode-switch button.active { color: #e6fbff; border-color: rgba(0,234,255,.42); background: linear-gradient(90deg,rgba(0,190,255,.22),rgba(0,110,255,.16)); box-shadow: inset 0 0 8px rgba(0,234,255,.08); }
.live-indicator { display: flex; align-items: center; gap: 5px; color: #64748b; font: 700 9px Consolas,monospace; letter-spacing: 1px; }.live-indicator span { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }.live-indicator.online { color: #22c55e; }.live-indicator.online span { box-shadow: 0 0 8px currentColor; animation: pulse 1.2s infinite; }
.local-analysis-label { display: flex; align-items: center; gap: 5px; color: #00eaff; font: 700 9px Consolas,monospace; letter-spacing: 1px; white-space: nowrap; }.local-analysis-label svg { width: 13px; }
.vision-stage { flex: 1; min-height: 0; position: relative; }
.mode-pane { width: 100%; height: 100%; min-height: 0; }.realtime-pane { display: flex; flex-direction: column; }.upload-pane { background: #041428; border-radius: 5px; overflow: hidden; }
.preview-card { position: relative; flex: 1; min-height: 0; overflow: hidden; border-radius: 5px; background: #041428; }
.preview-media { width: 100%; height: 100%; object-fit: contain; background: #020b16; }
.stream-placeholder { width: 100%; height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 13px; color: #2a6a9a; background: linear-gradient(rgba(0,234,255,.025) 1px,transparent 1px),linear-gradient(90deg,rgba(0,234,255,.025) 1px,transparent 1px),#041428; background-size: 36px 36px; font: 12px Consolas,monospace; letter-spacing: 1.4px; }
.stream-placeholder small { color: #27516e; font-size: 10px; letter-spacing: .5px; }
.target-reticle { position: relative; width: 90px; height: 90px; display: grid; place-items: center; color: #235a7e; }.target-reticle svg { width: 34px; height: 34px; }.target-reticle span { position: absolute; width: 22px; height: 22px; border-color: rgba(0,234,255,.38); border-style: solid; }.target-reticle span:nth-child(1) { top: 0; left: 0; border-width: 2px 0 0 2px; }.target-reticle span:nth-child(2) { top: 0; right: 0; border-width: 2px 2px 0 0; }.target-reticle span:nth-child(3) { bottom: 0; left: 0; border-width: 0 0 2px 2px; }.target-reticle span:nth-child(4) { right: 0; bottom: 0; border-width: 0 2px 2px 0; }
.preview-overlay { position: absolute; inset: 0; padding: 12px; pointer-events: none; display: flex; flex-direction: column; justify-content: space-between; }.corner { position: absolute; width: 18px; height: 18px; border: 2px solid rgba(0,234,255,.48); }.corner.top-left { top: 8px; left: 8px; border-right: 0; border-bottom: 0; }.corner.top-right { top: 8px; right: 8px; border-left: 0; border-bottom: 0; }.corner.bottom-left { bottom: 8px; left: 8px; border-top: 0; border-right: 0; }.corner.bottom-right { right: 8px; bottom: 8px; border-top: 0; border-left: 0; }
.preview-topline { z-index: 1; display: flex; align-items: center; justify-content: flex-end; }.robot-tag { max-width: 85%; padding: 6px 10px; color: #a0e4ff; border: 1px solid rgba(0,234,255,.25); border-radius: 4px; background: rgba(0,20,45,.85); font-size: 11px; font-weight: 700; overflow-wrap: anywhere; }
.preview-metadata { z-index: 1; width: fit-content; max-width: 94%; padding: 7px 11px; display: flex; gap: 22px; background: linear-gradient(90deg,rgba(0,8,20,.9),rgba(0,8,20,.52)); border-top: 1px solid rgba(0,234,255,.15); }.preview-metadata div { min-width: 70px; display: flex; flex-direction: column; gap: 3px; }.preview-metadata span { color: #46677b; font-size: 8px; letter-spacing: 1px; }.preview-metadata strong { overflow: hidden; color: #d7edf7; font: 12px Consolas,monospace; text-overflow: ellipsis; white-space: nowrap; }.preview-metadata strong.online { color: #22c55e; }.preview-metadata strong.offline { color: #ff4d4f; }
.scanline { position: absolute; top: 0; left: 0; right: 0; height: 1px; background: rgba(0,234,255,.3); animation: scan 5s linear infinite; }.empty-preview { display: grid; place-items: center; color: #2a6a9a; font: 12px Consolas,monospace; }
@keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .3; } } @keyframes scan { 0% { top: 0; opacity: 0; } 10%,90% { opacity: .5; } 100% { top: 100%; opacity: 0; } }
@media (max-width: 1500px) { .preview-metadata { gap: 12px; }.preview-metadata div { min-width: 58px; } }
</style>
