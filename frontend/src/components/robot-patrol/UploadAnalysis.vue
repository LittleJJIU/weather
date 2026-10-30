<template>
  <div class="upload-analysis">
    <input
      ref="fileInputRef"
      class="hidden-input"
      type="file"
      accept=".jpg,.jpeg,.png,.mp4,image/jpeg,image/png,video/mp4"
      @change="handleFileInput"
    />

    <div
      v-if="!selectedFile"
      class="drop-zone"
      :class="{ dragging: isDragging }"
      @click="openFilePicker"
      @dragenter.prevent="isDragging = true"
      @dragover.prevent="isDragging = true"
      @dragleave.prevent="handleDragLeave"
      @drop.prevent="handleDrop"
    >
      <div class="upload-target">
        <i class="target-corner tl"></i><i class="target-corner tr"></i>
        <i class="target-corner bl"></i><i class="target-corner br"></i>
        <component :is="IconMap.UploadFilled" />
      </div>
      <strong>{{ isDragging ? '释放文件开始选择' : '拖拽图片或视频到这里' }}</strong>
      <span>或</span>
      <button type="button" @click.stop="openFilePicker">选择文件</button>
      <small>JPG / JPEG / PNG ≤ 20MB · MP4 ≤ 200MB</small>
    </div>

    <div v-else class="analysis-workspace">
      <div class="file-toolbar">
        <div class="file-identity">
          <span class="file-icon"><component :is="fileType === 'image' ? IconMap.Picture : IconMap.VideoCamera" /></span>
          <div>
            <strong>{{ selectedFile.name }}</strong>
            <small>{{ formatFileSize(selectedFile.size) }} · {{ fileType === 'image' ? '图片' : '视频' }}</small>
          </div>
        </div>
        <div class="toolbar-actions">
          <button v-if="syncStatus === 'error' && (imageResult || videoResult)" class="sync-action" type="button" @click="syncResultToAlarm">
            <component :is="IconMap.Upload" />重新同步
          </button>
          <button v-if="uploadStatus === 'ready' || uploadStatus === 'error' || videoPlaybackError" class="primary-action" type="button" @click="startAnalysis">
            <component :is="IconMap.Aim" />{{ uploadStatus === 'error' || videoPlaybackError ? '重新分析' : '开始分析' }}
          </button>
          <button class="ghost-action" type="button" :disabled="isBusy" @click="resetAnalysis">
            <component :is="IconMap.RefreshLeft" />重新上传
          </button>
        </div>
      </div>

      <div class="sync-strip" :class="syncStatus">
        <template v-if="fileType">
          <label><span>位置描述（可选）</span><input v-model.trim="inspectionLocation" maxlength="128" placeholder="例如：巡检点B-桥面中央" :disabled="isBusy || syncStatus === 'synced'" /></label>
          <label>
            <span>巡检位置（距起点米，可选）</span>
            <input v-model.trim="inspectionPosition" type="number" min="0" step="0.1" placeholder="未填写则距离未知" :disabled="isBusy || syncStatus === 'synced'" />
          </label>
          <div class="sync-copy">
            <component :is="syncStatusIcon" />
            <span>{{ syncStatusText }}</span>
          </div>
        </template>
      </div>

      <div v-if="isProcessingFile" class="processing-stage">
        <div class="processing-visual">
          <span class="scan-ring ring-one"></span>
          <span class="scan-ring ring-two"></span>
          <component :is="fileType === 'image' ? IconMap.Picture : IconMap.VideoPlay" />
        </div>
        <strong>{{ processingTitle }}</strong>
        <small>{{ fileType === 'video' ? '可切换其他界面，返回后继续查看进度或结果' : 'SegMAN-S 正在分析裂缝区域' }}</small>
        <div v-if="uploadStatus === 'uploading' || fileType === 'video'" class="analysis-progress">
          <div class="progress-labels">
            <span>{{ progressDetail }}</span>
            <strong>{{ progressPercent == null ? '—' : `${progressPercent.toFixed(1)}%` }}</strong>
          </div>
          <span class="progress-bar" role="progressbar" :aria-label="uploadStatus === 'uploading' ? '文件上传进度' : '视频分割进度'"
            :aria-valuenow="progressPercent ?? undefined" :aria-valuemin="0" :aria-valuemax="100" :aria-valuetext="progressDetail">
            <i :style="{ width: `${progressPercent ?? 0}%` }"></i>
          </span>
          <small v-if="progressUnavailable" class="progress-warning">进度暂时无法更新，正在重试；分析仍在进行。</small>
        </div>
      </div>

      <div v-else-if="uploadStatus === 'completed'" class="result-stage">
        <div class="result-grid" :class="fileType">
          <section class="result-card">
            <header><span>01</span>原始{{ fileType === 'image' ? '图片' : '视频' }}<small>ORIGINAL</small></header>
            <div class="media-frame">
              <img v-if="fileType === 'image'" :src="previewUrl" alt="原始图片" />
              <video v-else :src="previewUrl" controls preload="metadata"></video>
            </div>
          </section>
          <section class="result-card segmented">
            <header><span>02</span>分割结果<small>SEGMENTED</small></header>
            <div class="media-frame">
              <img v-if="fileType === 'image' && imageResult" :src="imageResult.segmented_image" alt="图片分割结果" />
              <div v-else-if="videoPlaybackError" class="missing-result playback-error" role="alert">
                <component :is="IconMap.Warning" />
                <span>{{ videoPlaybackError }}</span>
                <a :href="videoResultUrl" :download="videoResultFilename">下载结果视频</a>
              </div>
              <video v-else-if="fileType === 'video' && videoResultUrl" :src="videoResultUrl" controls preload="metadata" @error="handleResultVideoError"></video>
              <div v-else class="missing-result"><component :is="IconMap.Warning" />结果内容缺失</div>
            </div>
          </section>
        </div>
      </div>

      <div v-else-if="uploadStatus === 'error'" class="analysis-error">
        <component :is="IconMap.WarningFilled" />
        <strong>分析失败</strong>
        <p>{{ uploadError }}</p>
        <small>请确认算法服务已经启动，并检查文件是否可以正常读取。</small>
      </div>

      <div v-else class="ready-stage">
        <div class="ready-preview">
          <img v-if="fileType === 'image'" :src="previewUrl" alt="待分析图片" />
          <video v-else :src="previewUrl" controls preload="metadata"></video>
        </div>
        <div class="ready-copy">
          <component :is="IconMap.CircleCheck" />
          <strong>文件校验通过</strong>
          <span>点击“开始分析”提交至 SegMAN-S 算法服务</span>
        </div>
      </div>
    </div>

    <div v-if="uploadError && !selectedFile" class="selection-error">
      <component :is="IconMap.Warning" />{{ uploadError }}
    </div>

    <div class="analysis-metadata">
      <div><span>MODEL</span><strong>SegMAN-S</strong></div>
      <div><span>SOURCE</span><strong>{{ selectedFile ? '本地上传' : '—' }}</strong></div>
      <div><span>FILE TYPE</span><strong>{{ fileType ? fileType.toUpperCase() : '—' }}</strong></div>
      <div><span>STATUS</span><strong :class="[uploadStatus, { error: !!videoPlaybackError }]">{{ statusLabel }}</strong></div>
      <template v-if="uploadStatus === 'completed'">
        <div><span>ALERT SYNC</span><strong :class="`sync-${syncStatus}`">{{ syncStatus.toUpperCase() }}</strong></div>
      </template>
      <template v-if="uploadStatus === 'completed' && fileType === 'video' && videoResult">
        <div><span>CRACK TYPE</span><strong>{{ videoResult.type }}</strong></div>
        <div><span>AVERAGE WIDTH</span><strong>{{ metricWithUnit(videoResult.average_width, videoResult.width_unit) }}</strong></div>
      </template>
      <template v-if="uploadStatus === 'completed' && fileType === 'image'">
        <div><span>INFERENCE TIME</span><strong>--</strong></div>
        <div><span>CRACK TYPE</span><strong>{{ imageResult?.type || '--' }}</strong></div>
        <div><span>MAX WIDTH</span><strong>{{ metricWithUnit(imageResult?.max_width, imageResult?.width_unit) }}</strong></div>
        <div><span>MIN WIDTH</span><strong>{{ metricWithUnit(imageResult?.min_width, imageResult?.width_unit) }}</strong></div>
        <div><span>MASK AREA</span><strong>{{ imageResult?.crack_pixels ?? '--' }}</strong></div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import * as Icons from '@element-plus/icons-vue'
import { useRobotUploadAnalysisStore } from '../../store/robotUploadAnalysis'

const emit = defineEmits<{
  (event: 'alarm-synced'): void
}>()

const analysis = useRobotUploadAnalysisStore()
const {
  selectedFile, fileType, previewUrl, videoResultUrl, videoResultFilename, videoPlaybackError,
  imageResult, videoResult, uploadStatus, uploadError, uploadPercent, videoProgress,
  progressUnavailable, inspectionPosition, inspectionLocation, syncStatus, syncError, alarmRevision,
  isProcessingFile, isBusy,
} = storeToRefs(analysis)
const { selectFile, startAnalysis, syncResultToAlarm, resetAnalysis } = analysis
const IconMap = Icons as any
const fileInputRef = ref<HTMLInputElement | null>(null)
const isDragging = ref(false)

// Only the mounted view emits UI refresh events. The store synchronizes alarms
// even when this component is absent; returning to the page reloads the list.
watch(alarmRevision, () => emit('alarm-synced'))

const progressPercent = computed(() => uploadStatus.value === 'uploading' ? uploadPercent.value : videoProgress.value?.percent ?? null)
const processingTitle = computed(() => {
  if (uploadStatus.value === 'uploading') return '正在上传文件...'
  if (fileType.value === 'image') return '正在进行裂缝分割...'
  switch (videoProgress.value?.stage) {
    case 'processing': return '正在逐帧进行视频分割...'
    case 'encoding': return '视频分割完成，正在完成视频编码...'
    case 'completed': return '视频处理完成，正在接收结果...'
    case 'error': return '视频处理失败，正在获取错误信息...'
    default: return '正在读取视频信息...'
  }
})
const progressDetail = computed(() => {
  if (uploadStatus.value === 'uploading') return '文件上传'
  const progress = videoProgress.value
  if (!progress || progress.stage === 'preparing') return '等待视频帧信息'
  return progress.total_frames
    ? `${progress.processed_frames} / ${progress.total_frames} 帧`
    : `已处理 ${progress.processed_frames} 帧（总帧数未知）`
})
const statusLabel = computed(() => videoPlaybackError.value ? 'PLAYBACK ERROR' : ({
  idle: 'IDLE', ready: 'READY', uploading: 'UPLOADING', processing: 'PROCESSING', completed: 'COMPLETED', error: 'ERROR',
}[uploadStatus.value]))
const syncStatusText = computed(() => ({
  idle: '分析完成后自动同步到近期裂缝概览',
  syncing: '正在同步到近期裂缝概览...',
  synced: '已同步到近期裂缝概览',
  error: syncError.value || '同步失败，可点击重新同步',
  'no-crack': '未检测到裂缝，不生成告警',
}[syncStatus.value]))
const syncStatusIcon = computed(() => ({
  idle: IconMap.Connection,
  syncing: IconMap.Loading,
  synced: IconMap.CircleCheck,
  error: IconMap.Warning,
  'no-crack': IconMap.CircleCheck,
}[syncStatus.value]))

const openFilePicker = () => fileInputRef.value?.click()

const handleFileInput = (event: Event) => {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) selectFile(file)
  input.value = ''
}

const handleDrop = (event: DragEvent) => {
  isDragging.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) selectFile(file)
}

const handleDragLeave = (event: DragEvent) => {
  const current = event.currentTarget as HTMLElement
  if (!current.contains(event.relatedTarget as Node | null)) isDragging.value = false
}

const handleResultVideoError = () => {
  videoPlaybackError.value = '结果视频无法播放，请下载后查看，或点击“重新分析”重试。'
}

const formatFileSize = (bytes: number) => {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

const metricWithUnit = (value?: number, unit?: string) => value == null ? '--' : `${value} ${unit || ''}`.trim()

</script>

<style scoped>
.upload-analysis { container-type: inline-size; position: relative; width: 100%; height: 100%; min-height: 0; display: flex; flex-direction: column; color: #dceefa; }
.hidden-input { display: none; }
.drop-zone {
  flex: 1; min-height: 0; margin: 8px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px;
  cursor: pointer; border: 1px dashed rgba(0,234,255,.38); border-radius: 7px;
  background: radial-gradient(circle at center,rgba(0,128,255,.09),rgba(1,14,32,.52)); transition: .2s ease;
}
.drop-zone:hover,.drop-zone.dragging { border-color: #00eaff; background: radial-gradient(circle at center,rgba(0,200,255,.16),rgba(1,14,32,.55)); box-shadow: inset 0 0 36px rgba(0,180,255,.08),0 0 16px rgba(0,234,255,.08); }
.upload-target { position: relative; width: 78px; height: 64px; display: grid; place-items: center; color: #00eaff; }
.upload-target > svg { width: 31px; height: 31px; filter: drop-shadow(0 0 9px rgba(0,234,255,.5)); }
.target-corner { position: absolute; width: 15px; height: 15px; border: 1px solid rgba(0,234,255,.5); }.target-corner.tl { top: 0; left: 0; border-right: 0; border-bottom: 0; }.target-corner.tr { top: 0; right: 0; border-left: 0; border-bottom: 0; }.target-corner.bl { bottom: 0; left: 0; border-top: 0; border-right: 0; }.target-corner.br { right: 0; bottom: 0; border-top: 0; border-left: 0; }
.drop-zone strong { color: #a7e9f8; font-size: 14px; letter-spacing: 1px; }.drop-zone > span { color: #365f78; font-size: 10px; }
.drop-zone button { padding: 7px 20px; color: #001629; cursor: pointer; border: 1px solid #00eaff; border-radius: 4px; background: linear-gradient(90deg,#00eaff,#50b8ff); font-size: 11px; font-weight: 700; }
.drop-zone small { margin-top: 3px; color: #3f718d; font: 9px Consolas,monospace; }
.selection-error { position: absolute; bottom: 62px; left: 50%; z-index: 3; padding: 7px 12px; display: flex; align-items: center; gap: 6px; color: #ff9b9b; border: 1px solid rgba(255,77,79,.25); border-radius: 5px; background: rgba(55,7,16,.84); font-size: 10px; transform: translateX(-50%); }.selection-error svg { width: 12px; }
.analysis-workspace { flex: 1; min-height: 0; padding: 7px; display: flex; flex-direction: column; }
.file-toolbar { height: 46px; flex-shrink: 0; padding: 0 8px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid rgba(0,234,255,.11); }
.file-identity { min-width: 0; display: flex; align-items: center; gap: 9px; }.file-icon { width: 28px; height: 28px; flex-shrink: 0; display: grid; place-items: center; color: #00eaff; border: 1px solid rgba(0,234,255,.25); border-radius: 5px; background: rgba(0,234,255,.07); }.file-icon svg { width: 15px; }
.file-identity div { min-width: 0; }.file-identity strong,.file-identity small { display: block; max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.file-identity strong { color: #cceefa; font-size: 11px; }.file-identity small { margin-top: 3px; color: #456f88; font: 9px Consolas,monospace; }
.toolbar-actions { display: flex; gap: 6px; }.toolbar-actions button { height: 27px; padding: 0 9px; display: flex; align-items: center; gap: 4px; cursor: pointer; border-radius: 4px; font-size: 9px; font-weight: 600; }.toolbar-actions svg { width: 11px; }.primary-action { color: #00182a; border: 1px solid #00eaff; background: linear-gradient(90deg,#00eaff,#4aaeff); }.sync-action { color: #faad14; border: 1px solid rgba(250,173,20,.35); background: rgba(250,173,20,.08); }.ghost-action { color: #79abc1; border: 1px solid rgba(0,180,255,.2); background: rgba(0,80,140,.12); }.toolbar-actions button:disabled { opacity: .35; cursor: not-allowed; }
.sync-strip { flex-wrap: wrap; min-height: 37px; flex-shrink: 0; padding: 4px 8px; display: flex; align-items: center; justify-content: space-between; gap: 12px; border-bottom: 1px solid rgba(0,180,255,.1); background: rgba(0,20,46,.38); }
.sync-strip label { min-width: 0; display: flex; align-items: center; gap: 7px; }.sync-strip label > span { color: #50788f; font-size: 8px; white-space: nowrap; }.sync-strip input { width: 135px; height: 24px; padding: 0 7px; color: #cceefa; outline: 0; border: 1px solid rgba(0,180,255,.2); border-radius: 3px; background: rgba(0,30,65,.65); font-size: 9px; }.sync-strip input:focus { border-color: rgba(0,234,255,.55); }.sync-strip input:disabled { opacity: .45; }
.sync-copy { min-width: 0; display: flex; align-items: center; gap: 5px; color: #5d879d; font-size: 8px; }.sync-copy svg { width: 11px; flex-shrink: 0; }.sync-copy span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.sync-strip.syncing .sync-copy { color: #faad14; }.sync-strip.syncing .sync-copy svg { animation: spin .9s linear infinite; }.sync-strip.synced .sync-copy { color: #22c55e; }.sync-strip.error .sync-copy { color: #ff7a7c; }.sync-copy.unsupported { width: 100%; justify-content: center; color: #55798d; }
.ready-stage,.processing-stage,.analysis-error { flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; }
.ready-stage { gap: 22px; padding: 15px; }.ready-preview { width: 52%; height: 100%; min-height: 150px; display: flex; align-items: center; justify-content: center; overflow: hidden; border: 1px solid rgba(0,180,255,.18); border-radius: 5px; background: #020b16; }.ready-preview img,.ready-preview video { width: 100%; height: 100%; object-fit: contain; }.ready-copy { display: flex; flex-direction: column; align-items: flex-start; gap: 7px; color: #50778e; }.ready-copy > svg { width: 25px; color: #22c55e; }.ready-copy strong { color: #bfeaff; font-size: 13px; }.ready-copy span { max-width: 220px; font-size: 10px; line-height: 1.6; }
.processing-stage { flex-direction: column; gap: 11px; background: radial-gradient(circle,rgba(0,140,255,.09),transparent 56%); }.processing-visual { position: relative; width: 84px; height: 84px; display: grid; place-items: center; color: #00eaff; }.processing-visual > svg { width: 26px; z-index: 2; }.scan-ring { position: absolute; inset: 8px; border: 1px solid rgba(0,234,255,.45); border-radius: 50%; border-top-color: transparent; animation: spin 1.2s linear infinite; }.scan-ring.ring-two { inset: 0; border-color: rgba(0,128,255,.25); border-bottom-color: transparent; animation-direction: reverse; animation-duration: 2s; }.processing-stage strong { color: #bcefff; font-size: 13px; }.processing-stage small { color: #49718a; font-size: 9px; }.analysis-progress { width: 280px; max-width: 80%; margin-top: 5px; }.progress-labels { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 8px; color: #79abc1; font-size: 10px; }.progress-labels strong { color: #00eaff; font: 11px Consolas,monospace; }.progress-bar { display: block; height: 4px; overflow: hidden; background: rgba(0,234,255,.1); border-radius: 2px; }.progress-bar i { display: block; height: 100%; background: #00eaff; box-shadow: 0 0 7px #00eaff; transition: width .2s ease; }.processing-stage .progress-warning { display: block; margin-top: 9px; color: #faad14; line-height: 1.6; }
.analysis-error { flex-direction: column; gap: 8px; padding: 20px; text-align: center; }.analysis-error > svg { width: 34px; color: #ff4d4f; }.analysis-error strong { color: #ff9c9c; font-size: 14px; }.analysis-error p { max-width: 520px; margin: 0; color: #e17e7e; font-size: 10px; line-height: 1.6; }.analysis-error small { color: #624c5a; font-size: 9px; }
.result-stage { flex: 1; min-height: 0; padding: 7px 0; }.result-grid { width: 100%; height: 100%; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 7px; }.result-card { min-width: 0; min-height: 0; overflow: hidden; display: flex; flex-direction: column; border: 1px solid rgba(0,150,255,.18); border-radius: 5px; background: rgba(1,13,29,.58); }.result-card.segmented { border-color: rgba(0,234,255,.28); }.result-card header { height: 28px; flex-shrink: 0; padding: 0 8px; display: flex; align-items: center; gap: 6px; color: #8fcadd; border-bottom: 1px solid rgba(0,180,255,.12); font-size: 10px; }.result-card header > span { color: #00eaff; font: 700 8px Consolas,monospace; }.result-card header small { margin-left: auto; color: #345b73; font: 8px Consolas,monospace; }.media-frame { flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; overflow: hidden; background: #020914; }.media-frame img,.media-frame video { width: 100%; height: 100%; object-fit: contain; }.missing-result { display: flex; flex-direction: column; align-items: center; gap: 6px; color: #a5696e; font-size: 10px; }.missing-result svg { width: 22px; }
.analysis-metadata { min-height: 48px; flex-shrink: 0; padding: 5px 11px; display: flex; align-items: center; gap: 18px; overflow-x: auto; border-top: 1px solid rgba(0,234,255,.14); background: linear-gradient(90deg,rgba(0,8,20,.92),rgba(0,20,44,.66)); }.analysis-metadata div { min-width: 68px; display: flex; flex-direction: column; gap: 2px; }.analysis-metadata span { color: #42677c; font-size: 7px; letter-spacing: .8px; }.analysis-metadata strong { color: #d1edf7; font: 10px Consolas,monospace; white-space: nowrap; }.analysis-metadata strong.ready { color: #00eaff; }.analysis-metadata strong.uploading,.analysis-metadata strong.processing { color: #faad14; }.analysis-metadata strong.completed { color: #22c55e; }.analysis-metadata strong.error,.analysis-metadata strong.sync-error { color: #ff4d4f; }.analysis-metadata strong.sync-synced { color: #22c55e; }.analysis-metadata strong.sync-syncing { color: #faad14; }
.playback-error { padding: 16px; text-align: center; line-height: 1.6; }.playback-error a { color: #00eaff; }
::-webkit-scrollbar { height: 3px; width: 3px; } ::-webkit-scrollbar-thumb { border-radius: 2px; background: rgba(0,234,255,.2); } ::-webkit-scrollbar-track { background: transparent; }
@keyframes spin { to { transform: rotate(360deg); } }
@container (max-width: 650px) { .result-grid { grid-template-columns: 1fr; grid-template-rows: 1fr 1fr; }.ready-stage { flex-direction: column; }.ready-preview { width: 100%; }.analysis-metadata { gap: 12px; } }
@media (max-width: 820px) { .result-grid { grid-template-columns: 1fr; grid-template-rows: 1fr 1fr; }.ready-stage { flex-direction: column; }.ready-preview { width: 100%; }.analysis-metadata { gap: 12px; } }
</style>
