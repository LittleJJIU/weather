/** Keep overlays paired with the image that actually finished decoding. */
export class FrameOverlays {
  private cameras = new Map<string, Map<string, any>>();

  remember(cameraId: string | number, frame: any) {
    const key = String(cameraId);
    let frames = this.cameras.get(key);
    if (!frames) {
      frames = new Map();
      this.cameras.set(key, frames);
    }
    frames.set(frame.image, frame);
    while (frames.size > 3) frames.delete(frames.keys().next().value!);
    while (this.cameras.size > 8) this.cameras.delete(this.cameras.keys().next().value!);
  }

  get(cameraId: string | number, image: string) {
    return this.cameras.get(String(cameraId))?.get(image);
  }

  clear() { this.cameras.clear(); }
}

export function passesDetectionThreshold(detection: any, score: number, threshold: number) {
  return Number.isFinite(score) && (score >= threshold || (detection?.tracking_confirmed === true &&
    detection?.tracking_only === true && detection?.track_id != null));
}
