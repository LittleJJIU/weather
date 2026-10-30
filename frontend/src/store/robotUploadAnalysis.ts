import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { defineStore } from 'pinia'
import {
  saveRobotSegmentedImage, saveRobotSegmentedVideo, segmentRobotImage, segmentRobotVideo,
  type ImageSegmentationResult, type VideoSegmentationResult, type VideoProcessingProgress,
} from '../api/robotPatrol'

type UploadStatus = 'idle' | 'ready' | 'uploading' | 'processing' | 'completed' | 'error'
type FileType = 'image' | 'video'
type SyncStatus = 'idle' | 'syncing' | 'synced' | 'error' | 'no-crack'

// The application owns the request, progress polling and result URLs. Route
// components can mount/unmount without cancelling work or losing its result.
export const useRobotUploadAnalysisStore = defineStore('robot-upload-analysis', () => {
  const analysisMode = ref<'realtime' | 'upload'>('realtime')
  const selectedFile = shallowRef<File | null>(null)
  const fileType = ref<FileType | null>(null)
  const previewUrl = ref('')
  const videoResultUrl = ref('')
  const videoResultFilename = ref('segmented_video.mp4')
  const videoPlaybackError = ref('')
  const imageResult = shallowRef<ImageSegmentationResult | null>(null)
  const videoResult = shallowRef<VideoSegmentationResult | null>(null)
  const uploadStatus = ref<UploadStatus>('idle')
  const uploadError = ref('')
  const uploadPercent = ref<number | null>(0)
  const videoProgress = shallowRef<VideoProcessingProgress | null>(null)
  const progressUnavailable = ref(false)
  const inspectionPosition = ref('')
  const inspectionLocation = ref('')
  const syncStatus = ref<SyncStatus>('idle')
  const syncError = ref('')
  const alarmRevision = ref(0)
  let analysisController: AbortController | null = null

  const isProcessingFile = computed(() => uploadStatus.value === 'uploading' || uploadStatus.value === 'processing')
  const isBusy = computed(() => isProcessingFile.value || syncStatus.value === 'syncing')

  const revokeUrl = (url: string) => {
    if (url.startsWith('blob:')) URL.revokeObjectURL(url)
  }
  const clearObjectUrls = () => {
    revokeUrl(previewUrl.value)
    revokeUrl(videoResultUrl.value)
    previewUrl.value = ''
    videoResultUrl.value = ''
    videoResultFilename.value = 'segmented_video.mp4'
    videoPlaybackError.value = ''
  }
  const clearProgress = () => {
    uploadPercent.value = 0
    videoProgress.value = null
    progressUnavailable.value = false
  }

  const selectFile = (file: File) => {
    if (isBusy.value) return
    const extension = file.name.split('.').pop()?.toLowerCase() || ''
    const type: FileType | null = ['jpg', 'jpeg', 'png'].includes(extension) && ['image/jpeg', 'image/png', ''].includes(file.type)
      ? 'image' : extension === 'mp4' && ['video/mp4', ''].includes(file.type) ? 'video' : null
    const limit = type === 'image' ? 20 * 1024 * 1024 : 200 * 1024 * 1024
    const error = !type ? '仅支持 JPG、JPEG、PNG 或 MP4 文件'
      : !file.size ? '不能上传空文件'
        : file.size > limit ? (type === 'image' ? '图片大小不能超过 20MB' : '视频大小不能超过 200MB') : ''
    if (error || !type) {
      uploadError.value = error
      uploadStatus.value = 'error'
      return
    }
    clearObjectUrls()
    clearProgress()
    selectedFile.value = file
    fileType.value = type
    previewUrl.value = URL.createObjectURL(file)
    imageResult.value = null
    videoResult.value = null
    inspectionPosition.value = ''
    inspectionLocation.value = ''
    syncStatus.value = 'idle'
    syncError.value = ''
    uploadError.value = ''
    uploadStatus.value = 'ready'
    analysisMode.value = 'upload'
  }

  const syncResultToAlarm = async () => {
    const result = fileType.value === 'video' ? videoResult.value : imageResult.value
    if (!result || syncStatus.value === 'syncing' || syncStatus.value === 'synced') return
    if (result.crack_pixels === 0 || result.type === '无裂缝') {
      syncStatus.value = 'no-crack'
      return
    }
    syncStatus.value = 'syncing'
    syncError.value = ''
    try {
      const location = { locationDesc: inspectionLocation.value || undefined,
        distanceM: inspectionPosition.value === '' ? undefined : Number(inspectionPosition.value) }
      if (fileType.value === 'video' && videoResult.value) {
        await saveRobotSegmentedVideo(videoResult.value, location)
      } else if (imageResult.value) {
        await saveRobotSegmentedImage(imageResult.value, location)
      }
      syncStatus.value = 'synced'
      alarmRevision.value += 1
    } catch (error) {
      console.error('[UploadAnalysis] Failed to sync alarm:', error)
      syncError.value = error instanceof Error ? error.message : '分割结果同步失败'
      syncStatus.value = 'error'
    }
  }

  const startAnalysis = async () => {
    if (!selectedFile.value || !fileType.value || isBusy.value) return
    const file = selectedFile.value
    const type = fileType.value
    uploadError.value = ''
    videoPlaybackError.value = ''
    syncStatus.value = 'idle'
    syncError.value = ''
    uploadStatus.value = 'uploading'
    clearProgress()
    analysisController = new AbortController()
    const markProcessing = () => {
      if (uploadStatus.value === 'uploading') uploadStatus.value = 'processing'
    }
    const progressOptions = {
      signal: analysisController.signal,
      onUploadProgress: (percent: number | null) => { uploadPercent.value = percent },
      onVideoProgress: (progress: VideoProcessingProgress) => {
        videoProgress.value = progress
        if (progress.stage !== 'preparing') markProcessing()
      },
      onProgressUnavailable: (unavailable: boolean) => { progressUnavailable.value = unavailable },
    }
    try {
      if (type === 'image') {
        imageResult.value = await segmentRobotImage(file, markProcessing, progressOptions)
      } else {
        const result = await segmentRobotVideo(file, markProcessing, progressOptions)
        videoResult.value = result
        revokeUrl(videoResultUrl.value)
        videoResultUrl.value = URL.createObjectURL(result.blob)
        videoResultFilename.value = result.filename
      }
      uploadStatus.value = 'completed'
      await syncResultToAlarm()
    } catch (error) {
      console.error('[UploadAnalysis] Segmentation failed:', error)
      uploadError.value = error instanceof Error ? error.message : '分析失败，请检查算法服务'
      uploadStatus.value = 'error'
    } finally {
      analysisController = null
    }
  }

  const resetAnalysis = () => {
    if (isBusy.value) return
    clearObjectUrls()
    clearProgress()
    selectedFile.value = null
    fileType.value = null
    imageResult.value = null
    videoResult.value = null
    inspectionPosition.value = ''
    inspectionLocation.value = ''
    syncStatus.value = 'idle'
    syncError.value = ''
    uploadError.value = ''
    uploadStatus.value = 'idle'
  }

  // Only disposing the application store cancels work, never leaving a route.
  onScopeDispose(() => {
    analysisController?.abort()
    clearObjectUrls()
  })

  return {
    analysisMode, selectedFile, fileType, previewUrl, videoResultUrl, videoResultFilename,
    videoPlaybackError, imageResult, videoResult, uploadStatus, uploadError, uploadPercent,
    videoProgress, progressUnavailable, inspectionPosition, inspectionLocation, syncStatus, syncError,
    alarmRevision, isProcessingFile, isBusy, selectFile, startAnalysis, syncResultToAlarm, resetAnalysis,
  }
})
