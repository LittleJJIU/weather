<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { SimulationPlayback } from '../../../types/eventSimulation'
import { distances, traveledDistance, type VehiclePose } from './kinematics'

const props = defineProps<{ data: SimulationPlayback; poses: VehiclePose[]; time: number; selected: string; compare: string }>()
const emit = defineEmits<{ (event: 'select', id: string): void; (event: 'compare', id: string): void; (event: 'neighbor', id: string): void }>()
const metricTab = ref<'speed' | 'distance'>('speed')
const vehicle = computed(() => props.data.vehicles.find(v => v.id === props.selected))
const pose = computed(() => props.poses.find(p => p.vehicle.id === props.selected))
const comparison = computed(() => {
  if (!pose.value) return null
  const candidates = props.poses.filter(p => p.vehicle.id !== props.selected && (props.compare === 'nearest' || props.compare === p.vehicle.id))
    .map(other => ({ other, ...distances(pose.value!, other) }))
  return candidates.sort((a, b) => a.clearance - b.clearance || a.center - b.center)[0] || null
})
const visible = (id: string) => props.poses.some(p => p.vehicle.id === id)
const value = (number: number | null | undefined, digits = 1) => number == null ? '—' : number.toFixed(digits)
const mileage = computed(() => vehicle.value ? traveledDistance(vehicle.value, props.data.times, props.time) : null)
const chartMaximum = computed(() => Math.max(20, ...(vehicle.value?.samples.map(s => (s?.[3] ?? 0) * 3.6) || [])))
const speedPath = computed(() => {
  let path = '', drawing = false
  vehicle.value?.samples.forEach((sample, i) => {
    if (!sample || sample[3] === null) { drawing = false; return }
    const x = props.data.times[i] / props.data.duration_seconds * 260
    const y = 54 - sample[3] * 3.6 / chartMaximum.value * 48
    path += `${drawing ? 'L' : 'M'}${x.toFixed(2)},${y.toFixed(2)} `; drawing = true
  })
  return path
})
// Expose the actual comparison ID to the viewport's measuring line.
watch(() => comparison.value?.other.vehicle.id || '', id => emit('neighbor', id), { immediate: true })
</script>

<template>
  <section class="metrics-panel">
    <header><h3>车辆分析</h3><span class="estimate-tag">视频估计</span></header>
    <label class="field-label" for="analysis-vehicle">分析车辆</label>
    <select id="analysis-vehicle" :value="selected" @change="emit('select', ($event.target as HTMLSelectElement).value)">
      <option v-for="item in data.vehicles" :key="item.id" :value="item.id">#{{ item.id }}{{ item.is_event_target ? ' · 事件目标' : '' }}{{ visible(item.id) ? '' : ' · 当前未显示' }}</option>
    </select>
    <nav class="metric-tabs" aria-label="车辆分析内容"><button :aria-pressed="metricTab === 'speed'" @click="metricTab = 'speed'">速度与轨迹</button><button :aria-pressed="metricTab === 'distance'" @click="metricTab = 'distance'">车辆间距</button></nav>
    <div v-show="metricTab === 'speed'" class="metric-body">
    <div class="speed-value"><strong>{{ value(pose?.speed == null ? null : pose.speed * 3.6) }}</strong><span>km/h<small>当前估计速度</small></span></div>
    <div v-if="!pose" class="missing-state">当前时刻无有效轨迹状态</div>
    <div class="speed-chart" aria-label="所选车辆的估计速度变化曲线">
      <span>{{ Math.ceil(chartMaximum) }} km/h</span>
      <svg viewBox="0 0 260 64" role="img" aria-label="速度随录像时间变化"><path d="M0 54H260M0 28H260" class="chart-grid"/><path :d="speedPath" class="speed-line"/><path :d="`M${time / data.duration_seconds * 260},0V62`" class="cursor"/></svg>
      <div class="chart-scale"><span>0 s</span><span>{{ data.duration_seconds.toFixed(1) }} s</span></div>
    </div>
    <div class="small-metrics"><div><span>已观测行程</span><strong>{{ value(mileage) }} <small>m</small></strong></div><div><span>车长 × 车宽</span><strong>{{ value(vehicle?.dimensions_m.length) }} × {{ value(vehicle?.dimensions_m.width) }} <small>m</small></strong></div></div>
    </div>
    <div v-show="metricTab === 'distance'" class="distance-section metric-body">
      <label class="field-label" for="comparison-vehicle">对照车辆</label>
      <select id="comparison-vehicle" :value="compare" @change="emit('compare', ($event.target as HTMLSelectElement).value)">
        <option value="nearest">自动选择最近车辆</option>
        <option v-for="item in data.vehicles.filter(v => v.id !== selected)" :key="item.id" :value="item.id">#{{ item.id }}{{ visible(item.id) ? '' : ' · 当前未显示' }}</option>
      </select>
      <p class="pair-label">{{ comparison ? `#${selected} ↔ #${comparison.other.vehicle.id} · 虚线表示中心距` : '当前无可用车辆对' }}</p>
      <div class="distance-grid"><div><span>包络净距</span><strong>{{ value(comparison?.clearance) }}<small> m</small></strong></div><div><span>中心距离</span><strong>{{ value(comparison?.center) }}<small> m</small></strong></div></div>
      <p v-if="comparison?.overlapping" class="overlap-note">估计包络接触或重叠</p>
    </div>
  </section>
</template>

<style scoped>
.metrics-panel { padding:16px 18px; }
header { display:flex; align-items:center; justify-content:space-between; margin-bottom:14px; }
h3 { font-size:13px; font-weight:600; margin:0; color:var(--sf-text); }
.estimate-tag { border:1px solid #997d4255; color:var(--sf-warning); background:#bf93350d; padding:3px 7px; border-radius:4px; font-size:10px; }
.field-label { display:block; font-size:11px; color:var(--sf-muted); margin:0 0 7px; }
select { width:100%; background:var(--sf-input); color:var(--sf-text); border:1px solid var(--sf-border); border-radius:6px; padding:9px 10px; font-size:12px; min-width:0; }
.speed-value { display:flex; gap:12px; align-items:center; margin:17px 0 10px; }
.speed-value strong { font-family:Consolas,monospace; font-size:38px; letter-spacing:-2px; color:var(--sf-accent); font-weight:500; line-height:1; }
.speed-value>span { font-size:12px; color:var(--sf-text); }
.speed-value small { display:block; font-size:10px; color:var(--sf-muted); margin-top:5px; }
.speed-chart { margin-top:16px; }
.speed-chart>span { font-size:9px; color:var(--sf-dim); }
svg { display:block; width:100%; height:64px; overflow:visible; }
.chart-grid { fill:none; stroke:var(--sf-border); stroke-width:.6; stroke-dasharray:2 3; }
.speed-line { fill:none; stroke:var(--sf-accent); stroke-width:1.8; }
.cursor { stroke:var(--sf-text); opacity:.6; stroke-width:.8; }
.chart-scale { display:flex; justify-content:space-between; font-size:9px; color:var(--sf-muted); }
.small-metrics { display:grid; grid-template-columns:1fr 1.25fr; gap:10px; margin-top:14px; }
.small-metrics span,.distance-grid span { display:block; font-size:10px; color:var(--sf-muted); margin-bottom:7px; }
.small-metrics strong { font-size:13px; font-weight:500; font-variant-numeric:tabular-nums; }
strong small { font-size:10px; font-weight:400; color:var(--sf-muted); }
.metric-body { min-height:202px; }
.distance-section { padding-top:14px; box-sizing:border-box; }
.metric-tabs { display:flex; gap:14px; border-bottom:1px solid var(--sf-border); margin-top:14px; }
.metric-tabs button { cursor:pointer; background:transparent; border:0; border-bottom:2px solid transparent; color:var(--sf-muted); font-size:11px; padding:9px 1px; }
.metric-tabs button[aria-pressed=true] { color:var(--sf-accent-soft); border-bottom-color:var(--sf-accent); }
.pair-label { font-size:11px; color:var(--sf-muted); margin:14px 0; }
.distance-grid { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
.distance-grid strong { font-family:Consolas,monospace; font-size:25px; color:var(--sf-warning); font-weight:400; }
.distance-grid>div:last-child strong { color:var(--sf-text); }
.overlap-note,.missing-state { font-size:11px; color:var(--sf-warning); margin:10px 0; }
</style>
