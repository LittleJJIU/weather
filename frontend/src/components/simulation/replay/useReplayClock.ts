import { onBeforeUnmount, ref, watch } from 'vue'

/** One bounded clock for interactive states, source video and exported views. */
export function useReplayClock(duration: () => number) {
  const time = ref(0), playing = ref(false), rate = ref(1)
  let frame = 0, previous = 0, lastUpdate = 0
  function stop() { playing.value = false; cancelAnimationFrame(frame); previous = 0 }
  function advance(now: number) {
    if (!playing.value) return
    if (!previous) previous = now
    if (now - lastUpdate >= 1000 / 30) {
      time.value = Math.min(duration(), time.value + (now - previous) / 1000 * rate.value)
      previous = now; lastUpdate = now
    }
    if (time.value >= duration()) stop()
    else frame = requestAnimationFrame(advance)
  }
  function toggle() {
    if (playing.value) { stop(); return }
    if (!duration()) return
    if (time.value >= duration()) time.value = 0
    playing.value = true; previous = 0; frame = requestAnimationFrame(advance)
  }
  function seek(value: number) { time.value = Math.max(0, Math.min(duration(), value)); previous = 0 }
  watch(duration, () => { stop(); time.value = 0 })
  const hidden = () => { if (document.hidden) stop() }
  document.addEventListener('visibilitychange', hidden)
  onBeforeUnmount(() => { stop(); document.removeEventListener('visibilitychange', hidden) })
  return { time, playing, rate, toggle, seek, stop }
}
