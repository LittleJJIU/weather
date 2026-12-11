<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { getTrafficDiagnosticFrame } from '../../../api/agent/traffic'
import { diagnosticStages } from '../../../types/trafficDiagnostic'
import type { DiagnosticStage, TrafficDiagnostic } from '../../../types/trafficDiagnostic'

const props = defineProps<{ report: TrafficDiagnostic }>()
const stages: Record<DiagnosticStage, string> = {
  capture: '取流', inference: '推理与跟踪', preview: '预览与叠加', rules: '规则',
  event_store: '事件入库', traffic_stats: '交通统计入库', congestion_sample: '拥堵采样入库',
}
const statuses: Record<string, string> = {
  reading: '持续取帧', opening: '启动中', source_missing: '缺少视频源', open_failed: '打开失败',
  waiting_source: '等待画面', reconnecting: '正在重连', reconnect_failed: '重连失败', rewinding: '文件回放循环',
  ended: '取流结束', ok: '成功', warming: '等待首个结果', error: '推理错误', timeout: '推理超时',
  unavailable: '服务不可用', stale: '已过期', invalid_frame: '输入帧无法解码',
  ai_disabled: 'AI 已关闭', no_classes: '推理类别为空', ready: '叠加处理完成', failed: '处理失败',
  waiting_inference: '等待推理', disabled: '已关闭', waiting_pre_roll: '前置缓存准备中',
  evaluated: '规则已计算', no_lane: '缺少车道区域', written: '已写入', write_failed: '写入失败',
  demo_mode: '模拟模式', no_fresh_observation: '缺少新鲜观测',
}
const sources: Record<string, string> = { rtsp: 'RTSP', file: '文件回放', simulation: '模拟', missing: '缺少来源' }
const severityLabel = { problem: '异常', warning: '待核查', info: '提示', ok: '已观测' }
const format = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric',
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' })
const time = (value?: string) => value ? format.format(new Date(value)) : '暂无'
const label = (value?: string) => value ? statuses[value] ?? value : '暂无观测'
const limited = (counts?: Record<string, number>, total?: number) => counts === undefined ? '暂无'
  : String(props.report.target_class ? counts[props.report.target_class] ?? 0 : total ?? Object.values(counts).reduce((a, b) => a + b, 0))
const photo = ref('')
const photoLoading = ref(false)
const photoError = ref('')
let controller: AbortController | undefined

async function togglePhoto() {
  if (photo.value) {
    URL.revokeObjectURL(photo.value)
    photo.value = ''
    return
  }
  const id = props.report.visual?.preview_id
  if (!id || photoLoading.value) return
  controller = new AbortController()
  const signal = controller.signal
  photoLoading.value = true
  photoError.value = ''
  try {
    const blob = await getTrafficDiagnosticFrame(id, signal)
    if (!signal.aborted && blob.type === 'image/jpeg') photo.value = URL.createObjectURL(blob)
    else if (!signal.aborted) photoError.value = '诊断帧暂时无法读取。'
  } catch (cause) {
    const status = (cause as { response?: { status?: number } })?.response?.status
    if (!signal.aborted) photoError.value = status === 404 ? '诊断帧已过期。重新提问可核对当前画面。' : '暂时无法读取诊断帧，可以重试。'
  } finally {
    if (!signal.aborted) photoLoading.value = false
  }
}

onBeforeUnmount(() => {
  controller?.abort()
  if (photo.value) URL.revokeObjectURL(photo.value)
})
</script>

<template>
  <section class="diagnostic-card" aria-label="链路诊断结果">
    <header>
      <strong>链路诊断</strong>
      <span v-if="report.historical">{{ time(report.start) }} — {{ time(report.end) }}</span>
      <span v-else>{{ time(report.checked_at) }} · 当前观测</span>
    </header>
    <p v-if="report.target_class">目标类别 {{ report.target_class }}</p>
    <p v-if="!report.cameras.length">未找到可查询的摄像头。</p>
    <p v-if="report.omitted_cameras">已展示 {{ report.cameras.length }} / {{ report.camera_count }} 路摄像头。可继续指定其他设备。</p>
    <article v-for="camera in report.cameras" :key="camera.id">
      <h4>{{ camera.name }} <small>{{ camera.id }}</small></h4>
      <ul class="findings" v-if="camera.findings.length">
        <li v-for="finding in camera.findings.slice(0, 4)" :key="finding.stage + finding.code">
          <span class="severity" :data-severity="finding.severity">{{ severityLabel[finding.severity] }}</span>
          <span>{{ stages[finding.stage] }} · {{ finding.message }}</span>
        </li>
      </ul>
      <details>
        <summary>查看链路证据</summary>
        <template v-if="!report.historical">
          <p>设备配置 {{ camera.configured_status || '未知' }} · AI {{ camera.ai_enabled ? '开启' : '关闭' }} ·
            模型 {{ camera.runtime_model || camera.configured_model }}
            <template v-if="camera.source"> · {{ sources[camera.source] ?? camera.source }}</template></p>
          <p v-if="camera.configuration.lane_regions !== undefined">
            车道区域 {{ camera.configuration.lane_regions }} · 规则告警 {{ camera.configuration.rules_enabled ? '开启' : '关闭' }}
            · 前置缓存 {{ camera.configuration.rule_pre_roll_seconds ?? '未知' }} 秒
          </p>
          <p v-if="camera.configuration.target">
            <template v-if="camera.configuration.detector_class_profile_applies">目标推理 {{ camera.configuration.target.inference ? '开启' : '关闭' }} · </template>
            目标可见 {{ camera.configuration.target.visible ? '是' : '否' }} · 参与统计 {{ camera.configuration.target.analytics ? '是' : '否' }}
            <template v-if="camera.configuration.target.threshold !== undefined"> · 配置阈值 {{ camera.configuration.target.threshold }}</template>
            <template v-else-if="camera.configuration.detector_threshold !== undefined"> · 模型通用阈值 {{ camera.configuration.detector_threshold }}</template>
          </p>
          <dl class="observations">
            <div v-for="key in diagnosticStages" :key="key">
              <dt>{{ stages[key] }}</dt>
              <dd>{{ label(camera.stages[key]?.status) }}
                <template v-if="camera.stages[key]?.at"> · {{ time(camera.stages[key]?.at) }}</template>
                <template v-if="camera.stages[key]?.last_ok_at && camera.stages[key]?.last_ok_at !== camera.stages[key]?.at">
                  · 最近成功 {{ time(camera.stages[key]?.last_ok_at) }}
                </template>
              </dd>
            </div>
          </dl>
          <p v-if="camera.stages.inference?.detector_counts">
            推理原帧 #{{ camera.stages.inference.frame_id }} · {{ time(camera.stages.inference.captured_at) }} ·
            服务候选 {{ limited(camera.stages.inference.service_counts, camera.stages.inference.service_counts_total) }}
            · 检出 {{ limited(camera.stages.inference.detector_counts, camera.stages.inference.detector_counts_total) }}
            · 观测轨迹 {{ limited(camera.stages.inference.tracked_counts, camera.stages.inference.tracked_counts_total) }}
          </p>
          <p v-if="camera.stages.preview?.overlay_counts">
            预览帧 #{{ camera.stages.preview.frame_id }} · {{ time(camera.stages.preview.captured_at) }}
            <template v-if="camera.stages.preview.basis_frame_id"> · 基于推理帧 #{{ camera.stages.preview.basis_frame_id }}</template>
            · 叠加框 {{ limited(camera.stages.preview.overlay_counts, camera.stages.preview.overlay_counts_total) }}
            · 显示配置允许 {{ limited(camera.stages.preview.visible_counts, camera.stages.preview.visible_counts_total) }}
          </p>
          <p v-if="camera.scheduler">调度 · 最近 10 秒推理 {{ camera.scheduler.actual_fps ?? '暂无' }} FPS · 分配
            {{ camera.scheduler.target_fps ?? '暂无' }} FPS · 结果延迟 {{ camera.scheduler.latency_ms ?? '暂无' }} ms
            · 累计过期帧 {{ camera.scheduler.expired_frames ?? '暂无' }}</p>
          <p v-if="camera.websocket.sent">WebSocket 最近发送帧 #{{ camera.websocket.sent.frame_id }} ·
            {{ time(camera.websocket.sent.at) }} · 服务端发送记录。</p>
          <p v-if="camera.browser">此浏览器上次在{{ camera.browser.view === 'dashboard' ? '监控大屏' : '单路监控' }}观测
            #{{ camera.browser.frame_id }} · {{ time(camera.browser.observed_at) }} ·
            {{ camera.browser.enabled ? `绘制 ${limited(camera.browser.counts)} 个框` : '画框开关关闭' }}
            <template v-if="camera.browser.same_preview"> · 与本次服务端预览同帧</template>
          </p>
        </template>
        <p v-if="camera.findings.length > 4" class="extra-findings">
          <span v-for="finding in camera.findings.slice(4)" :key="finding.stage + finding.code">{{ stages[finding.stage] }} · {{ finding.message }}</span>
        </p>
        <template v-if="Object.keys(camera.persisted).length">
          <p>库内记录 · {{ time(report.start) }} — {{ time(report.end) }}</p>
          <dl class="observations">
            <div v-for="key in (['event_store', 'traffic_stats', 'congestion_sample'] as const)" :key="key">
              <dt>{{ stages[key] }}</dt>
              <dd>{{ camera.persisted[key]?.status === 'ok' ? `${camera.persisted[key]?.count ?? 0} 条` : '暂不可查' }}
                <template v-if="camera.persisted[key]?.latest_at"> · 最近 {{ time(camera.persisted[key]?.latest_at) }}</template>
              </dd>
            </div>
          </dl>
        </template>
        <p v-if="camera.timeline_start">状态变化覆盖起点 {{ time(camera.timeline_start) }}
          <template v-if="camera.omitted_transitions"> · 另有 {{ camera.omitted_transitions }} 项较早变化</template>
        </p>
        <ul v-if="camera.timeline.length || camera.timeline_start">
          <li v-for="(change, index) in camera.timeline" :key="index">{{ time(change.at) }} · {{ stages[change.stage] }} · {{ label(change.status) }}</li>
          <li v-if="!camera.timeline.length">覆盖范围内没有记录到状态变化。</li>
        </ul>
        <p v-else-if="report.historical">该历史时段无保留的运行状态覆盖。</p>
      </details>
    </article>
    <div v-if="report.visual" class="evidence">
      <p>{{ report.visual.device_id }} · {{ report.visual.kind === 'matched' ? '推理原帧' : '预览原帧' }}
        #{{ report.visual.frame_id }} · {{ time(report.visual.captured_at) }}</p>
      <p v-if="report.visual_status === 'gateway_unavailable'">本轮模型未能读取画面，可手动查看证据帧。</p>
      <button v-if="report.visual.preview_id" type="button" :disabled="photoLoading" @click="togglePhoto">
        {{ photoLoading ? '读取中…' : photo ? '收起原始帧' : '查看原始帧' }}
      </button>
      <p v-if="photoError" role="status">{{ photoError }}</p>
      <img v-if="photo" :src="photo" :alt="`摄像头 ${report.visual.device_id} 的原始诊断帧 ${report.visual.frame_id}`">
    </div>
    <p v-else-if="report.visual_status === 'unavailable'">本轮没有取得满足时效要求的诊断帧。</p>
    <p v-else-if="report.visual_status === 'limit'">本轮画面额度已用完。</p>
  </section>
</template>

<style scoped>
.diagnostic-card { overflow-wrap: anywhere; margin-block: 10px 2px; padding: 12px 14px;
  border: 1px solid var(--meta-border); border-radius: 9px; background: var(--meta-bg-panel, transparent); }
header { display: flex; align-items: baseline; gap: 8px 16px; flex-wrap: wrap; }
header span, small { font-size: .85em; opacity: .8; }
article { border-top: 1px solid var(--meta-border); margin-top: 10px; padding-top: 10px; }
h4, p { margin: 0 0 6px; }
small { font-weight: normal; margin-left: .3em; }
.findings { list-style: none; padding: 0; margin: 6px 0; }
.findings li { display: flex; align-items: baseline; gap: 8px; margin: 4px 0; }
.severity { flex: none; font-size: .8em; border: 1px solid currentColor; padding: 0 4px; border-radius: 4px; }
.severity[data-severity="problem"], .severity[data-severity="warning"] { font-weight: 700; }
summary { cursor: pointer; margin: 5px 0; font-weight: 600; }
.observations { margin: 8px 0; display: grid; gap: 4px; }
.observations div { display: grid; grid-template-columns: minmax(6rem, auto) 1fr; gap: 8px; }
dd { margin: 0; }
.extra-findings span { display: block; }
.evidence { margin-top: 12px; }
.evidence button { color: inherit; background: transparent; border: 1px solid var(--meta-border);
  border-radius: 5px; padding: 4px 10px; cursor: pointer; }
.evidence img { display: block; margin-top: 8px; max-width: 100%; border-radius: 6px; }
</style>
