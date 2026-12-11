<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Close, UploadFilled, VideoCamera } from '@element-plus/icons-vue'
import { uploadSimulationVideo } from '../../api/eventSimulation'
import { useAuthStore } from '../../store/auth'
import type { EventSimulationJob } from '../../types/eventSimulation'

const emit = defineEmits<{ (event: 'close'): void; (event: 'uploaded', job: EventSimulationJob): void }>()
const auth = useAuthStore()
const dialog = ref<HTMLElement>(), fileInput = ref<HTMLInputElement>()
const file = ref<File>(), busy = ref(false), progress = ref(0), error = ref(''), dragging = ref(false)
const controller = new AbortController()
const previousFocus = document.activeElement as HTMLElement | null
let disposed = false

function choose(value?: File) {
  if (busy.value) return
  file.value = undefined; error.value = ''
  if (!value) return
  if (!/\.mp4$/i.test(value.name)) { error.value = '请选择 MP4 视频。'; return }
  if (!value.size || value.size > 128 * 1024 * 1024) { error.value = '请选择非空且不超过128 MiB的视频。'; return }
  file.value = value
}
function drop(event: DragEvent) { dragging.value = false; choose(event.dataTransfer?.files[0]) }
function close() { if (!busy.value) emit('close') }
function keydown(event: KeyboardEvent) {
  if (event.key === 'Escape') { event.preventDefault(); close() }
  if (event.key !== 'Tab') return
  const controls = Array.from(dialog.value?.querySelectorAll<HTMLElement>('button,input') || [])
    .filter(element => !element.hasAttribute('disabled') && element.getClientRects().length)
  const first = controls[0], last = controls[controls.length - 1]
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
}
async function submit() {
  if (!file.value || busy.value) return
  const identity = auth.sessionKey
  busy.value = true; error.value = ''; progress.value = 0
  try {
    const job = await uploadSimulationVideo(file.value, controller.signal, value => { progress.value = value })
    if (!disposed && identity === auth.sessionKey) { emit('uploaded', job); emit('close') }
  } catch (cause: any) {
    if (!disposed && !controller.signal.aborted && identity === auth.sessionKey) {
      const detail = cause.response?.data?.detail
      error.value = typeof detail === 'string' ? detail : '视频提交失败，请检查连接后重试。'
    }
  } finally { busy.value = false }
}
watch(() => auth.sessionKey, () => { controller.abort(); emit('close') })
onMounted(() => void nextTick(() => dialog.value?.querySelector<HTMLButtonElement>('button')?.focus()))
onBeforeUnmount(() => { disposed = true; controller.abort(); previousFocus?.focus() })
</script>

<template>
  <Teleport to="body">
    <div class="simulation-dialog-theme reconstruction-upload-mask" @click.self="close">
      <section ref="dialog" class="reconstruction-upload" role="dialog" aria-modal="true" aria-labelledby="reconstruction-upload-title" @keydown="keydown">
        <header><div class="upload-icon"><VideoCamera /></div><div><h2 id="reconstruction-upload-title">上传视频重建</h2><p>选择本地道路录像</p></div><button :disabled="busy" aria-label="关闭上传视频" @click="close"><Close /></button></header>
        <form @submit.prevent="submit">
          <div class="upload-body">
            <input ref="fileInput" type="file" accept=".mp4,video/mp4" :disabled="busy" aria-label="选择重建视频" @change="choose(($event.target as HTMLInputElement).files?.[0])" />
            <button class="upload-drop" :class="{dragging}" type="button" :disabled="busy" @click="fileInput?.click()" @dragover.prevent="dragging=true" @dragleave.prevent="dragging=false" @drop.prevent="drop">
              <UploadFilled /><strong>{{file?.name || '点击选择或拖入视频'}}</strong><span>{{file ? `${(file.size / 1024 / 1024).toFixed(1)} MB · 点击更换` : 'MP4 · 30秒以内 · 最大128 MiB'}}</span>
            </button>
            <div v-if="busy" class="upload-progress" role="status"><div><span>{{progress < 100 ? '正在上传视频' : '正在校验并创建任务'}}</span><b>{{progress}}%</b></div><div class="upload-progress-track"><i :style="{width: progress + '%'}" /></div></div>
            <p v-if="error" class="upload-error" role="alert">{{error}}</p>
          </div>
          <footer><button type="button" :disabled="busy" @click="close">取消</button><button class="upload-submit" :disabled="busy || !file">{{busy ? '正在提交…' : '开始重建'}}</button></footer>
        </form>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.reconstruction-upload-mask { position:fixed;inset:0;z-index:2200;background:#031a38b8;backdrop-filter:blur(4px);display:grid;place-items:center;padding:20px;color:var(--sf-text);font-family:Inter,"Microsoft YaHei",sans-serif;box-sizing:border-box }
.reconstruction-upload { width:min(550px,100%);background:var(--sf-panel-solid);border:1px solid var(--sf-border);border-radius:12px;overflow:hidden;box-shadow:0 20px 70px #00133166 }
header { display:flex;align-items:center;gap:13px;padding:21px 24px;border-bottom:1px solid var(--sf-border) } .upload-icon { width:40px;height:40px;display:grid;place-items:center;border:1px solid var(--sf-border);border-radius:10px;background:var(--sf-active);color:var(--sf-accent-soft) } svg { width:21px;height:21px } h2 { font-size:17px;font-weight:500;margin:0 } header p { margin:6px 0 0;color:var(--sf-muted);font-size:11px } header>button { margin-left:auto;padding:4px;border-color:transparent;background:none }
button { font:inherit;font-size:12px;color:var(--sf-text);border:1px solid var(--sf-border);border-radius:6px;background:var(--sf-input);padding:9px 16px;cursor:pointer } button:hover:not(:disabled) { background:var(--sf-hover) } button:disabled { opacity:.5;cursor:not-allowed } button:focus-visible { outline:2px solid var(--sf-accent-soft);outline-offset:3px }
.upload-body { padding:24px } input[type=file] { position:absolute;width:1px;height:1px;opacity:0;pointer-events:none } .upload-drop { display:flex;flex-direction:column;align-items:center;justify-content:center;gap:13px;width:100%;min-height:195px;padding:24px;border:1px dashed var(--sf-accent);background:var(--sf-header) }.upload-drop.dragging { background:var(--sf-active) }.upload-drop svg { width:37px;height:37px;color:var(--sf-accent-soft) }.upload-drop strong { max-width:100%;overflow-wrap:anywhere;font-size:13px;font-weight:500 }.upload-drop span { color:var(--sf-muted);font-size:11px }
.upload-progress { margin-top:20px;font-size:11px;color:var(--sf-muted) }.upload-progress>div:first-child { display:flex;justify-content:space-between }.upload-progress b { font-weight:400 }.upload-progress-track { margin-top:10px;height:4px;background:var(--sf-input);border-radius:3px;overflow:hidden }.upload-progress-track i { display:block;height:100%;background:var(--sf-accent);transition:width .15s }.upload-error { color:var(--sf-warning);font-size:12px;line-height:1.7;margin:16px 0 0 }
footer { display:flex;justify-content:flex-end;gap:10px;padding:16px 24px;border-top:1px solid var(--sf-border);background:var(--sf-header) }.upload-submit { background:var(--sf-primary);border-color:var(--sf-accent) }
</style>
