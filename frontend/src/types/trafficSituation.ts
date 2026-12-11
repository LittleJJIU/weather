export interface SituationDevice { id: string; name: string }

export interface SituationWindowInput {
  deviceId: string
  start: string
  end: string
}

export interface SituationInput {
  primary: SituationWindowInput
  comparison?: SituationWindowInput
}

export interface SituationAlert {
  id: number
  timestamp: string
  occupancy: number
  slowRatio: number
  hasEvidence: boolean
}

export interface SituationBucket {
  offsetMinutes: number
  durationMinutes: number
  sampledMinutes: number
  meanScore: number | null
}

export interface SituationWindow {
  device: SituationDevice
  start: string
  end: string
  expectedMinutes: number
  sampledMinutes: number
  meanScore: number | null
  latestSampleAt: string | null
  alertCount: number
  alerts: SituationAlert[]
  buckets: SituationBucket[]
}

export interface TrafficSituation {
  timezone: string
  queriedAt: string
  primary: SituationWindow
  comparison?: SituationWindow | null
  scoreComparison?: {
    matchedMinutes: number
    primaryMean: number | null
    comparisonMean: number | null
    difference: number | null
  } | null
  notes: string[]
}

const isRecord = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const isDate = (value: unknown) => typeof value === 'string' && Number.isFinite(Date.parse(value))
const isCount = (value: unknown) => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const isNumber = (value: unknown) => typeof value === 'number' && Number.isFinite(value)
const isScore = (value: unknown) => value === null || (isNumber(value) && Number(value) >= 0 && Number(value) <= 10)

function isWindow(value: unknown): value is SituationWindow {
  return isRecord(value) && isRecord(value.device) && typeof value.device.id === 'string' && typeof value.device.name === 'string' &&
    isDate(value.start) && isDate(value.end) && (value.latestSampleAt === null || isDate(value.latestSampleAt)) &&
    isCount(value.expectedMinutes) && isCount(value.sampledMinutes) && isCount(value.alertCount) && isScore(value.meanScore) &&
    Array.isArray(value.buckets) && value.buckets.length <= 24 && value.buckets.every(bucket =>
      isRecord(bucket) && isCount(bucket.offsetMinutes) && isCount(bucket.durationMinutes) &&
      isCount(bucket.sampledMinutes) && isScore(bucket.meanScore)) &&
    Array.isArray(value.alerts) && value.alerts.length <= 8 && value.alerts.every(alert =>
      isRecord(alert) && isCount(alert.id) && isDate(alert.timestamp) && isNumber(alert.occupancy) &&
      isNumber(alert.slowRatio) && typeof alert.hasEvidence === 'boolean')
}

function readTrafficSituation(value: unknown): TrafficSituation | undefined {
  if (!isRecord(value) || value.timezone !== 'Asia/Shanghai' || !isDate(value.queriedAt) || !isWindow(value.primary) ||
      (value.comparison != null && !isWindow(value.comparison)) || !Array.isArray(value.notes) ||
      value.notes.length > 8 || !value.notes.every(note => typeof note === 'string' && note.length <= 300)) return
  const comparison = value.scoreComparison
  if (comparison != null && (!isRecord(comparison) || !isCount(comparison.matchedMinutes) ||
      !isScore(comparison.primaryMean) || !isScore(comparison.comparisonMean) ||
      (comparison.difference !== null && !isNumber(comparison.difference)))) return
  return value as unknown as TrafficSituation
}

export function readTrafficSituations(values: unknown, legacy?: unknown): TrafficSituation[] {
  const candidates = Array.isArray(values) ? values.slice(0, 4) : [legacy]
  return candidates.map(readTrafficSituation).filter((card): card is TrafficSituation => card !== undefined)
}
