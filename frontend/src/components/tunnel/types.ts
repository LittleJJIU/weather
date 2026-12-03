export type ModelVariant = 'easy' | 'medium' | 'difficult';
export interface Point {
  x: number;
  y: number;
}
export interface Region {
  id: string;
  name: string;
  kind: 'danger' | 'work';
  points: Point[];
}
export interface ProtectionRules {
  helmet: boolean;
  vest: boolean;
  zone: boolean;
  dwell: boolean;
  dwellSeconds: number;
  cooldown: number;
}
export interface ProcessingSettings {
  variant: ModelVariant;
  fps: number;
  maxEdge: number;
  confidence: number;
}
export interface Detection {
  class_name: string;
  score: number;
  bbox: [number, number, number, number];
}
export const detectionClasses = [
  { name: 'person', label: '人员', color: '#32c5ff' },
  { name: 'Safety helmet', label: '安全帽', color: '#ffc43d' },
  { name: 'Reflective Vest', label: '反光衣', color: '#42e087' },
] as const;
export function detectionName(name: string): string {
  return detectionClasses.find(item => item.name === name)?.label || '目标';
}
export function detectionColor(name: string): string {
  return detectionClasses.find(item => item.name === name)?.color || '#32c5ff';
}
export interface FrameResult {
  frameId: number;
  timestamp: number;
  width: number;
  height: number;
  image: string;
  enhancementMs: number;
  enhancementApplied: boolean;
  detectionMs: number;
  processingMs: number;
  originalBrightness: number;
  enhancedBrightness: number;
  detections: Detection[];
  detectionInput: 'original';
}
export interface TunnelStatus {
  enhancementReady: boolean;
  detectorReady: boolean;
  detectionInput: 'original';
  variants: {
    id: ModelVariant;
    name: string;
    available: boolean;
  }[];
}
export const defaultSettings = (): ProcessingSettings => ({ variant: 'easy', fps: 15, maxEdge: 1280, confidence: .25 });
export const defaultRules = (): ProtectionRules => ({ helmet: true, vest: true, zone: true, dwell: false, dwellSeconds: 8, cooldown: 30 });
export function validPolygon(points: Point[]): boolean {
  if (points.length < 3 || points.length > 32 || points.some(p => !Number.isFinite(p.x) || !Number.isFinite(p.y)
    || p.x < 0 || p.x > 1 || p.y < 0 || p.y > 1))
    return false;
  const cross = (a: Point, b: Point, c: Point) => (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
  const onSegment = (a: Point, b: Point, p: Point) => Math.abs(cross(a, b, p)) < 1e-9
    && p.x >= Math.min(a.x, b.x) && p.x <= Math.max(a.x, b.x) && p.y >= Math.min(a.y, b.y) && p.y <= Math.max(a.y, b.y);
  let area = 0;
  for (let i = 0;i < points.length;i++) {
    const a = points[i], b = points[(i + 1) % points.length];
    if (Math.hypot(a.x - b.x, a.y - b.y) < .001)
      return false;
    area += a.x * b.y - a.y * b.x;
    for (let j = i + 2;j < points.length;j++) {
      if (i === 0 && j === points.length - 1)
        continue;
      const c = points[j], d = points[(j + 1) % points.length];
      if (cross(a, b, c) * cross(a, b, d) < 0 && cross(c, d, a) * cross(c, d, b) < 0
        || onSegment(a, b, c) || onSegment(a, b, d) || onSegment(c, d, a) || onSegment(c, d, b))
        return false;
    }
  }
  return Math.abs(area) >= .002;
}
