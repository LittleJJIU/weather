<script setup lang="ts">
import { computed } from 'vue'
import type { SituationBucket, SituationWindow, TrafficSituation } from '../../../types/trafficSituation'

const props = defineProps<{ situation: TrafficSituation }>()
const emit = defineEmits<{ (event: 'review', eventId: number): void }>()
const windows = computed(() => props.situation.comparison
  ? [props.situation.primary, props.situation.comparison] : [props.situation.primary])
const dates = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
})
const score = (value: number | null) => value == null ? '无采样' : value.toFixed(2)
const stamp = (value: string | number) => dates.format(new Date(value))
const percent = (value: number) => `${(value * 100).toFixed(1)}%`

function bucketLabel(window: SituationWindow, bucket: SituationBucket) {
  const start = Date.parse(window.start) + bucket.offsetMinutes * 60000
  const end = start + bucket.durationMinutes * 60000
  return `${stamp(start)} 至 ${stamp(end)}，评分 ${score(bucket.meanScore)}，有采样 ${bucket.sampledMinutes}/${bucket.durationMinutes} 分钟`
}
</script>

<template>
  <section class="situation-card" aria-label="拥堵态势结果">
    <div class="situation-windows">
      <section v-for="(window, index) in windows" :key="index" class="situation-window">
        <h3>{{ window.device.name }}<small v-if="windows.length > 1">{{ index ? '对比时段' : '主时段' }}</small></h3>
        <p class="situation-range">{{ stamp(window.start) }} 至 {{ stamp(window.end) }}（北京时间）</p>
        <dl class="situation-metrics">
          <div><dt>采样平均评分</dt><dd>{{ score(window.meanScore) }}<small v-if="window.meanScore !== null"> / 10</small></dd></div>
          <div><dt>采样覆盖</dt><dd>{{ window.sampledMinutes }} / {{ window.expectedMinutes }} 分钟</dd></div>
          <div><dt>已记录拥堵告警</dt><dd>{{ window.alertCount }} 条</dd></div>
        </dl>
        <div v-if="window.sampledMinutes" class="situation-trend">
          <span>拥堵评分趋势 · 0–10 分</span>
          <div class="trend-bars" aria-label="按时段显示评分及缺口">
            <span v-for="bucket in window.buckets" :key="bucket.offsetMinutes" class="trend-column"
              :class="{ missing: bucket.meanScore == null }" tabindex="0" :title="bucketLabel(window, bucket)"
              :aria-label="bucketLabel(window, bucket)">
              <i v-if="bucket.meanScore != null" :style="{ height: Math.max(4, bucket.meanScore * 10) + '%' }" />
            </span>
          </div>
          <small>末次采样 {{ stamp(window.latestSampleAt || window.start) }} · 虚线表示该时段无采样</small>
        </div>
        <details v-if="window.alerts.length" class="situation-alerts">
          <summary>最近 {{ window.alerts.length }} 条告警证据</summary>
          <ul>
            <li v-for="alert in window.alerts" :key="alert.id">
              <button v-if="alert.hasEvidence" type="button" @click="emit('review', alert.id)">复核 #{{ alert.id }}</button>
              <span v-else>事件 #{{ alert.id }}</span>
              {{ stamp(alert.timestamp) }} · 占用 {{ percent(alert.occupancy) }} · 低速 {{ percent(alert.slowRatio) }}
            </li>
          </ul>
        </details>
      </section>
    </div>
    <p v-if="situation.scoreComparison?.difference != null" class="situation-comparison">
      已匹配 {{ situation.scoreComparison.matchedMinutes }} 分钟，主时段平均评分
      {{ score(situation.scoreComparison.primaryMean) }}，对比时段
      {{ score(situation.scoreComparison.comparisonMean) }}，差值
      {{ situation.scoreComparison.difference > 0 ? '+' : '' }}{{ situation.scoreComparison.difference.toFixed(2) }} 分。
    </p>
    <ul class="situation-notes"><li v-for="note in situation.notes" :key="note">{{ note }}</li></ul>
  </section>
</template>

<style scoped>
.situation-card { margin-top: 12px; border: 1px solid var(--meta-border); border-radius: 9px; padding: 12px; }
.situation-windows { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr)); gap: 16px; }
.situation-window { min-width: 0; }
h3 { display: flex; align-items: baseline; gap: 8px; margin: 0; font-size: 14px; }
small, .situation-range, dt, .situation-notes { color: var(--meta-text-sub); font-size: 12px; }
.situation-range { margin: 5px 0; line-height: 1.6; }
.situation-metrics { display: flex; flex-wrap: wrap; gap: 8px 16px; margin: 10px 0; }
dd { margin: 3px 0 0; font-size: 14px; font-variant-numeric: tabular-nums; }
.situation-trend { margin: 8px 0; font-size: 12px; }
.trend-bars { display: flex; align-items: stretch; gap: 3px; height: 42px; margin: 4px 0; border-bottom: 1px solid var(--meta-border); }
.trend-column { display: flex; flex: 1 1 0; align-items: end; min-width: 2px; }
.trend-column.missing { border-bottom: 2px dashed var(--meta-text-sub); }
.trend-column i { width: 100%; background: var(--meta-primary); border-radius: 2px 2px 0 0; }
.situation-alerts { font-size: 12px; margin-top: 8px; }
.situation-alerts ul, .situation-notes { padding-left: 1.3em; line-height: 1.6; }
.situation-alerts button { background: transparent; border: 0; padding: 0; color: var(--meta-primary); font: inherit; cursor: pointer; }
.situation-comparison { margin: 12px 0 8px; font-size: 13px; }
.situation-notes { margin-bottom: 0; }
</style>
