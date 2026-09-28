import axios from 'axios'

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
  type: string
  size?: number | null
  position?: string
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

export interface VideoSegmentationResult {
  blob: Blob
  filename: string
}

const robotService = axios.create({
  baseURL: '/robot-api',
  timeout: 8000,
})

const robotAlgorithmService = axios.create({
  baseURL: '/robot-algorithm',
  timeout: 0,
})

export const robotRouteApiEnabled = import.meta.env.VITE_ROBOT_ROUTE_API_ENABLED === 'true'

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
 * 预留的机器狗路线接口契约。
 * 默认不会调用；仅当 VITE_ROBOT_ROUTE_API_ENABLED=true 时由路线弹窗启用。
 * 机器狗端需要实现对应的 GET / PUT / POST 接口并返回 RobotApiResponse<T>。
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

export async function segmentRobotImage(file: File, onUploadComplete?: () => void): Promise<ImageSegmentationResult> {
  const formData = new FormData()
  formData.append('file', file)
  try {
    const response = await robotAlgorithmService.post<ImageSegmentationResult>('/upload_image', formData, {
      onUploadProgress: event => {
        if (event.total && event.loaded >= event.total) onUploadComplete?.()
      },
    })
    if (!response.data?.segmented_image) throw new Error('算法服务未返回分割结果图片')
    return response.data
  } catch (error) {
    return throwAlgorithmError(error, '图片分割失败')
  }
}

export async function segmentRobotVideo(file: File, onUploadComplete?: () => void): Promise<VideoSegmentationResult> {
  const formData = new FormData()
  formData.append('file', file)
  try {
    const response = await robotAlgorithmService.post<Blob>('/upload_video', formData, {
      responseType: 'blob',
      onUploadProgress: event => {
        if (event.total && event.loaded >= event.total) onUploadComplete?.()
      },
    })
    if (!(response.data instanceof Blob) || response.data.size === 0) {
      throw new Error('算法服务未返回分割视频')
    }
    const disposition = String(response.headers['content-disposition'] || '')
    const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
    const plainName = disposition.match(/filename="?([^";]+)"?/i)?.[1]
    return {
      blob: response.data,
      filename: encodedName ? decodeURIComponent(encodedName) : plainName || 'segmented_video.mp4',
    }
  } catch (error) {
    return throwAlgorithmError(error, '视频分割失败')
  }
}

export async function saveRobotSegmentedImage(
  result: ImageSegmentationResult,
  position = '',
): Promise<string> {
  if (!result.segmented_image) throw new Error('缺少可同步的分割结果图片')
  if (!result.type || result.max_width == null) throw new Error('分割结果缺少裂缝类型或宽度，无法同步告警')

  const imageResponse = await fetch(result.segmented_image)
  if (!imageResponse.ok) throw new Error('无法读取分割结果图片')

  const formData = new FormData()
  formData.append('file', await imageResponse.blob(), 'segmented_image.png')
  formData.append('size', String(result.max_width))
  formData.append('position', position)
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
