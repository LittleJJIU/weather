<template>
  <div class="analysis-container">
    <!-- TOP HUD -->
    <div class="hud-panel">
      <div class="hud-item">
        <div class="hi-icon safety"><component :is="IconMap.Shield" /></div>
        <div class="hi-info">
          <div class="hi-label">安全指数</div>
          <div class="hi-val text-green">98.2<small>%</small></div>
        </div>
      </div>
      <div class="hud-item">
        <div class="hi-icon track"><component :is="IconMap.Aim" /></div>
        <div class="hi-info">
          <div class="hi-label">实时追踪</div>
          <div class="hi-val text-blue">1,245<small>个</small></div>
        </div>
      </div>
      <div class="hud-item">
        <div class="hi-icon event"><component :is="IconMap.Bell" /></div>
        <div class="hi-info">
          <div class="hi-label">今日事件</div>
          <div class="hi-val text-orange">{{ violationStats.total }}<small>次</small></div>
        </div>
      </div>
      <div class="hud-item">
        <div class="hi-icon speed"><component :is="IconMap.Odometer" /></div>
        <div class="hi-info">
          <div class="hi-label">平均时速</div>
          <div class="hi-val text-cyan">42<small>km/h</small></div>
        </div>
      </div>
      <div class="hud-item">
        <div class="hi-icon device"><component :is="IconMap.VideoCamera" /></div>
        <div class="hi-info">
          <div class="hi-label">在线设备</div>
          <div class="hi-val text-green">{{ onlineDevices }}<small>台</small></div>
        </div>
      </div>
      <div class="hud-item" style="margin-left:auto;">
        <div class="hi-info right">
          <div class="hi-label">数据更新时间</div>
          <div class="hi-val">{{ timeStr }}</div>
        </div>
      </div>
    </div>

    <!-- CHART GRID -->
    <div class="chart-grid">

      <div class="grid-card glass-panel area-trend">
        <div class="card-header"><component :is="IconMap.DataLine" /> 交通流量趋势</div>
        <div class="card-body"><div class="chart-container" ref="trendChartRef"></div></div>
      </div>

      <div class="grid-card glass-panel area-viol">
        <div class="card-header"><component :is="IconMap.Warning" /> 违规行为分布</div>
        <div class="card-body">
          <div class="rose-layout">
            <div class="rose-chart-wrap" ref="roseChartRef"></div>
            <div class="rose-stats">
              <div class="rs-total">
                <div class="rs-total-num text-red">{{ violationStats.total }}</div>
                <div class="rs-total-label">今日违规总数</div>
              </div>
              <div class="rs-divider"></div>
              <div v-for="t in VIOLATION_TYPES" :key="t.name" class="rs-row">
                <span class="rs-dot" :style="{background: t.color}"></span>
                <span class="rs-name">{{ t.name }}</span>
                <span class="rs-cnt" :style="{color: t.color}">{{ violationStats.counts[t.name] || 0 }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="grid-card glass-panel area-bar">
        <div class="card-header"><component :is="IconMap.Van" /> 车辆类型构成</div>
        <div class="card-body"><div class="chart-container" ref="barChartRef"></div></div>
      </div>

      <div class="grid-card glass-panel area-cong">
        <div class="card-header"><component :is="IconMap.Location" /> 区域拥堵排行</div>
        <div class="card-body scroll-body">
          <div class="rank-list">
            <div class="rank-item" v-for="(item, index) in congestionList" :key="index">
              <div class="ri-idx" :class="'top-'+(index+1)">{{ index + 1 }}</div>
              <div class="ri-info">
                <div class="ri-name">{{ item.name }}</div>
                <div class="ri-bar-bg"><div class="ri-bar" :style="{width: item.val+'%', background: item.color}"></div></div>
              </div>
              <div class="ri-val">{{ item.val }}%</div>
            </div>
          </div>
        </div>
      </div>

      <div class="grid-card glass-panel area-heat">
        <div class="card-header"><component :is="IconMap.Grid" /> 峰值时段热力分布</div>
        <div class="card-body"><div class="chart-container" ref="heatmapRef"></div></div>
      </div>

      <div class="grid-card glass-panel area-speed">
        <div class="card-header"><component :is="IconMap.TrendCharts" /> 速度分布直方图</div>
        <div class="card-body"><div class="chart-container" ref="speedHistRef"></div></div>
      </div>

      <div class="grid-card glass-panel area-gauge">
        <div class="card-header"><component :is="IconMap.Timer" /> 事件响应时效</div>
        <div class="card-body"><div class="chart-container" ref="gaugeRef"></div></div>
      </div>

    </div>

  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, nextTick } from 'vue';
import * as Icons from '@element-plus/icons-vue';
import * as echarts from 'echarts';
import axios from 'axios';

const IconMap = Icons as any;
const timeStr = ref(new Date().toLocaleTimeString('zh-CN', { hour12: false }));
let timer: any = null;
const onlineDevices = ref(0);
const totalDevices = ref(0);
const totalEvents = ref(0);

// 流量趋势图实例（用于后续更新）
let trendChart: any = null;

async function loadDeviceStats() {
    try {
        const resp = await axios.get('/api/v1/devices/');
        const devices = resp.data || [];
        totalDevices.value = devices.length;
        onlineDevices.value = devices.filter((d: any) => d.status === 'online').length;
    } catch (e) {
        console.error('[Analysis] Failed to load devices:', e);
    }
}

async function loadFlowStats() {
    try {
        const resp = await axios.get('/api/v1/stats/flow');
        const data = resp.data;
        if (trendChart) {
            let hours: string[], counts: number[];
            if (data.has_data && data.hourly && data.hourly.length > 0) {
                hours = data.hourly.map((h: any) => h.time);
                counts = data.hourly.map((h: any) => h.value);
            } else {
                // 无真实数据时展示典型城市交通流量模拟曲线
                hours  = ['00:00','02:00','04:00','06:00','08:00','10:00','12:00','14:00','16:00','18:00','20:00','22:00'];
                counts = [120, 60, 45, 280, 860, 640, 720, 580, 810, 940, 520, 310];
            }
            trendChart.setOption({ xAxis: { data: hours }, series: [{ data: counts }] });
        }
    } catch (e) {
        console.error('[Analysis] Failed to load flow stats:', e);
    }
}

const trendChartRef = ref(null);
const roseChartRef = ref(null);
const barChartRef = ref(null);
const heatmapRef = ref(null);
const speedHistRef = ref(null);
const gaugeRef = ref(null);
let charts: any[] = [];
let roseChart: any = null;

// 违规类型（与后端 rules.py 一致）
const VIOLATION_TYPES = [
    { name: '超速行驶', color: '#f43f5e' },
    { name: '违规变道', color: '#f59e0b' },
    { name: '逆行',     color: '#8b5cf6' },
    { name: '违规停车', color: '#0ea5e9' },
    { name: '拥堵预警', color: '#10b981' },
];

// 违规统计（从 API 获取）
const violationStats = ref({ total: 0, topType: '—', counts: {} as Record<string, number> });

async function loadViolationStats() {
    try {
        const resp = await axios.get('/api/v1/events/stats');
        const data = resp.data;
        const counts: Record<string, number> = data.violation_counts || {};
        const total = Object.values(counts).reduce((a: number, b: any) => a + Number(b), 0);

        violationStats.value = { total, topType: '—', counts };

        // 更新玫瑰图
        if (roseChart) {
            roseChart.setOption({
                series: [{
                    data: VIOLATION_TYPES.map(v => ({
                        value: counts[v.name] || 0,
                        name: v.name,
                        itemStyle: { color: v.color },
                    })),
                }],
            });
        }
    } catch (e) {
        console.error('[Analysis] Failed to load violation stats:', e);
    }
}

const congestionList = ref([
    { name: '城东主干道',   val: 85, color: '#ef4444' },
    { name: '科技园区路段', val: 72, color: '#f97316' },
    { name: '商业中心区',   val: 65, color: '#f59e0b' },
    { name: '十字路口 D',   val: 45, color: '#3b82f6' },
    { name: '居民区路段',   val: 30, color: '#10b981' },
]);

const initCharts = () => {
    // 1. 流量趋势
    if (trendChartRef.value) {
        trendChart = echarts.init(trendChartRef.value);
        trendChart.setOption({
            backgroundColor: 'transparent',
            tooltip: { trigger: 'axis', formatter: '{b}<br/>车流量: {c} 辆' },
            grid: { top: 30, bottom: 20, left: 40, right: 20 },
            xAxis: {
                type: 'category',
                data: ['00:00','04:00','08:00','12:00','16:00','20:00'],
                axisLine: { lineStyle: { color: 'rgba(255,255,255,0.1)' } },
                axisLabel: { color: '#94a3b8' },
            },
            yAxis: {
                type: 'value',
                name: '辆',
                nameTextStyle: { color: '#64748b', fontSize: 11 },
                splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)', type: 'dashed' } },
                axisLabel: { color: '#94a3b8' },
            },
            series: [{
                name: '车流量', type: 'line', smooth: true, showSymbol: false,
                data: [120, 80, 450, 920, 850, 600],
                lineStyle: { color: '#0ea5e9', width: 3 },
                areaStyle: {
                    color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                        { offset: 0, color: 'rgba(14, 165, 233, 0.4)' },
                        { offset: 1, color: 'rgba(14, 165, 233, 0)' },
                    ]),
                },
            }],
        });
        charts.push(trendChart);
    }

    // 2. 违规分布玫瑰图
    if (roseChartRef.value) {
        roseChart = echarts.init(roseChartRef.value);
        roseChart.setOption({
            backgroundColor: 'transparent',
            tooltip: {
                trigger: 'item',
                formatter: '{b}: {c} 次 ({d}%)',
            },
            series: [{
                name: '违规分布',
                type: 'pie',
                radius: ['15%', '70%'],
                center: ['50%', '50%'],
                roseType: 'area',
                itemStyle: {
                    borderRadius: 5,
                    borderColor: 'rgba(15, 23, 42, 0.8)',
                    borderWidth: 2,
                    shadowBlur: 10,
                    shadowColor: 'rgba(0, 0, 0, 0.3)',
                },
                data: VIOLATION_TYPES.map(v => ({
                    value: Math.floor(Math.random() * 20) + 1,
                    name: v.name,
                    itemStyle: { color: v.color },
                })),
                label: {
                    color: '#cbd5e1',
                    fontSize: 11,
                    formatter: '{b}\n{c}次',
                },
                labelLine: {
                    length: 12,
                    length2: 8,
                    smooth: true,
                    lineStyle: { color: 'rgba(255,255,255,0.3)' },
                },
                emphasis: {
                    itemStyle: {
                        shadowBlur: 20,
                        shadowColor: 'rgba(0, 234, 255, 0.4)',
                    },
                    label: { fontSize: 13, fontWeight: 'bold' },
                },
                animationType: 'scale',
                animationEasing: 'elasticOut',
                animationDelay: (idx: number) => idx * 80,
            }],
        });
        charts.push(roseChart);
    }

    // 3. 车辆构成横向柱状图
    if (barChartRef.value) {
        const c = echarts.init(barChartRef.value);
        c.setOption({
            backgroundColor: 'transparent',
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: '{b}: {c} 辆' },
            grid: { top: 10, bottom: 20, left: 60, right: 30 },
            xAxis: { type: 'value', splitLine: { show: false }, axisLabel: { show: false } },
            yAxis: {
                type: 'category',
                data: ['轿车', 'SUV', '公交车', '货车', '摩托车'],
                axisLine: { show: false },
                axisTick: { show: false },
                axisLabel: { color: '#cbd5e1', fontSize: 13 },
            },
            series: [{
                type: 'bar',
                data: [320, 240, 150, 80, 210],
                barWidth: 14,
                itemStyle: {
                    borderRadius: [0, 6, 6, 0],
                    color: (params: any) => {
                        const colors = ['#3b82f6','#06b6d4','#10b981','#f59e0b','#8b5cf6'];
                        return colors[params.dataIndex] || '#3b82f6';
                    },
                },
                label: { show: true, position: 'right', color: '#fff', formatter: '{c} 辆' },
            }],
        });
        charts.push(c);
    }

    // 5. 峰值时段热力图 (小时 x 星期)
    if (heatmapRef.value) {
        const hours = ['0','1','2','3','4','5','6','7','8','9','10','11','12','13','14','15','16','17','18','19','20','21','22','23'];
        const days = ['周一','周二','周三','周四','周五','周六','周日'];
        const data: [number,number,number][] = [];
        for (let d = 0; d < 7; d++) {
            for (let h = 0; h < 24; h++) {
                const peak = (h >= 7 && h <= 9) || (h >= 17 && h <= 19);
                const weekend = d >= 5;
                const base = weekend ? 30 : (peak ? 85 : 20);
                data.push([h, d, Math.round(base + Math.random() * 20)]);
            }
        }
        const c = echarts.init(heatmapRef.value);
        c.setOption({
            backgroundColor: 'transparent',
            tooltip: { formatter: (p: any) => `${days[p.data[1]]} ${p.data[0]}时: ${p.data[2]} 辆` },
            grid: { top: 10, bottom: 30, left: 40, right: 10 },
            xAxis: { type: 'category', data: hours, axisLabel: { color: '#7ec8e3', fontSize: 10 }, axisLine: { lineStyle: { color: 'rgba(0,234,255,0.2)' } } },
            yAxis: { type: 'category', data: days, axisLabel: { color: '#7ec8e3', fontSize: 11 }, axisLine: { lineStyle: { color: 'rgba(0,234,255,0.2)' } } },
            visualMap: { min: 0, max: 100, show: false, inRange: { color: ['#002266','#0055cc','#00aaff','#00ffcc','#ffcc00'] } },
            series: [{ type: 'heatmap', data, itemStyle: { borderRadius: 2, borderColor: 'rgba(0,0,0,0.3)', borderWidth: 1 } }],
        });
        charts.push(c);
    }

    // 6. 速度分布直方图
    if (speedHistRef.value) {
        const c = echarts.init(speedHistRef.value);
        c.setOption({
            backgroundColor: 'transparent',
            tooltip: { trigger: 'axis', formatter: '{b} km/h: {c} 辆次' },
            grid: { top: 15, bottom: 30, left: 40, right: 15 },
            xAxis: { type: 'category', data: ['0-20','20-40','40-60','60-80','80-100','100-120','>120'], axisLabel: { color: '#7ec8e3', fontSize: 11 }, axisLine: { lineStyle: { color: 'rgba(0,234,255,0.2)' } } },
            yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(0,234,255,0.08)', type: 'dashed' } }, axisLabel: { color: '#7ec8e3', fontSize: 11 } },
            series: [{
                type: 'bar', data: [45, 180, 520, 380, 210, 95, 30],
                barWidth: '60%',
                itemStyle: { borderRadius: [4,4,0,0], color: new echarts.graphic.LinearGradient(0,0,0,1,[
                    { offset: 0, color: '#00eaff' }, { offset: 1, color: '#0044cc' }
                ]) },
                markLine: { silent: true, lineStyle: { color: '#ff4d4f', type: 'dashed' }, data: [{ xAxis: '80-100', label: { formatter: '限速', color: '#ff4d4f' } }] },
            }],
        });
        charts.push(c);
    }

    // 7. 事件响应时效仪表盘
    if (gaugeRef.value) {
        const c = echarts.init(gaugeRef.value);
        c.setOption({
            backgroundColor: 'transparent',
            series: [{
                type: 'gauge',
                center: ['50%','55%'], radius: '80%',
                startAngle: 200, endAngle: -20,
                min: 0, max: 10,
                splitNumber: 5,
                axisLine: { lineStyle: { width: 12, color: [[0.3,'#10b981'],[0.6,'#f59e0b'],[1,'#ef4444']] } },
                pointer: { itemStyle: { color: '#00eaff' }, length: '70%', width: 5 },
                axisTick: { distance: -18, splitNumber: 5, lineStyle: { color: '#fff', width: 1 } },
                splitLine: { distance: -22, length: 12, lineStyle: { color: '#fff', width: 2 } },
                axisLabel: { color: '#7ec8e3', fontSize: 11, distance: -38 },
                anchor: { show: true, size: 14, itemStyle: { color: '#00eaff' } },
                title: { color: '#7ec8e3', fontSize: 12, offsetCenter: [0, '75%'] },
                detail: { valueAnimation: true, color: '#00eaff', fontSize: 26, fontWeight: 700, offsetCenter: [0, '45%'], formatter: '{value} min' },
                data: [{ value: 2.8, name: '平均响应时长' }],
            }],
        });
        charts.push(c);
    }
};

onMounted(async () => {
    await nextTick();
    initCharts();
    loadViolationStats();
    loadDeviceStats();
    loadFlowStats();
    window.addEventListener('resize', resizeCharts);
    timer = setInterval(() => {
        timeStr.value = new Date().toLocaleTimeString('zh-CN', { hour12: false });
        if (new Date().getSeconds() === 0) {
            loadViolationStats();
            loadDeviceStats();
            loadFlowStats();
        }
    }, 1000);
});

onUnmounted(() => {
    window.removeEventListener('resize', resizeCharts);
    if (timer) clearInterval(timer);
    charts.forEach(c => c.dispose());
});

const resizeCharts = () => charts.forEach(c => c.resize());
</script>

<style scoped>
.analysis-container {
    width: 100%; height: 100%;
    display: flex; flex-direction: column; gap: 14px;
    padding: 0 0 16px; overflow-y: auto;
}

/* HUD Panel */
.hud-panel {
    height: 70px;
    display: flex; align-items: center; gap: 40px;
    padding: 0 10px;
    border-bottom: 1px solid rgba(255,255,255,0.05);
}
.hud-item { display: flex; align-items: center; gap: 15px; }
.hi-icon {
    width: 48px; height: 48px; border-radius: 12px;
    display: flex; align-items: center; justify-content: center;
    font-size: 24px;
}
.hi-icon.safety { background: rgba(16, 185, 129, 0.1); color: #10b981; }
.hi-icon.track { background: rgba(59, 130, 246, 0.1); color: #3b82f6; }
.hi-info { display: flex; flex-direction: column; }
.hi-label { font-size: 12px; color: #94a3b8; letter-spacing: 1px; }
.hi-val { font-size: 24px; font-weight: 800; color: #fff; font-family: 'Rajdhani', sans-serif; line-height: 1.2; }
.hi-val small { font-size: 14px; margin-left: 4px; color: #64748b; }
.hi-info.right { text-align: right; }

.text-green { color: #10b981; }
.text-blue { color: #3b82f6; }
.text-red { color: #ef4444; }
.text-orange { color: #f97316; }

/* Unified Chart Grid */
.chart-grid {
    flex: 1;
    display: grid;
    grid-template-columns: 2fr 1fr 1fr;
    grid-template-rows: 1fr 1fr 1fr;
    grid-template-areas:
        "trend trend viol"
        "bar   cong  viol"
        "heat  speed gauge";
    gap: 14px;
    min-height: 0;
    overflow: hidden;
}
.area-trend { grid-area: trend; }
.area-viol  { grid-area: viol; }
.area-bar   { grid-area: bar; }
.area-cong  { grid-area: cong; }
.area-heat  { grid-area: heat; }
.area-speed { grid-area: speed; }
.area-gauge { grid-area: gauge; }

.grid-card {
    display: flex; flex-direction: column;
    background: rgba(0, 45, 100, 0.65);
    border: 1px solid rgba(100, 200, 255, 0.25);
    border-radius: 12px;
    overflow: hidden;
}
.card-header {
    height: 40px; flex-shrink: 0;
    display: flex; align-items: center; gap: 10px;
    padding: 0 20px;
    background: rgba(255,255,255,0.06);
    border-bottom: 1px solid rgba(255,255,255,0.12);
    color: #e2e8f0; font-weight: 600; font-size: 14px;
}
.card-header svg { width: 18px; height: 18px; color: #00eaff; }
.card-body { flex: 1; position: relative; min-height: 0; padding: 10px; }
.chart-container { width: 100%; height: 100%; }

/* 玫瑰图布局 */
.rose-layout {
    display: flex;
    width: 100%; height: 100%;
}
.rose-chart-wrap {
    flex: 1;
    min-width: 0;
    min-height: 0;
    height: 100%;
}
.rose-stats {
    width: 160px; flex-shrink: 0;
    display: flex; flex-direction: column;
    justify-content: center;
    padding: 10px 15px;
    border-left: 1px solid rgba(255,255,255,0.06);
}
.rs-total { text-align: center; margin-bottom: 8px; }
.rs-total-num { font-size: 32px; font-weight: 800; font-family: 'Rajdhani', sans-serif; line-height: 1; }
.rs-total-label { font-size: 11px; color: #64748b; margin-top: 2px; }
.rs-divider { height: 1px; background: rgba(255,255,255,0.06); margin: 8px 0; }
.rs-items { display: flex; flex-direction: column; gap: 6px; }
.rs-item { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.rs-dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.rs-name { flex: 1; color: #94a3b8; }
.rs-count { font-weight: 700; font-family: 'Rajdhani', sans-serif; font-size: 14px; }

/* Congestion List */
.scroll-body { overflow-y: auto; padding: 0 20px; }
.rank-list { display: flex; flex-direction: column; gap: 12px; margin-top: 10px; }
.rank-item { display: flex; align-items: center; gap: 15px; }
.ri-idx {
    width: 24px; height: 24px; border-radius: 6px;
    background: rgba(255,255,255,0.1); color: #94a3b8;
    display: flex; align-items: center; justify-content: center;
    font-size: 12px; font-weight: bold;
}
.ri-idx.top-1 { background: #ef4444; color: #fff; }
.ri-idx.top-2 { background: #f97316; color: #fff; }
.ri-idx.top-3 { background: #f59e0b; color: #fff; }

.ri-info { flex: 1; }
.ri-name { font-size: 13px; color: #e2e8f0; margin-bottom: 6px; }
.ri-bar-bg { width: 100%; height: 6px; background: rgba(255,255,255,0.1); border-radius: 3px; overflow: hidden; }
.ri-bar { height: 100%; border-radius: 3px; }

.ri-val { font-size: 13px; font-weight: bold; color: #fff; width: 40px; text-align: right; }


</style>
