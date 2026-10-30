import axios from 'axios'
import { handleRequestError } from '../utils/request'

export interface RobotApiResponse<T> {
  code: number
  message: string
  data: T
}

export interface CrackCountDetail {
  eventName: string
  todayNum: string
  weekNum: string
  monthNum: string
}

export interface RobotAlarm {
  id: number
  picSrc?: string
  mediaType?: 'image' | 'video'
  type: string
  typeCode?: 'NONE' | 'NORMAL' | 'DANGER' | string
  avgWidthPx?: number | null
  widthUnit?: 'px' | null
  locationDesc?: string | null
  distanceM?: number | null
  minWidth?: number | null
  maxWidth?: number | null
  createTime: string
  handle: 0 | 1 | 2
  robotId?: string | number
  robotName?: string
}

export interface RobotAlarmPage {
  total: number
  size: number
  current: number
  pages: number
  records: RobotAlarm[]
}

export interface RobotAlarmQuery {
  startTime?: string
  endTime?: string
  handle?: number
  type?: string
  page?: number
  size?: number
}

export interface RobotDevice {
  id: string | number
  name: string
  ip?: string
  status: 'online' | 'offline'
  streamUrl?: string
  model?: string
  location?: string
  cameraOnlineCount?: number
  cameraCount?: number
}

export type PatrolMode = 'once' | 'loop'
export type PatrolSpeed = 'slow' | 'normal' | 'fast'
export type PatrolWaypointAction = 'inspect' | 'photo' | 'crack-detect' | 'wait'

export interface PatrolWaypoint {
  id: string
  name: string
  x?: number
  y?: number
  action: PatrolWaypointAction
  dwellSeconds: number
  note?: string
}

export interface RobotPatrolRoute {
  id?: string | number
  robotId: string | number
  name: string
  mode: PatrolMode
  speed: PatrolSpeed
  waypoints: PatrolWaypoint[]
  updatedAt?: string
}

export interface RobotPatrolDispatchResult {
  accepted: boolean
  taskId?: string | number
  message?: string
}

export interface ImageSegmentationResult {
  segmented_image: string
  max_width?: number
  min_width?: number
  width_unit?: string
  type?: string
  crack_pixels?: number
}

export interface VideoSegmentationMetadata {
  average_width: number
  min_width: number
  max_width: number
  width_unit: 'px'
  type: '无裂缝' | '普通裂缝' | '危险裂缝'
  crack_pixels: number
  frame_count: number
}

export interface VideoSegmentationResult extends VideoSegmentationMetadata {
  blob: Blob
  filename: string
}

export interface VideoProcessingProgress {
  stage: 'preparing' | 'processing' | 'encoding' | 'completed' | 'error'
  processed_frames: number
  total_frames: number | null
  percent: number | null
}

interface SegmentationProgressOptions {
  onUploadProgress?: (percent: number | null) => void
  onVideoProgress?: (progress: VideoProcessingProgress) => void
  onProgressUnavailable?: (unavailable: boolean) => void
  signal?: AbortSignal
}

const robotService = axios.create({
  baseURL: '/robot-api',
  timeout: 8000,
})

robotService.interceptors.request.use(config => {
  const token = localStorage.getItem('token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})
robotService.interceptors.response.use(response => response, handleRequestError)

const robotAlgorithmService = axios.create({
  baseURL: '/robot-algorithm',
  timeout: 0,
})

export const robotRouteApiEnabled = import.meta.env.VITE_ROBOT_ROUTE_API_ENABLED !== 'false'

async function unwrap<T>(request: Promise<{ data: RobotApiResponse<T> }>): Promise<T> {
  const response = await request
  const payload = response.data
  if (payload.code !== 200) {
    throw new Error(payload.message || '机器狗服务请求失败')
  }
  return payload.data
}

export function getCrackCountDetails(): Promise<CrackCountDetail[]> {
  return unwrap(robotService.get<RobotApiResponse<CrackCountDetail[]>>('/getCountDetails'))
}

export function getCrackTrend(): Promise<number[]> {
  return unwrap(robotService.get<RobotApiResponse<number[]>>('/getCrackTrend'))
}

export function getCenterCrackNum(): Promise<number[]> {
  return unwrap(robotService.get<RobotApiResponse<number[]>>('/getCenterCrackNum'))
}

export function getRobotAlarms(params: RobotAlarmQuery = {}): Promise<RobotAlarmPage> {
  return unwrap(robotService.get<RobotApiResponse<RobotAlarmPage>>('/getAlarms', { params }))
}

export function updateRobotAlarmHandle(id: number, handle: 0 | 2): Promise<boolean> {
  return unwrap(robotService.put<RobotApiResponse<boolean>>(`/alarms/${id}/handle`, undefined, { params: { handle } }))
}

/**
 * Spring Boot 路线接口；显式设置 VITE_ROBOT_ROUTE_API_ENABLED=false 可使用浏览器草稿。
 * dispatch 始终拒绝真实控制；模拟任务使用独立 simulate 接口。
 */
export function getRobotPatrolRoute(robotId: RobotDevice['id']): Promise<RobotPatrolRoute | null> {
  return unwrap(robotService.get<RobotApiResponse<RobotPatrolRoute | null>>(`/robots/${encodeURIComponent(String(robotId))}/patrol-route`))
}

export function saveRobotPatrolRoute(robotId: RobotDevice['id'], route: RobotPatrolRoute): Promise<RobotPatrolRoute> {
  return unwrap(robotService.put<RobotApiResponse<RobotPatrolRoute>>(
    `/robots/${encodeURIComponent(String(robotId))}/patrol-route`,
    route,
  ))
}

export function dispatchRobotPatrol(robotId: RobotDevice['id'], route: RobotPatrolRoute): Promise<RobotPatrolDispatchResult> {
  return unwrap(robotService.post<RobotApiResponse<RobotPatrolDispatchResult>>(
    `/robots/${encodeURIComponent(String(robotId))}/patrol/dispatch`,
    route,
  ))
}

async function throwAlgorithmError(error: unknown, fallback: string): Promise<never> {
  if (axios.isAxiosError(error)) {
    let payload = error.response?.data
    if (payload instanceof Blob) {
      try {
        payload = JSON.parse(await payload.text())
      } catch {
        payload = null
      }
    }
    const message = payload && typeof payload === 'object' && 'error' in payload
      ? String(payload.error)
      : error.message
    throw new Error(message || fallback)
  }
  throw error instanceof Error ? error : new Error(fallback)
}

export async function segmentRobotImage(file: File, onUploadComplete?: () => void, options: SegmentationProgressOptions = {}): Promise<ImageSegmentationResult> {
  const formData = new FormData()
  formData.append('file', file)
  try {
    const response = await robotAlgorithmService.post<ImageSegmentationResult>('/upload_image', formData, {
      signal: options.signal,
      onUploadProgress: event => {
        options.onUploadProgress?.(event.total ? Math.min(100, event.loaded / event.total * 100) : null)
        if (event.total && event.loaded >= event.total) onUploadComplete?.()
      },
    })
    if (!response.data?.segmented_image) throw new Error('算法服务未返回分割结果图片')
    return response.data
  } catch (error) {
    return throwAlgorithmError(error, '图片分割失败')
  }
}

export async function segmentRobotVideo(file: File, onUploadComplete?: () => void, options: SegmentationProgressOptions = {}): Promise<VideoSegmentationResult> {
  const formData = new FormData()
  formData.append('file', file)
  const progressId = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
  const pollController = new AbortController()
  let stopped = false
  let pollTimer: ReturnType<typeof setTimeout> | undefined
  let progressFailures = 0
  const poll = async () => {
    try {
      const response = await robotAlgorithmService.get<VideoProcessingProgress>(`/video_progress/${progressId}`, {
        signal: pollController.signal,
        timeout: 5000,
      })
      if (!stopped) {
        progressFailures = 0
        options.onProgressUnavailable?.(false)
        options.onVideoProgress?.(response.data)
      }
    } catch (error) {
      if (!stopped && !axios.isCancel(error)) {
        progressFailures += 1
        if (progressFailures >= 3) options.onProgressUnavailable?.(true)
      }
    } finally {
      if (!stopped) pollTimer = setTimeout(poll, 1000)
    }
  }
  if (options.onVideoProgress) void poll()
  try {
    const response = await robotAlgorithmService.post<Blob>('/upload_video', formData, {
      params: { progress_id: progressId },
      responseType: 'blob',
      signal: options.signal,
      onUploadProgress: event => {
        options.onUploadProgress?.(event.total ? Math.min(100, event.loaded / event.total * 100) : null)
        if (event.total && event.loaded >= event.total) onUploadComplete?.()
      },
    })
    if (!(response.data instanceof Blob) || response.data.size === 0) {
      throw new Error('算法服务未返回分割视频')
    }
    const disposition = String(response.headers['content-disposition'] || '')
    const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
    const plainName = disposition.match(/filename="?([^";]+)"?/i)?.[1]
    let metadata: VideoSegmentationMetadata
    try {
      metadata = JSON.parse(String(response.headers['x-segmentation-metadata'] || ''))
      if (!metadata || !Number.isFinite(metadata.average_width) || metadata.average_width < 0
        || !Number.isFinite(metadata.min_width) || !Number.isFinite(metadata.max_width)
        || metadata.min_width < 0 || metadata.min_width > metadata.average_width
        || metadata.average_width > metadata.max_width
        || !Number.isInteger(metadata.crack_pixels) || metadata.crack_pixels < 0
        || !Number.isInteger(metadata.frame_count) || metadata.frame_count <= 0
        || metadata.width_unit !== 'px'
        || !['无裂缝', '普通裂缝', '危险裂缝'].includes(metadata.type)
        || (metadata.crack_pixels === 0 ? metadata.type !== '无裂缝' || metadata.max_width !== 0
          : metadata.type === '无裂缝' || metadata.min_width <= 0)) {
        throw new Error('Invalid metadata')
      }
    } catch {
      throw new Error('视频结果缺少有效的裂缝宽度或告警类型，请检查算法服务版本')
    }
    return {
      ...metadata,
      blob: response.data,
      filename: encodedName ? decodeURIComponent(encodedName) : plainName || 'segmented_video.mp4',
    }
  } catch (error) {
    return throwAlgorithmError(error, '视频分割失败')
  } finally {
    stopped = true
    clearTimeout(pollTimer)
    pollController.abort()
  }
}

function appendWidthRange(formData: FormData, minWidth?: number, maxWidth?: number) {
  if (minWidth == null || maxWidth == null || !Number.isFinite(minWidth) || !Number.isFinite(maxWidth)
    || minWidth <= 0 || maxWidth < minWidth) {
    throw new Error('结果缺少有效的最小和最大裂缝宽度，请重新分析')
  }
  formData.append('min_width', String(minWidth))
  formData.append('max_width', String(maxWidth))
}

export interface AlarmLocation { locationDesc?: string; distanceM?: number }

function appendAlarmLocation(formData: FormData, location: AlarmLocation) {
  if (location.locationDesc) formData.append('location_desc', location.locationDesc)
  if (location.distanceM != null) {
    if (!Number.isFinite(location.distanceM) || location.distanceM < 0) throw new Error('距起点米数无效')
    formData.append('distance_m', String(location.distanceM))
  }
}

export function formatAlarmLocation(alarm: RobotAlarm): string {
  const parts: string[] = []
  if (alarm.locationDesc) parts.push(alarm.locationDesc)
  if (alarm.distanceM != null) parts.push(`距巡检起点 ${alarm.distanceM} 米`)
  return parts.join(' · ') || '未知位置'
}

export function formatAlarmWidth(value?: number | null, unit?: string | null): string {
  return value != null && Number.isFinite(value) && unit === 'px' ? `${value} px` : '未知'
}

export async function saveRobotSegmentedImage(
  result: ImageSegmentationResult,
  location: AlarmLocation = {},
): Promise<string> {
  if (result.crack_pixels === 0 || result.type === '无裂缝') throw new Error('未检测到裂缝，不生成告警')
  if (!result.segmented_image) throw new Error('缺少可同步的分割结果图片')
  if (!result.type || result.max_width == null) throw new Error('分割结果缺少裂缝类型或宽度，无法同步告警')

  const imageResponse = await fetch(result.segmented_image)
  if (!imageResponse.ok) throw new Error('无法读取分割结果图片')

  const formData = new FormData()
  formData.append('file', await imageResponse.blob(), 'segmented_image.png')
  appendWidthRange(formData, result.min_width, result.max_width)
  appendAlarmLocation(formData, location)
  formData.append('type', result.type)

  try {
    const response = await robotService.post<string>('/save_segmented_image', formData)
    if (typeof response.data === 'string' && response.data.includes('失败')) {
      throw new Error(response.data)
    }
    return response.data
  } catch (error) {
    if (axios.isAxiosError(error)) {
      const payload = error.response?.data
      const message = typeof payload === 'string'
        ? payload
        : payload && typeof payload === 'object' && 'message' in payload
          ? String(payload.message)
          : error.message
      throw new Error(message || '分割结果同步失败')
    }
    throw error instanceof Error ? error : new Error('分割结果同步失败')
  }
}

export function getRobotAlarmImageUrl(picSrc?: string): string {
  if (!picSrc) return ''
  if (/^(https?:|data:|blob:)/i.test(picSrc)) return picSrc

  const relativePath = picSrc
    .replace(/\\/g, '/')
    .replace(/^\/?uploads\//, '')
    .replace(/^\/+/, '')

  return `/robot-uploads/${relativePath.split('/').map(encodeURIComponent).join('/')}`
}

export function isRobotAlarmVideo(alarm: RobotAlarm): boolean {
  return alarm.mediaType === 'video'
    || (!alarm.mediaType && /\.mp4(?:[?#]|$)/i.test(alarm.picSrc || ''))
}

export function saveRobotSegmentedVideo(result: VideoSegmentationResult, location: AlarmLocation = {}): Promise<string> {
  if (!result.crack_pixels || result.type === '无裂缝') throw new Error('未检测到裂缝，不生成告警')
  if (!Number.isFinite(result.average_width) || result.average_width <= 0 || !result.blob.size) {
    throw new Error('视频结果缺少可同步的视频或平均裂缝宽度')
  }
  const formData = new FormData()
  formData.append('file', result.blob, result.filename)
  formData.append('average_width', String(result.average_width))
  appendWidthRange(formData, result.min_width, result.max_width)
  formData.append('type', result.type)
  appendAlarmLocation(formData, location)
  return unwrap(robotService.post<RobotApiResponse<string>>('/save_segmented_video', formData, { timeout: 0 }))
}


export interface CameraSource {
  id: string
  robotId: string
  name: string
  position: 'front' | 'chin' | 'left' | 'right' | 'bottom'
  sourceType: 'demo' | 'http-mjpeg' | 'rtsp' | 'udp-bridge' | 'tcp-jpeg'
  status: 'online' | 'offline' | 'connecting' | 'error'
  lastFrameAt: number | null
  enabled: boolean
  unavailableReason?: string
  displayUrl?: string
  inputFps?: number
  isDemo?: boolean
}
export interface PatrolTask {
  id: string
  robotId: string
  routeId: string
  executionMode: 'SIMULATION'
  status: 'RUNNING' | 'PAUSED' | 'CANCELLED' | 'INTERRUPTED' | 'SIMULATION_COMPLETED'
  route: RobotPatrolRoute
  currentWaypoint: number
  elapsedMs: number
  waypointElapsedMs: number
  completedLoops: number
  progress: number
  createdAt: string
  errorMessage?: string
}
export interface RealtimeFrame extends CameraSource {
  type: string
  cameraId: string
  frameId?: string
  timestamp?: number
  original?: string
  model: { status: string; message?: string }
  inference?: {
    cameraId: string
    frameId: string
    timestamp: number
    inferenceMs: number
    segmentationFps: number
    latencyMs: number
    mask: string
    overlay: string
    crack_pixels: number
  }
}
const robotVideo = axios.create({ baseURL: '/robot-video', timeout: 8000 })
robotVideo.interceptors.request.use(config => {
  const token = localStorage.getItem('token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})
robotVideo.interceptors.response.use(response => response, handleRequestError)
export function getRobots(): Promise<RobotDevice[]> {
  return unwrap(robotService.get('/robots'))
}
export async function getRobotCameras(robotId: RobotDevice['id'], signal?: AbortSignal): Promise<{ cameras: CameraSource[]; error?: string }> {
  return (await robotVideo.get(`/cameras/${encodeURIComponent(String(robotId))}`, { signal })).data
}
export async function getRobotVideoTicket(robotId: RobotDevice['id'], cameraId: string, ai: boolean, signal?: AbortSignal): Promise<string> {
  return (await robotVideo.post('/tickets', { robotId: String(robotId), cameraId, ai }, { signal })).data.ticket
}
const robotPath = (id: RobotDevice['id']) => `/robots/${encodeURIComponent(String(id))}`
export function getRobotPatrolRoutes(id: RobotDevice['id']): Promise<RobotPatrolRoute[]> {
  return unwrap(robotService.get(`${robotPath(id)}/patrol-routes`))
}
export function deleteRobotPatrolRoute(id: RobotDevice['id'], routeId: string | number): Promise<boolean> {
  return unwrap(robotService.delete(`${robotPath(id)}/patrol-routes/${encodeURIComponent(String(routeId))}`))
}
export function simulateRobotPatrol(id: RobotDevice['id'], routeId: string | number): Promise<PatrolTask> {
  return unwrap(robotService.post(`${robotPath(id)}/patrol/simulate`, { routeId: String(routeId) }))
}
export function getPatrolTasks(id: RobotDevice['id']): Promise<PatrolTask[]> {
  return unwrap(robotService.get(`${robotPath(id)}/patrol/tasks`))
}
export function controlPatrolTask(id: RobotDevice['id'], taskId: string, action: 'pause' | 'resume' | 'cancel'): Promise<PatrolTask> {
  return unwrap(robotService.post(`${robotPath(id)}/patrol/tasks/${encodeURIComponent(taskId)}/${action}`))
}
