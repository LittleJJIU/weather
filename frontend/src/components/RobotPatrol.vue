<template>
  <div class="robot-patrol-page">
    <div class="patrol-layout">
      <aside class="side-column left-column">
        <section class="glass-panel overview-panel">
          <div class="panel-header">
            <span class="header-icon"><component :is="IconMap.DataAnalysis" /></span>
            裂缝概况
            <span v-if="overviewLoading" class="header-state">LOADING</span>
          </div>
          <div class="grain-switch" aria-label="裂缝统计周期">
            <button
              v-for="grain in grainOptions"
              :key="grain.value"
              type="button"
              :class="{ active: selectedGrain === grain.value }"
              @click="selectGrain(grain.value)"
            >{{ grain.label }}</button>
          </div>
          <div class="stats-grid">
            <div v-for="item in statItems" :key="item.label" class="stat-card" :class="item.tone">
              <component :is="IconMap[item.icon]" class="stat-icon" />
              <strong>{{ item.value }}</strong>
              <span>{{ item.label }}</span>
            </div>
          </div>
          <div v-if="overviewError" class="inline-warning" @click="loadOverview">
            <component :is="IconMap.Warning" /> 部分统计加载失败，点击重试
          </div>
        </section>

        <section class="glass-panel flexible trend-panel">
          <div class="panel-header">
            <span class="header-icon"><component :is="IconMap.TrendCharts" /></span>
            裂缝数量曲线
            <button class="header-button" type="button" title="刷新趋势" @click="loadTrend">
              <component :is="IconMap.Refresh" />
            </button>
          </div>
          <div class="panel-content chart-content">
            <div v-if="trendLoading" class="state-view"><span class="loading-ring"></span>正在获取最近 7 天数据</div>
            <div v-else-if="trendError" class="state-view error-state">
              <component :is="IconMap.Warning" />
              <span>{{ trendError }}</span>
              <button type="button" @click="loadTrend">重新加载</button>
            </div>
            <div v-show="!trendLoading && !trendError" ref="trendChartRef" class="trend-chart"></div>
          </div>
        </section>

        <section class="glass-panel flexible device-panel" :class="{ 'upload-analysis-active': analysisMode === 'upload' }">
          <div class="panel-header">
            <span class="header-icon"><component :is="IconMap.Cpu" /></span>
            机器狗
            <span class="online-count">{{ onlineRobotCount }} / {{ robots.length }}</span>
          </div>
          <div v-if="robots.length" class="robot-list">
            <div
              v-for="robot in robots"
              :key="robot.id"
              class="robot-list-item"
              :class="{ selected: robot.id === selectedRobotId }"
              role="button"
              tabindex="0"
              @click="selectRobot(robot)"
              @keydown.enter.prevent="selectRobot(robot)"
              @keydown.space.prevent="selectRobot(robot)"
            >
              <span class="robot-symbol"><component :is="IconMap.VideoCamera" /></span>
              <span class="robot-copy">
                <strong>{{ robot.name }}</strong>
                <small>摄像头 {{ cameraCounts[String(robot.id)]?.online ?? '—' }} / {{ cameraCounts[String(robot.id)]?.total ?? '—' }} 在线</small>
                <small>{{ robot.location || '巡检位置待同步' }}</small>
              </span>
              <button class="connect-robot-button" type="button" @click.stop="selectRobot(robot)">连接画面</button>
              <button class="connect-robot-button" type="button" @click.stop="openRouteDialog(robot)">路线</button>
              <span class="status-dot" :class="robot.status"></span>
            </div>
          </div>
          <div v-else class="state-view" @click="loadRobots">{{ robotsError || '暂无机器狗设备' }}</div>
          <div v-if="robots.length && robotsError" class="inline-warning" @click="loadRobots">{{ robotsError }}</div>
        </section>
      </aside>

      <RobotVisionPanel
        v-model:mode="analysisMode"
        :selected-robot="selectedRobot"
        :connect-nonce="robotConnectNonce"
        @alarm-synced="handleUploadedAlarmSynced"
        @cameras-state="updateCameraCounts"
      />

      <aside class="side-column right-column">
        <section class="glass-panel alert-panel">
          <div class="panel-header">
            <span class="header-icon"><component :is="IconMap.Warning" /></span>
            近期裂缝概览
            <span v-if="(pendingCount ?? 0) > 0" class="alert-count">{{ pendingCount }}</span>
            <button class="header-button" type="button" title="刷新告警" @click="loadAlarms()">
              <component :is="IconMap.Refresh" />
            </button>
          </div>

          <div v-if="alarmsLoading" class="state-view fill-state"><span class="loading-ring"></span>正在加载裂缝告警</div>
          <div v-else-if="alarmsError" class="state-view fill-state error-state">
            <component :is="IconMap.Warning" />
            <span>{{ alarmsError }}</span>
            <button type="button" @click="loadAlarms()">重新加载</button>
          </div>
          <div v-else-if="!alarms.length" class="state-view fill-state">
            <component :is="IconMap.CircleCheck" class="large-state-icon success" />
            <span>暂无裂缝告警</span>
          </div>
          <div v-else class="alert-list">
            <button
              v-for="alarm in alarms"
              :key="alarm.id"
              type="button"
              class="alert-card"
              :class="[alarmSeverity(alarm), alarmStatusClass(alarm.handle)]"
              @click="openAlarm(alarm)"
            >
              <span class="alert-thumbnail">
                <component :is="isRobotAlarmVideo(alarm) ? IconMap.VideoPlay : IconMap.Picture" />
                <img
                  v-if="alarm.picSrc && !isRobotAlarmVideo(alarm)"
                  :src="getRobotAlarmImageUrl(alarm.picSrc)"
                  :alt="alarm.type"
                  loading="lazy"
                  @error="hideBrokenImage"
                />
              </span>
              <span class="alert-copy">
                <strong>{{ alarm.type || '裂缝告警' }}</strong>
                <small class="alarm-time">{{ alarm.createTime || '—' }}</small>
                <small><component :is="IconMap.Location" /> {{ formatAlarmLocation(alarm) }}</small>
              </span>
              <span class="alarm-status" :class="alarmStatusClass(alarm.handle)">{{ alarmStatusText(alarm.handle) }}</span>
            </button>
          </div>
        </section>
      </aside>
    </div>

    <RobotAlertDetail
      v-if="selectedAlarm"
      :alarm="selectedAlarm"
      :robot-name="selectedRobot?.name"
      :updating="alarmUpdating"
      @close="selectedAlarm = null"
      @change-handle="changeAlarmHandle"
    />
    <RobotRouteDialog
      v-if="routeDialogRobot"
      :robot="routeDialogRobot"
      @close="routeDialogRobot = null"
      @dispatched="handleRouteDispatched"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { useRobotUploadAnalysisStore } from '../store/robotUploadAnalysis'
import * as echarts from 'echarts'
import * as Icons from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import RobotAlertDetail from './robot-patrol/RobotAlertDetail.vue'
import RobotRouteDialog from './robot-patrol/RobotRouteDialog.vue'
import RobotVisionPanel from './robot-patrol/RobotVisionPanel.vue'
import {
  getCenterCrackNum,
  getCrackCountDetails,
  getCrackTrend,
  getRobotAlarmImageUrl,
  formatAlarmLocation,
  isRobotAlarmVideo,
  getRobotAlarms,
  getRobots,
  type CameraSource,
  updateRobotAlarmHandle,
  type CrackCountDetail,
  type RobotAlarm,
  type RobotDevice,
} from '../api/robotPatrol'

const IconMap = Icons as any

const robots = ref<RobotDevice[]>([])
const robotsError = ref('')
const loadRobots = async () => {
  try {
    robots.value = await getRobots()
    robotsError.value = ''
    if (!robots.value.some(robot => robot.id === selectedRobotId.value)) selectedRobotId.value = robots.value[0]?.id ?? ''
  } catch { robotsError.value = '设备服务未就绪或未登录，点击重试' }
}
const cameraCounts = ref<Record<string, { online: number; total: number }>>({})
const updateCameraCounts = (robotId: string, cameras: CameraSource[]) => {
  cameraCounts.value = { ...cameraCounts.value, [robotId]: { online: cameras.filter(c => c.status === 'online').length, total: cameras.length } }
}
const selectedRobotId = ref<RobotDevice['id']>(robots.value[0]?.id ?? '')
const selectedRobot = computed(() => robots.value.find(robot => robot.id === selectedRobotId.value) || null)
const onlineRobotCount = computed(() => robots.value.filter(robot => robot.status === 'online').length)
const routeDialogRobot = ref<RobotDevice | null>(null)
const robotConnectNonce = ref(0)
const { analysisMode } = storeToRefs(useRobotUploadAnalysisStore())

const selectRobot = (robot: RobotDevice) => {
  selectedRobotId.value = robot.id
  robotConnectNonce.value += 1
  ElMessage.success(`已连接 ${robot.name}，请看中间预览；真机在前方相机`)
}
const openRouteDialog = (robot: RobotDevice) => {
  routeDialogRobot.value = robot
}
const handleRouteDispatched = () => {
  if (routeDialogRobot.value) selectRobot(routeDialogRobot.value)
}

const overviewLoading = ref(true)
const overviewError = ref(false)
const totalCracks = ref<number | null>(null)
const pendingCount = ref<number | null>(null)
const countDetails = ref<CrackCountDetail[]>([])

type Grain = 'today' | 'week' | 'month'
type CountField = 'todayNum' | 'weekNum' | 'monthNum'

const grainOptions: Array<{ value: Grain; label: string; metricLabel: string; field: CountField }> = [
  { value: 'today', label: '今日', metricLabel: '今日裂缝', field: 'todayNum' },
  { value: 'week', label: '本周', metricLabel: '本周裂缝', field: 'weekNum' },
  { value: 'month', label: '本月', metricLabel: '本月裂缝', field: 'monthNum' },
]
const selectedGrain = ref<Grain>('today')
const pendingByGrain = ref<Partial<Record<Grain, number>>>({})
const periodPendingLoading = ref(false)
const activeGrain = computed(() => grainOptions.find(item => item.value === selectedGrain.value) || grainOptions[0])

const countForType = (type: string) => {
  const detail = countDetails.value.find(item => item.eventName === type)
  return detail ? Number(detail[activeGrain.value.field] || 0) : 0
}
const periodCracks = computed<number | null>(() => countDetails.value.length
  ? countForType('普通裂缝') + countForType('危险裂缝')
  : null)
const periodDangerous = computed<number | null>(() => countDetails.value.length ? countForType('危险裂缝') : null)
const periodPending = computed(() => periodPendingLoading.value ? null : pendingByGrain.value[selectedGrain.value] ?? null)

const displayMetric = (value: number | null) => value == null ? '--' : value.toLocaleString('zh-CN')
const statItems = computed(() => [
  { label: activeGrain.value.metricLabel, value: displayMetric(periodCracks.value), icon: 'DataLine', tone: 'cyan' },
  { label: '裂缝总数', value: displayMetric(totalCracks.value), icon: 'Histogram', tone: 'purple' },
  { label: '待处理告警', value: displayMetric(periodPending.value), icon: 'Bell', tone: 'orange' },
  { label: '危险裂缝', value: displayMetric(periodDangerous.value), icon: 'Warning', tone: 'red' },
])

const formatDateTime = (date: Date) => {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

const getGrainRange = (grain: Grain) => {
  const now = new Date()
  const start = new Date(now)
  start.setHours(0, 0, 0, 0)
  if (grain === 'week') {
    const mondayOffset = (start.getDay() + 6) % 7
    start.setDate(start.getDate() - mondayOffset)
  } else if (grain === 'month') {
    start.setDate(1)
  }
  return { startTime: formatDateTime(start), endTime: formatDateTime(now) }
}

const loadPeriodPending = async (grain: Grain, silent = false) => {
  if (!silent && grain === selectedGrain.value) periodPendingLoading.value = true
  try {
    const page = await getRobotAlarms({ page: 1, size: 1, handle: 0, ...getGrainRange(grain) })
    pendingByGrain.value = { ...pendingByGrain.value, [grain]: Number(page.total ?? 0) }
  } catch (error) {
    console.error(`[RobotPatrol] Failed to load ${grain} pending count:`, error)
    if (!silent) overviewError.value = true
  } finally {
    if (grain === selectedGrain.value) periodPendingLoading.value = false
  }
}

const selectGrain = (grain: Grain) => {
  selectedGrain.value = grain
  if (pendingByGrain.value[grain] == null) void loadPeriodPending(grain)
}

const loadOverview = async () => {
  overviewLoading.value = true
  overviewError.value = false

  const [centerResult, detailResult, pendingResult, periodPendingResult] = await Promise.allSettled([
    getCenterCrackNum(),
    getCrackCountDetails(),
    getRobotAlarms({ page: 1, size: 1, handle: 0 }),
    getRobotAlarms({ page: 1, size: 1, handle: 0, ...getGrainRange(selectedGrain.value) }),
  ])

  if (centerResult.status === 'fulfilled') {
    totalCracks.value = Number(centerResult.value[1] ?? 0)
  }
  if (detailResult.status === 'fulfilled') {
    countDetails.value = detailResult.value
  }
  if (pendingResult.status === 'fulfilled') {
    pendingCount.value = Number(pendingResult.value.total ?? 0)
  }
  if (periodPendingResult.status === 'fulfilled') {
    pendingByGrain.value = {
      ...pendingByGrain.value,
      [selectedGrain.value]: Number(periodPendingResult.value.total ?? 0),
    }
  }

  overviewError.value = [centerResult, detailResult, pendingResult, periodPendingResult].some(result => result.status === 'rejected')
  overviewLoading.value = false
}

const trendChartRef = ref<HTMLDivElement | null>(null)
const trendLoading = ref(true)
const trendError = ref('')
const trendData = ref<number[]>([])
let trendChart: echarts.ECharts | null = null
let chartResizeObserver: ResizeObserver | null = null

const lastSevenDays = () => {
  const labels: string[] = []
  const today = new Date()
  for (let offset = 6; offset >= 0; offset -= 1) {
    const date = new Date(today)
    date.setDate(today.getDate() - offset)
    labels.push(`${date.getMonth() + 1}/${date.getDate()}`)
  }
  return labels
}

const normalizedTrend = (values: number[]) => {
  const recent = values.slice(-7).map(value => Number(value) || 0)
  return [...Array(Math.max(0, 7 - recent.length)).fill(0), ...recent]
}

const renderTrendChart = async () => {
  await nextTick()
  if (!trendChartRef.value) return
  if (!trendChart) trendChart = echarts.init(trendChartRef.value)
  trendChart.setOption({
    animationDuration: 700,
    grid: { top: 28, right: 18, bottom: 28, left: 38 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(4, 20, 40, .94)',
      borderColor: 'rgba(0,234,255,.45)',
      textStyle: { color: '#d9f7ff', fontSize: 11 },
    },
    xAxis: {
      type: 'category', boundaryGap: false, data: lastSevenDays(),
      axisLine: { lineStyle: { color: 'rgba(0,234,255,.22)' } },
      axisTick: { show: false }, axisLabel: { color: '#77a9c3', fontSize: 10 },
    },
    yAxis: {
      type: 'value', minInterval: 1,
      axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: '#77a9c3', fontSize: 10 },
      splitLine: { lineStyle: { color: 'rgba(0,180,255,.09)', type: 'dashed' } },
    },
    series: [{
      name: '裂缝数量', type: 'line', smooth: true, data: normalizedTrend(trendData.value),
      symbol: 'circle', symbolSize: 6,
      lineStyle: { width: 2, color: '#00eaff', shadowColor: 'rgba(0,234,255,.55)', shadowBlur: 8 },
      itemStyle: { color: '#e8feff', borderColor: '#00eaff', borderWidth: 2 },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: 'rgba(0,234,255,.42)' },
          { offset: 1, color: 'rgba(0,128,255,.02)' },
        ]),
      },
    }],
  }, true)
}

const loadTrend = async () => {
  trendLoading.value = true
  trendError.value = ''
  try {
    trendData.value = await getCrackTrend()
  } catch (error) {
    console.error('[RobotPatrol] Failed to load crack trend:', error)
    trendError.value = '裂缝趋势加载失败'
  } finally {
    trendLoading.value = false
  }
  if (!trendError.value) await renderTrendChart()
}

const alarms = ref<RobotAlarm[]>([])
const alarmsLoading = ref(true)
const alarmsError = ref('')
const selectedAlarm = ref<RobotAlarm | null>(null)
const alarmUpdating = ref(false)

const loadAlarms = async (silent = false) => {
  if (!silent) {
    alarmsLoading.value = true
    alarmsError.value = ''
  }
  try {
    const page = await getRobotAlarms({ page: 1, size: 15 })
    alarms.value = page.records || []
    alarmsError.value = ''
  } catch (error) {
    console.error('[RobotPatrol] Failed to load alarms:', error)
    if (!silent) alarmsError.value = '实时告警加载失败'
  } finally {
    if (!silent) alarmsLoading.value = false
  }
}

const handleUploadedAlarmSynced = () => {
  void Promise.all([
    loadAlarms(true),
    loadOverview(),
    loadTrend(),
  ])
}

const refreshPendingCount = async () => {
  try {
    const [page] = await Promise.all([
      getRobotAlarms({ page: 1, size: 1, handle: 0 }),
      loadPeriodPending(selectedGrain.value, true),
    ])
    pendingCount.value = Number(page.total ?? 0)
  } catch (error) {
    console.error('[RobotPatrol] Failed to refresh pending count:', error)
  }
}

const alarmSeverity = (alarm: RobotAlarm) => alarm.type?.includes('危险') ? 'danger' : 'warning'
const alarmStatusClass = (handle: number) => handle === 2 ? 'handled' : handle === 1 ? 'false-alarm' : 'pending'
const alarmStatusText = (handle: number) => handle === 2 ? '已处理' : handle === 1 ? '误报' : '待处理'
const openAlarm = (alarm: RobotAlarm) => {
  selectedAlarm.value = { ...alarm }
}

const changeAlarmHandle = async (handle: 0 | 2) => {
  if (!selectedAlarm.value || alarmUpdating.value) return
  alarmUpdating.value = true
  const id = selectedAlarm.value.id
  try {
    await updateRobotAlarmHandle(id, handle)
    alarms.value = alarms.value.map(alarm => alarm.id === id ? { ...alarm, handle } : alarm)
    selectedAlarm.value = { ...selectedAlarm.value, handle }
    await refreshPendingCount()
    ElMessage.success('告警处理状态已更新')
  } catch (error) {
    console.error('[RobotPatrol] Failed to update alarm:', error)
    ElMessage.error('处理状态更新失败，请检查机器狗后端')
  } finally {
    alarmUpdating.value = false
  }
}

const hideBrokenImage = (event: Event) => {
  const image = event.currentTarget as HTMLImageElement
  image.style.display = 'none'
}

let alarmRefreshTimer: ReturnType<typeof setInterval> | null = null

onMounted(() => {
  void loadRobots()
  void loadOverview()
  void loadTrend()
  void loadAlarms()
  alarmRefreshTimer = setInterval(() => {
    void loadAlarms(true)
    void refreshPendingCount()
  }, 30000)

  if (trendChartRef.value) {
    chartResizeObserver = new ResizeObserver(() => trendChart?.resize())
    chartResizeObserver.observe(trendChartRef.value)
  }
})

onUnmounted(() => {
  if (alarmRefreshTimer) clearInterval(alarmRefreshTimer)
  chartResizeObserver?.disconnect()
  trendChart?.dispose()
  trendChart = null
})
</script>

<style scoped>
.robot-patrol-page {
  height: calc(100vh - 60px); padding: 16px 20px; overflow: hidden;
  box-sizing: border-box; color: #e2e8f0;
}
.patrol-layout { display: flex; height: 100%; min-height: 0; gap: 16px; }
.side-column { width: 310px; flex-shrink: 0; display: flex; flex-direction: column; gap: 14px; min-height: 0; }
.right-column { width: 350px; }
.glass-panel {
  position: relative; min-height: 0; overflow: hidden; display: flex; flex-direction: column;
  border: 1px solid rgba(0,234,255,.32); border-radius: 8px;
  background: rgba(15,50,110,.72); backdrop-filter: blur(12px);
  box-shadow: 0 4px 24px rgba(0,60,180,.25), inset 0 1px 0 rgba(0,234,255,.14);
}
.glass-panel::after {
  content: ''; position: absolute; inset: -1px; z-index: 3; pointer-events: none; border-radius: 8px;
  background:
    linear-gradient(to right,#00eaff 2px,transparent 2px) 0 0,
    linear-gradient(to bottom,#00eaff 2px,transparent 2px) 0 0,
    linear-gradient(to left,#00eaff 2px,transparent 2px) 100% 100%,
    linear-gradient(to top,#00eaff 2px,transparent 2px) 100% 100%;
  background-repeat: no-repeat; background-size: 10px 10px;
}
.flexible { flex: 1; }
.overview-panel { flex-shrink: 0; }
.panel-header {
  height: 36px; flex-shrink: 0; display: flex; align-items: center; gap: 8px; padding: 0 14px;
  color: #a0e4ff; border-bottom: 1px solid rgba(0,234,255,.3);
  background: linear-gradient(90deg,rgba(0,234,255,.22),transparent 80%);
  font-size: 14px; font-weight: 700; letter-spacing: .8px;
}
.header-icon { width: 16px; height: 16px; display: inline-flex; color: #00eaff; filter: drop-shadow(0 0 4px rgba(0,234,255,.6)); }
.header-icon svg { width: 16px; height: 16px; }
.header-state { margin-left: auto; color: #00eaff; font: 9px Consolas,monospace; letter-spacing: 1px; animation: pulse 1.3s infinite; }
.header-button {
  width: 24px; height: 24px; margin-left: auto; padding: 4px; display: grid; place-items: center;
  color: #57d9f4; border: 0; background: transparent; cursor: pointer; transition: .2s;
}
.header-button:hover { color: #fff; transform: rotate(30deg); filter: drop-shadow(0 0 5px #00eaff); }
.header-button svg { width: 14px; height: 14px; }
.grain-switch {
  display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px;
  margin: 9px 12px 0; padding: 3px;
  border: 1px solid rgba(0,180,255,.16); border-radius: 5px; background: rgba(0,30,70,.42);
}
.grain-switch button {
  height: 24px; cursor: pointer; color: #6daac7; border: 1px solid transparent; border-radius: 3px;
  background: transparent; font-size: 11px; font-weight: 600; transition: .18s ease;
}
.grain-switch button:hover { color: #b8f4ff; background: rgba(0,234,255,.06); }
.grain-switch button.active {
  color: #e8feff; border-color: rgba(0,234,255,.45);
  background: linear-gradient(90deg,rgba(0,190,255,.24),rgba(0,110,255,.18));
  box-shadow: inset 0 0 10px rgba(0,234,255,.08), 0 0 8px rgba(0,180,255,.12);
}
.stats-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; padding: 10px 12px 12px; }
.stat-card {
  position: relative; overflow: hidden; min-height: 68px; padding: 12px 10px 10px 15px;
  display: flex; flex-direction: column; justify-content: center; gap: 4px;
  border: 1px solid rgba(0,180,255,.18); border-radius: 6px; background: rgba(0,40,90,.45);
}
.stat-card::before { content: ''; position: absolute; inset: 0 auto 0 0; width: 3px; background: currentColor; box-shadow: 0 0 8px currentColor; }
.stat-card strong { z-index: 1; color: currentColor; font: 800 23px/1 Consolas,monospace; }
.stat-card > span { z-index: 1; color: #7ec8e3; font-size: 11px; font-weight: 600; }
.stat-icon { position: absolute; right: 8px; top: 50%; width: 30px; height: 30px; opacity: .14; transform: translateY(-50%); }
.stat-card.cyan { color: #00eaff; }.stat-card.purple { color: #a78bfa; }
.stat-card.orange { color: #faad14; }.stat-card.red { color: #ff4d4f; }
.inline-warning { padding: 0 12px 10px; display: flex; align-items: center; gap: 5px; color: #fcd34d; cursor: pointer; font-size: 10px; }
.inline-warning svg { width: 12px; }
.panel-content { flex: 1; min-height: 0; position: relative; }
.chart-content { min-height: 150px; }
.trend-chart { width: 100%; height: 100%; min-height: 150px; }
.state-view {
  width: 100%; height: 100%; min-height: 90px; display: flex; align-items: center; justify-content: center; gap: 8px;
  color: #6db8d8; font-size: 12px; text-align: center;
}
.state-view > svg { width: 18px; height: 18px; }
.state-view.error-state { flex-direction: column; color: #fca5a5; }
.state-view button { padding: 4px 10px; color: #00eaff; cursor: pointer; border: 1px solid rgba(0,234,255,.3); border-radius: 4px; background: rgba(0,234,255,.06); }
.loading-ring { width: 14px; height: 14px; border: 2px solid rgba(0,234,255,.2); border-top-color: #00eaff; border-radius: 50%; animation: spin .8s linear infinite; }
.online-count { margin-left: auto; color: #22c55e; font: 700 11px Consolas,monospace; }
.robot-list { flex: 1; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 3px; }
.robot-list-item {
  width: 100%; padding: 8px 10px; display: flex; align-items: center; gap: 10px; text-align: left;
  cursor: pointer; border: 1px solid transparent; border-radius: 5px; color: #a0d4ef; background: transparent; transition: .18s;
}
.robot-list-item:hover { border-color: rgba(0,234,255,.15); background: rgba(0,234,255,.05); }
.robot-list-item.selected { border-color: rgba(0,234,255,.27); background: linear-gradient(90deg,rgba(0,234,255,.11),rgba(0,234,255,.02)); }
.robot-symbol { width: 25px; height: 25px; display: grid; place-items: center; color: #3e7190; }
.robot-symbol svg { width: 20px; }
.selected .robot-symbol { color: #00eaff; filter: drop-shadow(0 0 4px rgba(0,234,255,.65)); }
.robot-copy { flex: 1; min-width: 0; display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 2px 8px; }
.robot-copy strong { grid-column: 1 / -1; overflow: hidden; color: #d6f4ff; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.robot-copy small { overflow: hidden; color: #527891; font: 9px Consolas,monospace; text-overflow: ellipsis; white-space: nowrap; }
.connect-robot-button {
  flex-shrink: 0; padding: 4px 8px; color: #71bfd7; cursor: pointer;
  border: 1px solid rgba(0,234,255,.22); border-radius: 3px;
  background: rgba(0,234,255,.05); font-size: 11px; font-weight: 700; white-space: nowrap;
}
.connect-robot-button:hover,.selected .connect-robot-button {
  color: #e8feff; border-color: rgba(0,234,255,.55); background: rgba(0,234,255,.15);
  box-shadow: 0 0 8px rgba(0,234,255,.15);
}
.device-panel.upload-analysis-active .robot-list-item.selected {
  border-color: rgba(0,234,255,.14); background: rgba(0,234,255,.035);
}
.device-panel.upload-analysis-active .selected .robot-symbol { color: #56859b; filter: none; }
.status-dot { width: 6px; height: 6px; flex-shrink: 0; border-radius: 50%; background: #334155; }
.status-dot.online { background: #22c55e; box-shadow: 0 0 6px #22c55e; }
.alert-panel { height: 100%; }
.alert-count { min-width: 19px; height: 19px; margin-left: 2px; padding: 0 5px; display: grid; place-items: center; color: #fff; border-radius: 10px; background: #ff4d4f; box-shadow: 0 0 8px rgba(255,77,79,.5); font: 700 10px Consolas,monospace; }
.fill-state { flex: 1; flex-direction: column; }
.large-state-icon { width: 30px !important; height: 30px !important; opacity: .55; }.large-state-icon.success { color: #22c55e; }
.alert-list { flex: 1; min-height: 0; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
.alert-card {
  position: relative; width: 100%; padding: 9px 8px; display: flex; align-items: center; gap: 9px;
  text-align: left; cursor: pointer; color: #e2e8f0; border: 1px solid rgba(0,150,255,.18); border-left: 3px solid #faad14; border-radius: 6px;
  background: rgba(0,30,70,.55); transition: .18s;
}
.alert-card:hover { border-color: rgba(0,234,255,.25); transform: translateX(2px); background: rgba(0,234,255,.06); }
.alert-card.danger { border-left-color: #ff4d4f; }.alert-card.handled { opacity: .58; }.alert-card.false-alarm { opacity: .45; }
.alert-thumbnail { position: relative; width: 68px; height: 49px; flex-shrink: 0; overflow: hidden; display: grid; place-items: center; color: #2a6a9a; border: 1px solid rgba(0,180,255,.2); border-radius: 4px; background: rgba(0,25,60,.78); }
.alert-thumbnail > svg { width: 17px; }.alert-thumbnail img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
.alert-copy { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 3px; }
.alert-copy strong { overflow: hidden; color: #e2e8f0; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.alert-copy small { display: flex; align-items: center; gap: 3px; overflow: hidden; color: #6db8d8; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.alert-copy small svg { width: 10px; flex-shrink: 0; }.alert-copy .alarm-time { color: #00bcd4; font-family: Consolas,monospace; }
.alarm-status { position: absolute; top: 8px; right: 7px; padding: 2px 5px; border: 1px solid; border-radius: 3px; font-size: 9px; font-weight: 700; }
.alarm-status.pending { color: #faad14; border-color: rgba(250,173,20,.28); background: rgba(250,173,20,.1); }
.alarm-status.handled { color: #22c55e; border-color: rgba(34,197,94,.28); background: rgba(34,197,94,.1); }
.alarm-status.false-alarm { color: #f87171; border-color: rgba(248,113,113,.28); background: rgba(248,113,113,.1); }
::-webkit-scrollbar { width: 4px; } ::-webkit-scrollbar-track { background: transparent; } ::-webkit-scrollbar-thumb { border-radius: 2px; background: rgba(0,234,255,.22); }
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .3; } }
@keyframes scan { 0% { top: 0; opacity: 0; } 10%,90% { opacity: .5; } 100% { top: 100%; opacity: 0; } }

@media (max-width: 1500px) {
  .side-column { width: 280px; }.right-column { width: 310px; }
}
</style>
