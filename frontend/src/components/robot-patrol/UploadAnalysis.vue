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
          <button v-if="syncStatus === 'error' && imageResult" class="sync-action" type="button" @click="syncImageToAlarm">
            <component :is="IconMap.Upload" />重新同步
          </button>
          <button v-if="uploadStatus === 'ready' || uploadStatus === 'error'" class="primary-action" type="button" @click="startAnalysis">
            <component :is="IconMap.Aim" />{{ uploadStatus === 'error' ? '重新分析' : '开始分析' }}
          </button>
          <button class="ghost-action" type="button" :disabled="isBusy" @click="resetAnalysis">
            <component :is="IconMap.RefreshLeft" />重新上传
          </button>
        </div>
      </div>

      <div class="sync-strip" :class="syncStatus">
        <template v-if="fileType === 'image'">
          <label>
            <span>巡检位置（距起点米，可选）</span>
            <input v-model.trim="inspectionPosition" type="number" min="0" step="0.1" placeholder="未填写时显示未添加" :disabled="isBusy || syncStatus === 'synced'" />
          </label>
          <div class="sync-copy">
            <component :is="syncStatusIcon" />
            <span>{{ syncStatusText }}</span>
          </div>
        </template>
        <div v-else class="sync-copy unsupported">
          <component :is="IconMap.InfoFilled" />
          <span>当前视频接口仅返回 MP4，暂无告警元数据同步接口</span>
        </div>
      </div>

      <div v-if="isProcessingFile" class="processing-stage">
        <div class="processing-visual">
          <span class="scan-ring ring-one"></span>
          <span class="scan-ring ring-two"></span>
          <component :is="fileType === 'image' ? IconMap.Picture : IconMap.VideoPlay" />
        </div>
        <strong>{{ uploadStatus === 'uploading' ? '正在上传文件...' : fileType === 'video' ? '正在逐帧进行视频分割...' : '正在进行裂缝分割...' }}</strong>
        <small>{{ fileType === 'video' ? '视频处理时间取决于帧数和 GPU 性能，请保持页面开启' : 'SegMAN-S 正在分析裂缝区域' }}</small>
        <span class="indeterminate-bar"><i></i></span>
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
              <video v-else-if="fileType === 'video' && videoResultUrl" :src="videoResultUrl" controls preload="metadata"></video>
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
      <div><span>STATUS</span><strong :class="uploadStatus">{{ statusLabel }}</strong></div>
      <template v-if="uploadStatus === 'completed' && fileType === 'image'">
        <div><span>ALERT SYNC</span><strong :class="`sync-${syncStatus}`">{{ syncStatus.toUpperCase() }}</strong></div>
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
import { computed, onBeforeUnmount, ref } from 'vue'
import * as Icons from '@element-plus/icons-vue'
import {
  saveRobotSegmentedImage,
  segmentRobotImage,
  segmentRobotVideo,
  type ImageSegmentationResult,
} from '../../api/robotPatrol'

type UploadStatus = 'idle' | 'ready' | 'uploading' | 'processing' | 'completed' | 'error'
type FileType = 'image' | 'video'
type SyncStatus = 'idle' | 'syncing' | 'synced' | 'error' | 'unsupported' | 'no-crack'

const emit = defineEmits<{
  (event: 'alarm-synced'): void
}>()

const IMAGE_LIMIT = 20 * 1024 * 1024
const VIDEO_LIMIT = 200 * 1024 * 1024
const IMAGE_EXTENSIONS = ['jpg', 'jpeg', 'png']

const IconMap = Icons as any
const fileInputRef = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const fileType = ref<FileType | null>(null)
const previewUrl = ref('')
const videoResultUrl = ref('')
const imageResult = ref<ImageSegmentationResult | null>(null)
const uploadStatus = ref<UploadStatus>('idle')
const uploadError = ref('')
const isDragging = ref(false)
const inspectionPosition = ref('')
const syncStatus = ref<SyncStatus>('idle')
const syncError = ref('')

const isProcessingFile = computed(() => uploadStatus.value === 'uploading' || uploadStatus.value === 'processing')
const isBusy = computed(() => isProcessingFile.value || syncStatus.value === 'syncing')
const statusLabel = computed(() => ({
  idle: 'IDLE', ready: 'READY', uploading: 'UPLOADING', processing: 'PROCESSING', completed: 'COMPLETED', error: 'ERROR',
}[uploadStatus.value]))
const syncStatusText = computed(() => ({
  idle: '分析完成后自动同步到近期裂缝概览',
  syncing: '正在同步到近期裂缝概览...',
  synced: '已同步到近期裂缝概览',
  error: syncError.value || '同步失败，可点击重新同步',
  unsupported: '当前结果暂不支持同步',
  'no-crack': '未检测到裂缝，不生成告警',
}[syncStatus.value]))
const syncStatusIcon = computed(() => ({
  idle: IconMap.Connection,
  syncing: IconMap.Loading,
  synced: IconMap.CircleCheck,
  error: IconMap.Warning,
  unsupported: IconMap.InfoFilled,
  'no-crack': IconMap.CircleCheck,
}[syncStatus.value]))

const revokeUrl = (url: string) => {
  if (url.startsWith('blob:')) URL.revokeObjectURL(url)
}

const clearObjectUrls = () => {
  revokeUrl(previewUrl.value)
  revokeUrl(videoResultUrl.value)
  previewUrl.value = ''
  videoResultUrl.value = ''
}

const detectFileType = (file: File): FileType | null => {
  const extension = file.name.split('.').pop()?.toLowerCase() || ''
  if (IMAGE_EXTENSIONS.includes(extension) && ['image/jpeg', 'image/png', ''].includes(file.type)) return 'image'
  if (extension === 'mp4' && ['video/mp4', ''].includes(file.type)) return 'video'
  return null
}

const validateFile = (file: File) => {
  const detectedType = detectFileType(file)
  if (!detectedType) return { error: '仅支持 JPG、JPEG、PNG 或 MP4 文件' }
  const limit = detectedType === 'image' ? IMAGE_LIMIT : VIDEO_LIMIT
  if (file.size > limit) {
    return { error: detectedType === 'image' ? '图片大小不能超过 20MB' : '视频大小不能超过 200MB' }
  }
  if (file.size === 0) return { error: '不能上传空文件' }
  return { type: detectedType }
}

const selectFile = (file: File) => {
  const validation = validateFile(file)
  if (!validation.type) {
    uploadError.value = validation.error || '文件校验失败'
    uploadStatus.value = 'error'
    return
  }

  clearObjectUrls()
  selectedFile.value = file
  fileType.value = validation.type
  previewUrl.value = URL.createObjectURL(file)
  imageResult.value = null
  syncStatus.value = validation.type === 'video' ? 'unsupported' : 'idle'
  syncError.value = ''
  uploadError.value = ''
  uploadStatus.value = 'ready'
}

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

const markProcessing = () => {
  if (uploadStatus.value === 'uploading') uploadStatus.value = 'processing'
}

const startAnalysis = async () => {
  if (!selectedFile.value || !fileType.value || isBusy.value) return
  uploadError.value = ''
  uploadStatus.value = 'uploading'

  try {
    if (fileType.value === 'image') {
      imageResult.value = await segmentRobotImage(selectedFile.value, markProcessing)
      uploadStatus.value = 'completed'
      await syncImageToAlarm()
    } else {
      const result = await segmentRobotVideo(selectedFile.value, markProcessing)
      revokeUrl(videoResultUrl.value)
      videoResultUrl.value = URL.createObjectURL(result.blob)
      syncStatus.value = 'unsupported'
      uploadStatus.value = 'completed'
    }
  } catch (error) {
    console.error('[UploadAnalysis] Segmentation failed:', error)
    uploadError.value = error instanceof Error ? error.message : '分析失败，请检查算法服务'
    uploadStatus.value = 'error'
  }
}

const syncImageToAlarm = async () => {
  if (!imageResult.value || syncStatus.value === 'syncing') return
  if (imageResult.value.crack_pixels === 0 || imageResult.value.type === '无裂缝') {
    syncStatus.value = 'no-crack'
    return
  }
  syncStatus.value = 'syncing'
  syncError.value = ''
  try {
    await saveRobotSegmentedImage(imageResult.value, inspectionPosition.value)
    syncStatus.value = 'synced'
    emit('alarm-synced')
  } catch (error) {
    console.error('[UploadAnalysis] Failed to sync alarm:', error)
    syncError.value = error instanceof Error ? error.message : '分割结果同步失败'
    syncStatus.value = 'error'
  }
}

const resetAnalysis = () => {
  clearObjectUrls()
  selectedFile.value = null
  fileType.value = null
  imageResult.value = null
  inspectionPosition.value = ''
  syncStatus.value = 'idle'
  syncError.value = ''
  uploadError.value = ''
  uploadStatus.value = 'idle'
}

const formatFileSize = (bytes: number) => {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

const metricWithUnit = (value?: number, unit?: string) => value == null ? '--' : `${value} ${unit || ''}`.trim()

onBeforeUnmount(clearObjectUrls)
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
.sync-strip { min-height: 37px; flex-shrink: 0; padding: 4px 8px; display: flex; align-items: center; justify-content: space-between; gap: 12px; border-bottom: 1px solid rgba(0,180,255,.1); background: rgba(0,20,46,.38); }
.sync-strip label { min-width: 0; display: flex; align-items: center; gap: 7px; }.sync-strip label > span { color: #50788f; font-size: 8px; white-space: nowrap; }.sync-strip input { width: 135px; height: 24px; padding: 0 7px; color: #cceefa; outline: 0; border: 1px solid rgba(0,180,255,.2); border-radius: 3px; background: rgba(0,30,65,.65); font-size: 9px; }.sync-strip input:focus { border-color: rgba(0,234,255,.55); }.sync-strip input:disabled { opacity: .45; }
.sync-copy { min-width: 0; display: flex; align-items: center; gap: 5px; color: #5d879d; font-size: 8px; }.sync-copy svg { width: 11px; flex-shrink: 0; }.sync-copy span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.sync-strip.syncing .sync-copy { color: #faad14; }.sync-strip.syncing .sync-copy svg { animation: spin .9s linear infinite; }.sync-strip.synced .sync-copy { color: #22c55e; }.sync-strip.error .sync-copy { color: #ff7a7c; }.sync-copy.unsupported { width: 100%; justify-content: center; color: #55798d; }
.ready-stage,.processing-stage,.analysis-error { flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; }
.ready-stage { gap: 22px; padding: 15px; }.ready-preview { width: 52%; height: 100%; min-height: 150px; display: flex; align-items: center; justify-content: center; overflow: hidden; border: 1px solid rgba(0,180,255,.18); border-radius: 5px; background: #020b16; }.ready-preview img,.ready-preview video { width: 100%; height: 100%; object-fit: contain; }.ready-copy { display: flex; flex-direction: column; align-items: flex-start; gap: 7px; color: #50778e; }.ready-copy > svg { width: 25px; color: #22c55e; }.ready-copy strong { color: #bfeaff; font-size: 13px; }.ready-copy span { max-width: 220px; font-size: 10px; line-height: 1.6; }
.processing-stage { flex-direction: column; gap: 11px; background: radial-gradient(circle,rgba(0,140,255,.09),transparent 56%); }.processing-visual { position: relative; width: 84px; height: 84px; display: grid; place-items: center; color: #00eaff; }.processing-visual > svg { width: 26px; z-index: 2; }.scan-ring { position: absolute; inset: 8px; border: 1px solid rgba(0,234,255,.45); border-radius: 50%; border-top-color: transparent; animation: spin 1.2s linear infinite; }.scan-ring.ring-two { inset: 0; border-color: rgba(0,128,255,.25); border-bottom-color: transparent; animation-direction: reverse; animation-duration: 2s; }.processing-stage strong { color: #bcefff; font-size: 13px; }.processing-stage small { color: #49718a; font-size: 9px; }.indeterminate-bar { width: 210px; height: 2px; margin-top: 5px; overflow: hidden; background: rgba(0,234,255,.08); }.indeterminate-bar i { display: block; width: 40%; height: 100%; background: #00eaff; box-shadow: 0 0 7px #00eaff; animation: indeterminate 1.5s ease-in-out infinite; }
.analysis-error { flex-direction: column; gap: 8px; padding: 20px; text-align: center; }.analysis-error > svg { width: 34px; color: #ff4d4f; }.analysis-error strong { color: #ff9c9c; font-size: 14px; }.analysis-error p { max-width: 520px; margin: 0; color: #e17e7e; font-size: 10px; line-height: 1.6; }.analysis-error small { color: #624c5a; font-size: 9px; }
.result-stage { flex: 1; min-height: 0; padding: 7px 0; }.result-grid { width: 100%; height: 100%; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 7px; }.result-card { min-width: 0; min-height: 0; overflow: hidden; display: flex; flex-direction: column; border: 1px solid rgba(0,150,255,.18); border-radius: 5px; background: rgba(1,13,29,.58); }.result-card.segmented { border-color: rgba(0,234,255,.28); }.result-card header { height: 28px; flex-shrink: 0; padding: 0 8px; display: flex; align-items: center; gap: 6px; color: #8fcadd; border-bottom: 1px solid rgba(0,180,255,.12); font-size: 10px; }.result-card header > span { color: #00eaff; font: 700 8px Consolas,monospace; }.result-card header small { margin-left: auto; color: #345b73; font: 8px Consolas,monospace; }.media-frame { flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; overflow: hidden; background: #020914; }.media-frame img,.media-frame video { width: 100%; height: 100%; object-fit: contain; }.missing-result { display: flex; flex-direction: column; align-items: center; gap: 6px; color: #a5696e; font-size: 10px; }.missing-result svg { width: 22px; }
.analysis-metadata { min-height: 48px; flex-shrink: 0; padding: 5px 11px; display: flex; align-items: center; gap: 18px; overflow-x: auto; border-top: 1px solid rgba(0,234,255,.14); background: linear-gradient(90deg,rgba(0,8,20,.92),rgba(0,20,44,.66)); }.analysis-metadata div { min-width: 68px; display: flex; flex-direction: column; gap: 2px; }.analysis-metadata span { color: #42677c; font-size: 7px; letter-spacing: .8px; }.analysis-metadata strong { color: #d1edf7; font: 10px Consolas,monospace; white-space: nowrap; }.analysis-metadata strong.ready { color: #00eaff; }.analysis-metadata strong.uploading,.analysis-metadata strong.processing { color: #faad14; }.analysis-metadata strong.completed { color: #22c55e; }.analysis-metadata strong.error,.analysis-metadata strong.sync-error { color: #ff4d4f; }.analysis-metadata strong.sync-synced { color: #22c55e; }.analysis-metadata strong.sync-syncing { color: #faad14; }
::-webkit-scrollbar { height: 3px; width: 3px; } ::-webkit-scrollbar-thumb { border-radius: 2px; background: rgba(0,234,255,.2); } ::-webkit-scrollbar-track { background: transparent; }
@keyframes spin { to { transform: rotate(360deg); } } @keyframes indeterminate { 0% { transform: translateX(-110%); } 100% { transform: translateX(360%); } }
@container (max-width: 650px) { .result-grid { grid-template-columns: 1fr; grid-template-rows: 1fr 1fr; }.ready-stage { flex-direction: column; }.ready-preview { width: 100%; }.analysis-metadata { gap: 12px; } }
@media (max-width: 820px) { .result-grid { grid-template-columns: 1fr; grid-template-rows: 1fr 1fr; }.ready-stage { flex-direction: column; }.ready-preview { width: 100%; }.analysis-metadata { gap: 12px; } }
</style>
