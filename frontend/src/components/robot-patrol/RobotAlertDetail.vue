<template>
  <transition name="robot-modal-fade">
    <div class="robot-modal-mask" @click.self="$emit('close')">
      <section class="robot-alert-modal" role="dialog" aria-modal="true" aria-label="裂缝告警详情">
        <div class="modal-top-bar" :class="severityClass"></div>

        <header class="modal-header">
          <div class="title-wrap">
            <span class="type-dot" :class="severityClass"></span>
            <div>
              <h2>{{ alarm.type || '裂缝告警' }}</h2>
              <p>告警编号 #{{ alarm.id }}</p>
            </div>
          </div>
          <div class="header-actions">
            <span class="status-pill" :class="statusClass">{{ statusText }}</span>
            <button class="close-btn" type="button" aria-label="关闭" @click="$emit('close')">
              <component :is="IconMap.Close" />
            </button>
          </div>
        </header>

        <div class="modal-body">
          <div class="snapshot-column">
            <div class="snapshot-wrap">
              <div class="snapshot-empty">
                <component :is="isVideo ? IconMap.VideoCamera : IconMap.Picture" />
                <span>{{ mediaError ? (isVideo ? '视频暂时无法播放' : '截图暂时无法显示') : isVideo ? '暂无告警视频' : '暂无裂缝截图' }}</span>
                <a v-if="isVideo && imageUrl && mediaError" :href="imageUrl" download>下载视频</a>
              </div>
              <video
                v-if="isVideo && imageUrl && !mediaError"
                :key="imageUrl"
                :src="imageUrl"
                class="snapshot-image"
                controls
                playsinline
                preload="metadata"
                @error="mediaError = true"
              ></video>
              <img
                v-else-if="!isVideo && imageUrl && !mediaError"
                :src="imageUrl"
                :alt="`${alarm.type || '裂缝'}截图`"
                class="snapshot-image"
                @error="mediaError = true"
              />
              <span class="snapshot-tag" :class="severityClass">{{ alarm.type || '裂缝' }}</span>
            </div>
            <div class="analysis-card">
              <span>巡检识别结果</span>
              <p>
                机器狗在 <strong>{{ alarm.position || '未知位置' }}</strong>
                识别到 <strong>{{ alarm.type || '裂缝' }}</strong>，结果已记录至告警中心。
              </p>
            </div>
          </div>

          <div class="detail-column">
            <div class="info-grid">
              <div class="info-item">
                <span>裂缝类型</span>
                <strong :class="severityClass">{{ alarm.type || '—' }}</strong>
              </div>
              <div class="info-item">
                <span>发生时间</span>
                <strong>{{ alarm.createTime || '—' }}</strong>
              </div>
              <div class="info-item">
                <span>巡检位置</span>
                <strong>{{ alarm.position || '—' }}</strong>
              </div>
              <div class="info-item">
                <span>{{ isVideo ? '平均裂缝宽度 / AVG WIDTH' : '裂缝宽度 / SIZE' }}</span>
                <strong>{{ formatSize(alarm.size) }}{{ isVideo && alarm.size != null ? ' px' : '' }}</strong>
                <div class="width-range">
                  <div><span>最小宽度</span><strong>{{ formatWidth(alarm.minWidth) }}</strong></div>
                  <div><span>最大宽度</span><strong>{{ formatWidth(maxWidth) }}</strong></div>
                </div>
              </div>
              <div class="info-item">
                <span>所属机器狗</span>
                <strong>{{ alarm.robotName || robotName || '—' }}</strong>
              </div>
              <div class="info-item">
                <span>当前处理状态</span>
                <strong :class="statusClass">{{ statusText }}</strong>
              </div>
            </div>

            <div class="divider"></div>

            <div class="handle-section">
              <div class="handle-title">告警处理</div>
              <div class="handle-actions">
                <button
                  type="button"
                  class="handle-btn pending"
                  :class="{ active: alarm.handle === 0 }"
                  :disabled="updating || alarm.handle === 0"
                  @click="$emit('change-handle', 0)"
                >
                  <component :is="IconMap.Clock" />
                  待处理
                </button>
                <button
                  type="button"
                  class="handle-btn handled"
                  :class="{ active: alarm.handle === 2 }"
                  :disabled="updating || alarm.handle === 2"
                  @click="$emit('change-handle', 2)"
                >
                  <component :is="IconMap.CircleCheck" />
                  {{ updating ? '保存中…' : '已处理' }}
                </button>
              </div>
              <p class="handle-hint">状态值 1 沿用机器狗后端定义，本阶段不提供重新定义或操作入口。</p>
            </div>
          </div>
        </div>
      </section>
    </div>
  </transition>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import * as Icons from '@element-plus/icons-vue'
import { getRobotAlarmImageUrl, isRobotAlarmVideo, type RobotAlarm } from '../../api/robotPatrol'

const props = defineProps<{
  alarm: RobotAlarm
  robotName?: string
  updating?: boolean
}>()

defineEmits<{
  (event: 'close'): void
  (event: 'change-handle', handle: 0 | 2): void
}>()

const IconMap = Icons as any
const imageUrl = computed(() => getRobotAlarmImageUrl(props.alarm.picSrc))
const isVideo = computed(() => isRobotAlarmVideo(props.alarm))
// Legacy image alarms stored their maximum in size; video size is an average.
const maxWidth = computed(() => props.alarm.maxWidth ?? (isVideo.value ? null : props.alarm.size))
const mediaError = ref(false)
watch(imageUrl, () => { mediaError.value = false })
const severityClass = computed(() => props.alarm.type?.includes('危险') ? 'danger' : 'warning')
const statusClass = computed(() => {
  if (props.alarm.handle === 2) return 'handled'
  if (props.alarm.handle === 1) return 'status-one'
  return 'pending'
})
const statusText = computed(() => {
  if (props.alarm.handle === 2) return '已处理'
  if (props.alarm.handle === 1) return '误报'
  return '待处理'
})

const formatSize = (size?: number | null) => size == null ? '—' : String(size)
const formatWidth = (width?: number | null) => width != null && Number.isFinite(width) ? `${width} px` : '—'

</script>

<style scoped>
.robot-modal-mask {
  position: fixed; inset: 0; z-index: 2000;
  display: flex; align-items: center; justify-content: center;
  padding: 24px; background: rgba(1, 8, 22, 0.78); backdrop-filter: blur(8px);
}
.robot-alert-modal {
  width: 1000px; max-width: 95vw; overflow: hidden;
  color: #e2e8f0; border: 1px solid rgba(0, 234, 255, 0.22); border-radius: 14px;
  background: linear-gradient(145deg, #0b1929 0%, #060f1a 100%);
  box-shadow: 0 0 60px rgba(0, 0, 0, 0.8), 0 0 30px rgba(0, 234, 255, 0.08);
}
.modal-top-bar { height: 3px; }
.modal-top-bar.danger { background: linear-gradient(90deg, #ff4d4f, #ff7875); }
.modal-top-bar.warning { background: linear-gradient(90deg, #faad14, #ffc53d); }
.modal-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 18px 22px 14px; border-bottom: 1px solid rgba(255,255,255,0.07);
}
.title-wrap, .header-actions { display: flex; align-items: center; gap: 12px; }
.title-wrap h2 { margin: 0; color: #f1f5f9; font-size: 17px; }
.title-wrap p { margin: 2px 0 0; color: #475569; font: 11px Consolas, monospace; }
.type-dot { width: 10px; height: 10px; border-radius: 50%; box-shadow: 0 0 8px currentColor; }
.type-dot.danger { color: #ff4d4f; background: #ff4d4f; }
.type-dot.warning { color: #faad14; background: #faad14; }
.status-pill {
  padding: 3px 12px; border: 1px solid; border-radius: 20px;
  font-size: 11px; font-weight: 700;
}
.pending { color: #faad14; }
.handled { color: #22c55e; }
.status-one { color: #38bdf8; }
.status-pill.pending { background: rgba(250,173,20,.1); border-color: rgba(250,173,20,.3); }
.status-pill.handled { background: rgba(34,197,94,.1); border-color: rgba(34,197,94,.3); }
.status-pill.status-one { background: rgba(56,189,248,.1); border-color: rgba(56,189,248,.3); }
.close-btn {
  width: 30px; height: 30px; display: grid; place-items: center; cursor: pointer;
  color: #64748b; border: 1px solid rgba(255,255,255,.1); border-radius: 7px;
  background: rgba(255,255,255,.04); transition: .2s ease;
}
.close-btn:hover { color: #ff4d4f; border-color: #ff4d4f; background: rgba(255,77,79,.1); }
.close-btn svg { width: 16px; }
.modal-body { display: flex; min-height: 420px; }
.snapshot-column {
  width: 410px; flex-shrink: 0; display: flex; flex-direction: column;
  border-right: 1px solid rgba(255,255,255,.07);
}
.snapshot-wrap {
  position: relative; flex: 1; min-height: 280px; overflow: hidden;
  display: flex; align-items: center; justify-content: center; background: #030a14;
}
.snapshot-empty { display: flex; flex-direction: column; align-items: center; gap: 9px; color: #1e3a56; font-size: 12px; }
.snapshot-empty svg { width: 40px; height: 40px; }
.snapshot-empty a { color: #00eaff; }
.snapshot-image { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; background: #030a14; }
.snapshot-tag {
  position: absolute; top: 10px; left: 10px; z-index: 2;
  padding: 3px 9px; border-radius: 4px; font-size: 10px; font-weight: 700;
}
.snapshot-tag.danger { color: #fff; background: rgba(255,77,79,.92); }
.snapshot-tag.warning { color: #07111f; background: rgba(250,173,20,.92); }
.analysis-card { padding: 14px 16px; border-top: 1px solid rgba(255,255,255,.07); background: rgba(0,0,0,.18); }
.analysis-card > span { color: #00eaff; font-size: 10px; font-weight: 700; letter-spacing: 1px; }
.analysis-card p { margin: 7px 0 0; color: #64748b; font-size: 12px; line-height: 1.7; }
.analysis-card strong { color: #94a3b8; }
.detail-column { flex: 1; display: flex; flex-direction: column; padding: 20px; }
.info-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.info-item { padding: 11px 13px; border: 1px solid rgba(255,255,255,.05); border-radius: 7px; background: rgba(255,255,255,.02); }
.info-item span { display: block; margin-bottom: 5px; color: #475569; font-size: 10px; font-weight: 700; letter-spacing: .5px; }
.info-item strong { display: block; color: #e2e8f0; font-size: 14px; overflow-wrap: anywhere; }
.info-item strong.danger { color: #ff4d4f; }
.info-item strong.warning { color: #faad14; }
.info-item strong.pending { color: #faad14; }
.info-item strong.handled { color: #22c55e; }
.info-item strong.status-one { color: #38bdf8; }
.width-range { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 9px; padding-top: 8px; border-top: 1px solid rgba(255,255,255,.06); }
.width-range span { margin-bottom: 3px; font-size: 9px; }
.width-range strong { color: #94a3b8; font-size: 12px; }
.divider { height: 1px; margin: 18px 0; background: rgba(255,255,255,.06); }
.handle-section { margin-top: auto; }
.handle-title { margin-bottom: 10px; color: #475569; font-size: 10px; font-weight: 700; letter-spacing: 1px; }
.handle-actions { display: flex; gap: 9px; }
.handle-btn {
  flex: 1; display: flex; align-items: center; justify-content: center; gap: 7px;
  padding: 10px 16px; cursor: pointer; border: 1px solid; border-radius: 7px;
  font-size: 13px; font-weight: 700; background: transparent; transition: .2s ease;
}
.handle-btn svg { width: 15px; }
.handle-btn.pending { border-color: rgba(250,173,20,.28); background: rgba(250,173,20,.08); }
.handle-btn.handled { border-color: rgba(34,197,94,.28); background: rgba(34,197,94,.08); }
.handle-btn:not(:disabled):hover, .handle-btn.active { border-color: currentColor; box-shadow: 0 0 14px rgba(0,234,255,.15); }
.handle-btn:disabled { cursor: not-allowed; opacity: .55; }
.handle-hint { margin: 9px 0 0; color: #334155; font-size: 10px; }
.robot-modal-fade-enter-active, .robot-modal-fade-leave-active { transition: opacity .2s ease; }
.robot-modal-fade-enter-from, .robot-modal-fade-leave-to { opacity: 0; }

@media (max-width: 760px) {
  .robot-modal-mask { padding: 10px; }
  .modal-body { flex-direction: column; max-height: 80vh; overflow-y: auto; }
  .snapshot-column { width: 100%; border-right: 0; border-bottom: 1px solid rgba(255,255,255,.07); }
  .snapshot-wrap { min-height: 220px; }
  .info-grid { grid-template-columns: 1fr; }
}
</style>
