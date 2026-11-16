import type { ReplayVehicle, SimulationPlayback } from '../../../types/eventSimulation'

export interface VehiclePose {
  vehicle: ReplayVehicle
  x: number
  y: number
  heading: number
  speed: number | null
}

export function frameAt(times: number[], time: number): number {
  let low = 0, high = times.length - 1
  while (low < high) {
    const middle = Math.ceil((low + high) / 2)
    if (times[middle] <= time) low = middle
    else high = middle - 1
  }
  return low
}

export function poseAt(vehicle: ReplayVehicle, times: number[], time: number): VehiclePose | null {
  if (time < times[0] || time > times[times.length - 1]) return null
  const index = frameAt(times, time), a = vehicle.samples[index]
  if (!a) return null
  const b = vehicle.samples[index + 1], interval = times[index + 1] - times[index]
  // Never bridge an unsupported/missing state or extrapolate outside the clip.
  const fraction = b && interval > 0 && interval <= .5 ? Math.min(1, (time - times[index]) / interval) : 0
  const delta = b ? Math.atan2(Math.sin(b[2] - a[2]), Math.cos(b[2] - a[2])) : 0
  return { vehicle, x: a[0] + (b ? b[0] - a[0] : 0) * fraction,
    y: a[1] + (b ? b[1] - a[1] : 0) * fraction, heading: a[2] + delta * fraction,
    speed: a[3] === null ? null : b && b[3] !== null ? a[3] + (b[3] - a[3]) * fraction : a[3] }
}

export function posesAt(data: SimulationPlayback, time: number): VehiclePose[] {
  return data.vehicles.map(vehicle => poseAt(vehicle, data.times, time)).filter((p): p is VehiclePose => p !== null)
}

export function footprint(pose: VehiclePose): [number, number][] {
  const { length, width } = pose.vehicle.dimensions_m
  const c = Math.cos(pose.heading), s = Math.sin(pose.heading)
  return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => [
    pose.x + a * length / 2 * c - b * width / 2 * s,
    pose.y + a * length / 2 * s + b * width / 2 * c,
  ])
}

function pointSegment(p: number[], a: number[], b: number[]) {
  const dx = b[0] - a[0], dy = b[1] - a[1]
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy || 1)))
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)
}

export function distances(a: VehiclePose, b: VehiclePose) {
  const first = footprint(a), second = footprint(b)
  const separated = [a.heading, a.heading + Math.PI / 2, b.heading, b.heading + Math.PI / 2].some(angle => {
    const axis = [Math.cos(angle), Math.sin(angle)]
    const left = first.map(p => p[0] * axis[0] + p[1] * axis[1])
    const right = second.map(p => p[0] * axis[0] + p[1] * axis[1])
    return Math.max(...left) < Math.min(...right) || Math.max(...right) < Math.min(...left)
  })
  let clearance = 0
  if (separated) {
    clearance = Infinity
    for (const [polygon, other] of [[first, second], [second, first]]) {
      for (const p of polygon) for (let i = 0; i < 4; i++) {
        clearance = Math.min(clearance, pointSegment(p, other[i], other[(i + 1) % 4]))
      }
    }
  }
  return { center: Math.hypot(a.x - b.x, a.y - b.y), clearance, overlapping: !separated }
}

export function traveledDistance(vehicle: ReplayVehicle, times: number[], time: number) {
  let result = 0
  for (let i = 1; i < times.length && times[i - 1] < time; i++) {
    const a = vehicle.samples[i - 1], b = vehicle.samples[i]
    if (!a || !b || times[i] - times[i - 1] > .5) continue
    const fraction = Math.min(1, (time - times[i - 1]) / (times[i] - times[i - 1]))
    result += Math.hypot(b[0] - a[0], b[1] - a[1]) * fraction
  }
  return result
}
