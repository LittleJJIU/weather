<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { SimulationPlayback } from '../../../types/eventSimulation'
import type { VehiclePose } from './kinematics'
import { createReplayScene, type CameraPreset } from './sceneRenderer'

const props = defineProps<{ data: SimulationPlayback; poses: VehiclePose[]; selected: string; compare: string }>()
const emit = defineEmits<{ (event: 'select', id: string): void }>()
const host = ref<HTMLElement>(), root = ref<HTMLElement>(), failure = ref(''), showGrid = ref(false)
let scene: ReturnType<typeof createReplayScene> | undefined
function update() { scene?.update(props.poses, props.selected, props.compare) }
onMounted(() => {
  try { scene = createReplayScene(host.value!, props.data, id => emit('select', id)); update() }
  catch { failure.value = '当前浏览器无法创建三维画面，请启用 WebGL 或切换到导出视频。' }
})
watch([() => props.poses, () => props.selected, () => props.compare], update)
watch(showGrid, visible => scene?.toggleGrid(visible))
function setView(view: CameraPreset) { scene?.resetView(view) }
async function fullscreen() {
  try {
    if (document.fullscreenElement === root.value) await document.exitFullscreen()
    else await root.value?.requestFullscreen()
  } catch { /* Fullscreen is optional; orbit and playback remain available. */ }
}
onBeforeUnmount(() => scene?.dispose())
</script>

<template>
  <div ref="root" class="scene-viewport">
    <div ref="host" class="canvas-host"></div>
    <div class="scene-tools" aria-label="场景视角操作">
      <button title="恢复三维斜视" @click="setView('oblique')">斜视</button>
      <button title="查看全场俯视" @click="setView('overview')">俯视</button>
      <button :disabled="!poses.some(p => p.vehicle.id === selected)" @click="setView('follow')">跟随</button>
      <span></span><button :aria-pressed="showGrid" @click="showGrid = !showGrid">网格</button>
      <button @click="fullscreen">全屏</button>
    </div>
    <p class="orbit-hint">左键旋转 · 右键平移 · 滚轮缩放 · 点击车辆选择</p>
    <p v-if="failure" class="webgl-error" role="alert">{{ failure }}</p>
    <div class="scene-legend"><i></i>事件目标 <b></b>所选轨迹</div>
  </div>
</template>

<style scoped>
.scene-viewport { height:100%; min-height:320px; position:relative; background:var(--sf-stage); overflow:hidden; }
.scene-viewport:fullscreen { width:100vw; height:100vh; }
.canvas-host { position:absolute; inset:0; }
.canvas-host :deep(canvas) { display:block; width:100%; height:100%; touch-action:none; }
.scene-tools { position:absolute; top:16px; left:16px; display:flex; gap:4px; padding:4px; background:var(--sf-panel-solid); border:1px solid var(--sf-border); border-radius:9px; }
.scene-tools button { padding:7px 12px; border:0; color:var(--sf-text); background:transparent; cursor:pointer; border-radius:5px; font-size:12px; }
.scene-tools button:hover,.scene-tools button[aria-pressed=true] { background:var(--sf-active); color:white; }
.scene-tools button:disabled { opacity:.4; cursor:default; }
.scene-tools span { width:1px; background:var(--sf-border); margin:6px 3px; }
.orbit-hint { position:absolute; bottom:13px; left:16px; margin:0; font-size:11px; color:var(--sf-muted); padding:7px 10px; border-radius:5px; background:var(--sf-panel-solid); pointer-events:none; }
.scene-legend { position:absolute; right:16px; bottom:16px; display:flex; align-items:center; gap:7px; color:var(--sf-text); font-size:11px; padding:7px 9px; background:var(--sf-panel-solid); border-radius:5px; pointer-events:none; }
.scene-legend i,.scene-legend b { width:8px; height:8px; border-radius:2px; background:#ebc36e; }
.scene-legend b { margin-left:9px; background:var(--sf-accent); }
.webgl-error { position:absolute; inset:25%; display:grid; place-content:center; font-size:13px; line-height:1.8; color:#f4caa3; text-align:center; }
@media(max-width:700px) { .scene-legend { bottom:50px; right:12px; } .orbit-hint { font-size:10px; } }
</style>
