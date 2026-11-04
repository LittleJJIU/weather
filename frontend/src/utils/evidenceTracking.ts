import type { EvidenceTargetFrame, EvidenceTracking } from '../types/evidence'

export function trackingIndex(value: EvidenceTracking): Map<number, EvidenceTargetFrame> {
  const result = new Map<number, EvidenceTargetFrame>()
  if (!Number.isFinite(value?.fps) || value.fps <= 0 || value.fps > 240 || !Array.isArray(value.frames)) return result
  for (const frame of value.frames.slice(0, 6000)) {
    if (!Number.isSafeInteger(frame.frameIndex) || frame.frameIndex < 0 || !Number.isFinite(frame.timestampSeconds)) continue
    const box = frame.bbox
    if (box !== null && (!Array.isArray(box) || box.length !== 4 ||
        !box.every(n => Number.isFinite(n) && n >= 0 && n <= 1) || box[2] <= box[0] || box[3] <= box[1])) continue
    result.set(frame.frameIndex, frame)
  }
  return result
}

export function targetFrameAt(index: Map<number, EvidenceTargetFrame>, fps: number, seconds: number) {
  if (!Number.isFinite(seconds) || seconds < 0 || !Number.isFinite(fps) || fps <= 0) return null
  // Exact frame lookup: never carry the previous box across a tracking gap.
  return index.get(Math.floor(seconds * fps + .0001)) ?? null
}

export function containedVideoRect(width: number, height: number, videoWidth: number, videoHeight: number) {
  if (Math.min(width, height, videoWidth, videoHeight) <= 0) return { x: 0, y: 0, width: 0, height: 0 }
  const scale = Math.min(width / videoWidth, height / videoHeight)
  return { x: (width - videoWidth * scale) / 2, y: (height - videoHeight * scale) / 2,
    width: videoWidth * scale, height: videoHeight * scale }
}
