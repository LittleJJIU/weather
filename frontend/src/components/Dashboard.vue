<template>
  <div class="dash-container">
     <!-- Top Stats Row -->
     <!-- Top Stats Row REMOVED -->

    <!-- Main Content Area -->
    <div class="main-area">
       <!-- Left Column: Analytics -->
       <div class="col-side left">
          <!-- Camera-aware core metrics -->
          <div class="glass-panel">
               <div class="panel-header core-metrics-header">
                   <span>核心指标</span>
                   <select v-model="selectedMetricCameraId" class="metric-scope-select">
                       <option :value="ALL_DEVICES">全部设备</option>
                       <option v-for="device in devices" :key="device.id" :value="String(device.id)">
                           {{ device.name }}
                       </option>
                   </select>
               </div>
               <div class="compact-stats">
                   <div class="cs-item" v-for="metric in coreMetrics" :key="metric.label">
                       <component :is="metric.icon" class="cs-icon" />
                       <div class="cs-info">
                           <span class="cs-val" :class="metric.color">{{ metric.value }}<small v-if="metric.unit">{{ metric.unit }}</small></span>
                           <span class="cs-label">{{ metric.label }}</span>
                       </div>
                   </div>
               </div>
          </div>
          <div class="glass-panel flexible">
             <div class="panel-header"><div class="ph-icon"><component :is="IconMap.DataLine" /></div> 交通流量趋势</div>
             <div class="chart-box" ref="trendChartRef"></div>
          </div>
          <!-- Changed to flexible to share space 50/50, added summary in header -->
          <div class="glass-panel flexible">
             <div class="panel-header">
                <div class="ph-icon"><component :is="IconMap.Cpu" /></div> 
                感知设备
                <div style="margin-left:auto; display:flex; gap:10px; align-items:center;">
                   <span class="dev-online-count">{{ devices.filter(d=>d.status==='online').length }} / {{ devices.length }}</span>
                   <el-tooltip content="全景矩阵" placement="top">
                       <div class="ph-btn" @click="showMatrix = true">
                          <component :is="IconMap.FullScreen" />
                       </div>
                   </el-tooltip>
                </div>
             </div>
             <div class="device-list">
                <div class="dev-item" 
                     v-for="d in devices" 
                     :key="d.id"
                     :class="{ 'on-wall': isOnWall(d.id) }"
                     @click="selectDevice(d)"
                >
                   <div class="dev-icon">
                      <component :is="IconMap.VideoCamera" v-if="!isOnWall(d.id)"/>
                      <component :is="IconMap.VideoPlay" v-else class="icon-online"/>
                   </div>
                   <div class="dev-info">
                      <div class="dev-name" :class="{ 'dev-name-active': isOnWall(d.id) }">{{ d.name.split(' ')[0] }}</div>
                      <div class="dev-ip">{{ d.ip }}</div>
                   </div>
                   <span class="d-dot" :class="d.status"></span>
                </div>
             </div>
          </div>
       </div>

       <div class="col-center video-wall-container">
          <div class="wall-header">
              <div class="wh-control" style="margin-left: auto; gap: 15px;">
                  <!-- WS Status -->
                  <div :class="wsStatus === 'Connected' ? 'ws-connected' : 'ws-disconnected'" style="display:flex; align-items:center; gap:5px;">
                      <component :is="IconMap.Connection" style="width:12px;"/> {{ wsStatus }}
                  </div>
                  <span class="live-dot"></span><span class="live-text">LIVE</span>
              </div>
          </div>
          
          <div class="video-grid-large">
             <!-- Use index as key to allow multiple empty slots -->
             <div class="vg-item" v-for="(cam, idx) in camFeeds" :key="idx" @click="goToMonitor(cam.id)">
                <!-- Video Feed -->
                <img
                  v-if="cam.frameData"
                  :src="cam.paused ? cam.pausedFrame : cam.frameData"
                  class="vg-video"
                  @load="paintCameraOverlay(idx, $event.target as HTMLImageElement)"
                />
                <div v-else class="vg-placeholder">
                    WAITING FOR STREAM... <br>
                    (Cam {{ cam.id }})
                </div>

                <!-- Pause / Screenshot buttons -->
                <div class="vg-ctrl-bar" @click.stop>
                    <button class="vg-ctrl-btn" :class="{active: cam.paused}" @click.stop="togglePause(idx)" :title="cam.paused ? '继续' : '暂停'">
                        {{ cam.paused ? '▶' : '⏸' }}
                    </button>
                    <button class="vg-ctrl-btn" @click.stop="captureFrame(idx)" title="截图">
                        📷
                    </button>
                </div>

                <!-- HUD Overlay -->
                <!-- [Scheme B] Canvas Overlay for Frontend Drawing -->
                <canvas 
                    :ref="(el) => setOverlayRef(el, idx)" 
                    class="overlay-canvas"
                ></canvas>

                <div class="vg-overlay">
                   <!-- Vignette -->
                   <div class="vg-vignette"></div>
                   
                   <!-- Corners -->
                   <div class="vg-corner tl"></div>
                   <div class="vg-corner tr"></div>
                   <div class="vg-corner bl"></div>
                   <div class="vg-corner br"></div>

                        <!-- Detection Layer Removed (Baked into Image) -->
                        <div class="detection-layer" style="display:none;"></div>

                   <!-- Headers -->
                   <div class="vg-header">
                      <div class="vg-tag">{{ cam.name.split(' ')[0] }}</div>
                      <!-- Simplified REC -->
                      <div class="vg-rec" v-if="cam.src"><span class="rec-dot"></span>REC</div>
                   </div>

                   <!-- Traffic Stats Footer (Replaces generic meta) -->
                   <div class="vg-stats-bar" v-if="cam.src">
                       <div class="vs-item">
                           <div class="vs-label">VEHICLES</div>
                           <div class="vs-val">{{ cam.stats?.count ?? '-' }}</div>
                       </div>
                       <div class="vs-item">
                           <div class="vs-label">TODAY FLOW</div>
                           <div class="vs-val">{{ cam.stats?.todayFlow ?? '-' }}</div>
                       </div>
                       <div class="vs-item">
                           <div class="vs-label">STATUS</div>
                           <div class="vs-val" :class="getCongestionClass(cam.stats?.trafficState)">{{ cam.stats?.trafficState || '-' }}</div>
                       </div>
                       
                       <!-- Remote Delay Indicator -->
                       <div class="vs-item" style="margin-left:5px; border-left:1px solid #555; padding-left:10px;">
                           <div class="vs-label">MODEL</div>
                           <div class="vs-val" style="color:#aaa; font-size:9px;">{{ cam.model || 'Init...' }} | {{ cam.latency || '-' }}ms</div>
                       </div>
                   </div>

                   <!-- Scanline -->
                   <div class="vg-scanline"></div>
                </div>
                <!-- Hidden Canvas for Capture -->
                <canvas ref="captureCanvas" style="display:none;"></canvas>
             </div>
          </div>
       </div>

       <!-- Right Column: Events & Radar -->
       <div class="col-side right">
          <!-- Radar Chart (Restored) -->
          <div class="glass-panel fixed-h-lg">
             <div class="panel-header"><div class="ph-icon"><component :is="IconMap.Aim" /></div> 违规类型分布</div>
             <div class="chart-box" ref="radarChartRef"></div>
          </div>

          <!-- Alert List -->
          <div class="glass-panel flexible event-panel">
             <div class="panel-header">
                <div class="ph-icon"><component :is="IconMap.Warning" /></div>
                实时告警信息
                <span v-if="pendingCount > 0" class="alert-badge">{{ pendingCount }}</span>
             </div>
             <div class="event-list">
                <transition-group name="list">
                <div class="event-card"
                     v-for="ev in events"
                     :key="ev.id"
                     :class="[ev.type, ev.status]"
                     @click="openEventDetail(ev)"
                >
                   <!-- Thumbnail -->
                   <div class="ev-thumb">
                       <video
                           v-if="ev.video_path"
                           :src="ev.video_path"
                           class="ev-img"
                           muted
                           playsinline
                           preload="metadata"
                           @error="retryEventVideo"
                           @loadedmetadata="markEventVideoReady"
                       ></video>
                       <img v-else-if="ev.snapshot_path" :src="ev.snapshot_path" class="ev-img" loading="lazy" @error="(e: any) => { e.target.style.display='none'; }" />
                       <div v-else class="ev-img-placeholder">
                           <component :is="IconMap.Picture" style="width:16px; opacity:0.5;"/>
                       </div>
                   </div>

                   <!-- Info -->
                   <div class="ev-main-col">
                       <div class="ev-title">{{ ev.title }}</div>
                       <div class="ev-subtitle">
                           <span class="ev-time">{{ formatTime(ev.timestamp).split('T')[1]?.split('.')[0] || formatTime(ev.timestamp) }}</span>
                           <span class="ev-loc"> @ {{ ev.location || ev.device_id || '—' }}</span>
                       </div>
                   </div>

                   <!-- Status & Actions -->
                   <div class="ev-status-col">
                       <span class="status-badge" :class="ev.status || 'pending'">
                           {{ { confirmed: '已确认', ignored: '已忽略' }[ev.status] || '待处理' }}
                       </span>
                   </div>
                </div>
                </transition-group>
             </div>
          </div>
       </div>

     <!-- 告警详情弹窗 -->
      <transition name="fade">
         <div class="matrix-modal" v-if="showEventDetail" @click.self="showEventDetail = false">
             <div class="ed-modal">

                 <!-- 顶部色条 -->
                 <div class="ed-top-bar" :class="currentEvent.type"></div>

                 <!-- 标题栏 -->
                 <div class="ed-header">
                     <div class="ed-header-left">
                         <span class="ed-type-dot" :class="currentEvent.type"></span>
                         <div>
                             <div class="ed-modal-title">{{ currentEvent.title || '告警详情' }}</div>
                             <div class="ed-modal-sub">事件编号 #{{ currentEvent.id }}</div>
                         </div>
                     </div>
                     <div class="ed-header-right">
                         <span class="ed-status-pill" :class="currentEvent.status || 'pending'">
                             {{ { confirmed: '已确认处理', ignored: '已忽略', pending: '待处理' }[currentEvent.status || 'pending'] }}
                         </span>
                         <button class="ed-close-btn" @click="showEventDetail = false">
                             <component :is="IconMap.Close" />
                         </button>
                     </div>
                 </div>

                 <!-- 主体 -->
                 <div class="ed-body">

                     <!-- 左：截图区 -->
                     <div class="ed-left">
                         <div class="ed-snapshot-wrap">
                             <EvidenceVideo
                                 v-if="currentEvent.video_path"
                                 :src="currentEvent.video_path"
                                 :event-id="currentEvent.id"
                                  @error="retryEventVideo"
                                  @loadedmetadata="markEventVideoReady"
                             />
                             <img
                                 v-else-if="currentEvent.snapshot_path"
                                 :src="currentEvent.snapshot_path"
                                 class="ed-snap-img"
                                 alt="事件截图"
                             />
                             <div v-else class="ed-snap-empty">
                                 <component :is="IconMap.VideoCamera" style="width:40px; opacity:0.3;" />
                                 <span>暂无事件视频</span>
                             </div>
                             <!-- 类型角标 -->
                             <div class="ed-snap-tag" :class="currentEvent.type">
                                 {{ { danger: '危险', warning: '警告', info: '提示' }[currentEvent.type] || currentEvent.type }}
                             </div>
                         </div>

                         <!-- 描述 -->
                         <div class="ed-desc-card">
                             <div class="ed-desc-label">自动分析</div>
                             <p class="ed-desc-text">
                                 在 <strong>{{ currentEvent.location || currentEvent.device_id || '未知位置' }}</strong>
                                 检测到 <strong>{{ currentEvent.title }}</strong> 事件。
                                 <template v-if="currentEvent.meta_data?.track_duration">
                                     目标追踪持续 <strong>{{ currentEvent.meta_data.track_duration.toFixed(1) }}秒</strong> 后触发告警。
                                 </template>
                                 事件已记录存档。
                             </p>
                         </div>
                         <button class="ed-act-btn smart-review" :disabled="!currentEvent.video_path && !currentEvent.snapshot_path"
                           @click="reviewCurrentEvent">
                             <component :is="IconMap.ChatDotRound" style="width:16px;" />智能复核
                         </button>
                         <p class="ed-action-hint">带入证据和复核问题，在 Traffic 智能体中确认发送。</p>
                         <button class="ed-act-btn smart-review" :disabled="!currentEvent.video_path"
                           :title="currentEvent.video_path ? '在仿真工厂中重建事件录像' : '该记录没有视频，暂不可进行3D仿真'"
                           @click="simulateCurrentEvent">
                             <component :is="IconMap.Cpu" style="width:16px;" />3D仿真
                         </button>
                         <p class="ed-action-hint">带入事件录像，后台生成三维回放并突出事件目标。</p>
                     </div>

                     <!-- 右：信息面板 -->
                     <div class="ed-right">
                         <!-- 信息网格 -->
                         <div class="ed-info-grid">
                             <div class="ed-info-item">
                                 <div class="ed-info-label">触发时间</div>
                                 <div class="ed-info-val">{{ formatTime(currentEvent.timestamp) }}</div>
                             </div>
                             <div class="ed-info-item">
                                 <div class="ed-info-label">所属设备</div>
                                 <div class="ed-info-val">{{ currentEvent.location || currentEvent.device_id || '—' }}</div>
                             </div>
                             <div class="ed-info-item">
                                 <div class="ed-info-label">平均车速</div>
                                 <div class="ed-info-val">
                                     {{ currentEvent.meta_data?.stats?.avg_speed ?? '—' }}
                                     <small v-if="currentEvent.meta_data?.stats?.avg_speed"> km/h</small>
                                 </div>
                             </div>
                             <div class="ed-info-item">
                                 <div class="ed-info-label">严重程度</div>
                                 <div class="ed-info-val" :class="currentEvent.type === 'danger' ? 'danger' : 'warn'">
                                     {{ currentEvent.type === 'danger' ? '高危' : currentEvent.type === 'warning' ? '中等' : '低' }}
                                 </div>
                             </div>
                             <div class="ed-info-item">
                                 <div class="ed-info-label">当前状态</div>
                                 <div class="ed-info-val">
                                     <span class="ed-status-pill sm" :class="currentEvent.status || 'pending'">
                                         {{ { confirmed: '已确认', ignored: '已忽略', pending: '待处理' }[currentEvent.status || 'pending'] }}
                                     </span>
                                 </div>
                             </div>
                         </div>

                         <!-- 分割线 -->
                         <div class="ed-divider"></div>

                         <!-- 操作区 -->
                         <div class="ed-action-section">
                             <div class="ed-action-title">事件处理</div>
                             <template v-if="!currentEvent.status || currentEvent.status === 'pending'">
                                 <div class="ed-action-btns">
                                     <button class="ed-act-btn confirm" :disabled="actionLoading" @click="handleEventAction('confirm')">
                                         <component :is="IconMap.Check" style="width:15px;" />
                                         确认处理
                                     </button>
                                     <button class="ed-act-btn ignore" :disabled="actionLoading" @click="handleEventAction('ignore')">
                                         <component :is="IconMap.Close" style="width:15px;" />
                                         标记忽略
                                     </button>
                                 </div>
                                 <p class="ed-action-hint">确认后将标记为已处理，忽略后将不计入待处理统计。</p>
                             </template>
                             <template v-else>
                                 <div class="ed-processed-banner" :class="currentEvent.status">
                                     <component :is="currentEvent.status === 'confirmed' ? IconMap.Check : IconMap.Close" style="width:18px;" />
                                     {{ currentEvent.status === 'confirmed' ? '此事件已被确认处理' : '此事件已被标记忽略' }}
                                 </div>
                                 <button class="ed-act-btn ghost" @click="showEventDetail = false">关闭</button>
                             </template>
                         </div>
                     </div>
                 </div>

             </div>
         </div>
      </transition>

      <!-- MATRIX MODAL -->
      <transition name="fade">
        <div class="matrix-modal" v-if="showMatrix" @click.self="showMatrix = false">
            <div class="mm-content">
                <div class="mm-header">
                    <div class="mm-title">
                        <component :is="IconMap.FullScreen" style="width:28px;" /> 全景监控矩阵 (100% COVERAGE)
                    </div>
                    <div class="mm-close" @click="showMatrix = false">CLOSE X</div>
                </div>
                <div class="mm-grid">
                    <div class="mm-item" v-for="d in devices" :key="d.id" :class="{ 'active': d.status === 'online', 'offline': d.status === 'offline' }">
                        <!-- Use same video source logic -->
                        <img v-if="d.status === 'online'" :src="getVideoSrc(d.id)" class="mm-video" />
                        <div v-else class="mm-placeholder">SIGNAL LOST</div>
                        
                        <div class="mm-overlay">
                            <div class="mm-tag">{{ d.name }}</div>
                            <div class="mm-on-wall" v-if="isOnWall(d.id)">ON MAIN WALL</div>
                            <div class="mm-status" :class="d.status">
                                <span class="live-dot" v-if="d.status==='online'"></span> {{ d.ip }}
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
      </transition>
   </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, reactive, nextTick, computed } from 'vue';
import * as Icons from '@element-plus/icons-vue';
import * as echarts from 'echarts';
import { useRouter } from 'vue-router';
import axios from 'axios';
import { VIOLATION_TYPES, violationValues } from '../constants/trafficEvents';
import { FrameOverlays, passesDetectionThreshold } from '../utils/frameOverlays';
import EvidenceVideo from './media/EvidenceVideo.vue';
import { eventSimulationLocation } from '../api/eventSimulation';

// --- State ---
const pendingCount = ref(0);
const fallbackTodayFlow = ref(0);
const latestFlowRate = ref(0);
const statsClock = ref(Date.now());

const router = useRouter();

// Overlay Canvas Refs
const overlayCanvases = ref<HTMLCanvasElement[]>([]);
const frameOverlays = new FrameOverlays();
const setOverlayRef = (el: any, idx: number) => {
    if (el) overlayCanvases.value[idx] = el;
};

// Filter State & Logic - REMOVED as map is removed
// const activeFilter = ref('ALL');
// let setFilter = (f: string) => { activeFilter.value = f; };

// Navigate to full list
const viewAllEvents = () => {
    router.push({ path: '/data-center', query: { tab: 'events' } });
};

const formatTime = (t: any) => t; // Pass through

// Event Modal Logic
const showEventDetail = ref(false);
const currentEvent = ref<any>({});
const actionLoading = ref(false);

const openEventDetail = (ev: any) => {
    currentEvent.value = { ...ev };
    showEventDetail.value = true;
};

const reviewCurrentEvent = () => {
    const id = Number(currentEvent.value.id);
    if (!Number.isSafeInteger(id) || id <= 0) return;
    void router.push({ path: '/agent/traffic', query: { reviewEvent: String(id) } });
};

const simulateCurrentEvent = () => {
    const id = Number(currentEvent.value.id);
    if (!currentEvent.value.video_path || !Number.isSafeInteger(id) || id <= 0 || id > 2147483647) return;
    showEventDetail.value = false;
    void router.push(eventSimulationLocation(id));
};

const handleEventAction = async (action: 'confirm' | 'ignore') => {
    const id = currentEvent.value.id;
    if (!id) return;
    actionLoading.value = true;
    try {
        const res = await axios.patch(`/api/v1/events/${id}/${action}`);
        const updated = res.data;
        // 首页只展示待处理，处理后从列表移除
        events.value = events.value.filter((e: any) => e.id !== id);
        currentEvent.value = { ...currentEvent.value, status: updated.status };
        pendingCount.value = events.value.length;
    } catch (e) {
        console.error('[Dashboard] Event action failed:', e);
    } finally {
        actionLoading.value = false;
    }
};

const goToMonitor = (id: string | number) => {
   router.push({ path: '/monitor', query: { cam: id } });
};

const IconMap = Icons as any;
const ALL_DEVICES = '__all__';
const selectedMetricCameraId = ref(ALL_DEVICES);
const trendChartRef = ref(null);
const radarChartRef = ref(null);
let trendChart: any = null;
let radarChart: any = null;
let lastRadarUpdate = 0;

const devices = ref<any[]>([]);

interface CameraMetricSnapshot {
    count: number;
    todayFlow: number;
    stoppedCount: number;
    stoppedRatio: number;
    trafficState: string;
    congestion: number;
    flowScope: 'camera' | 'system';
    analyticsConfigured: boolean;
    dataStatus: string;
    updatedAt: number;
}

const cameraStatsById = reactive<Record<string, CameraMetricSnapshot>>({});

const translateTrafficState = (value: unknown) => {
    const normalized = String(value || '');
    return ({ Free: '畅通', Busy: '缓行', Jam: '拥堵' } as Record<string, string>)[normalized]
        || normalized
        || '暂无数据';
};

const isFreshSnapshot = (snapshot?: CameraMetricSnapshot) => Boolean(
    snapshot && snapshot.dataStatus === 'ok' && statsClock.value - snapshot.updatedAt <= 10000
);

const selectedMetricDevice = computed(() => devices.value.find(
    (device: any) => String(device.id) === selectedMetricCameraId.value
));

const freshCameraSnapshots = computed(() => devices.value
    .filter((device: any) => device.status === 'online')
    .map((device: any) => cameraStatsById[String(device.id)])
    .filter((snapshot): snapshot is CameraMetricSnapshot => isFreshSnapshot(snapshot))
);

const coreMetrics = computed(() => {
    if (selectedMetricCameraId.value === ALL_DEVICES) {
        const snapshots = freshCameraSnapshots.value;
        const activeCount = snapshots.length;
        const currentVehicles = snapshots.reduce((sum, item) => sum + item.count, 0);
        const knownSnapshots = devices.value
            .map((device: any) => cameraStatsById[String(device.id)])
            .filter((item): item is CameraMetricSnapshot => Boolean(item));
        const cameraFlows = knownSnapshots.filter(item => item.flowScope === 'camera');
        const systemFlows = knownSnapshots.filter(item => item.flowScope === 'system');
        const todayFlow = cameraFlows.length
            ? cameraFlows.reduce((sum, item) => sum + item.todayFlow, 0)
            : systemFlows.length
                ? Math.max(...systemFlows.map(item => item.todayFlow), 0)
                : knownSnapshots.length ? 0 : fallbackTodayFlow.value;
        const congestedCameras = snapshots.filter(item => item.trafficState === '拥堵').length;
        return [
            { label: '活跃设备', value: `${activeCount}/${devices.value.length}`, icon: IconMap.Connection, color: activeCount ? 'text-green' : 'text-red' },
            { label: '当前观测车辆', value: currentVehicles, icon: IconMap.Van, color: 'text-purple' },
            { label: '今日通行量', value: todayFlow, icon: IconMap.DataLine, color: 'text-blue' },
            { label: '拥堵摄像头', value: congestedCameras, unit: '处', icon: IconMap.Warning, color: congestedCameras ? 'text-red' : 'text-green' },
        ];
    }

    const device = selectedMetricDevice.value;
    const snapshot = cameraStatsById[selectedMetricCameraId.value];
    const fresh = isFreshSnapshot(snapshot);
    const analyticsReady = Boolean(snapshot?.analyticsConfigured);
    const status = device?.status !== 'online'
        ? '离线'
        : fresh ? '在线' : snapshot ? '数据中断' : '等待数据';
    const stoppedLabel = fresh && analyticsReady && snapshot.count > 0
        ? `交通状态 · 停滞 ${snapshot.stoppedCount} 辆 (${Math.round(snapshot.stoppedRatio * 100)}%)`
        : '交通状态';
    return [
        { label: '设备状态', value: status, icon: IconMap.Connection, color: status === '在线' ? 'text-green' : 'text-red' },
        { label: '当前观测车辆', value: fresh && analyticsReady ? snapshot.count : '-', icon: IconMap.Van, color: 'text-purple' },
        { label: '今日通行量', value: analyticsReady ? snapshot?.todayFlow ?? 0 : '-', icon: IconMap.DataLine, color: 'text-blue' },
        { label: stoppedLabel, value: fresh ? snapshot.trafficState : '暂无数据', icon: IconMap.Odometer, color: !analyticsReady || snapshot?.trafficState === '缓行' ? 'text-orange' : snapshot?.trafficState === '拥堵' ? 'text-red' : 'text-green' },
    ];
});

// 从数据库加载设备列表
async function loadDevices() {
  try {
    const resp = await axios.get('/api/v1/devices/');
    devices.value = resp.data || [];
    if (
      selectedMetricCameraId.value !== ALL_DEVICES
      && !devices.value.some((device: any) => String(device.id) === selectedMetricCameraId.value)
    ) {
      selectedMetricCameraId.value = ALL_DEVICES;
    }
    // 用加载的设备重建 camFeeds（最多4路）
    camFeeds.value = devices.value.slice(0, 4).map((d: any) => ({
      ...d,
      ip: d.ip_address,
      src: d.status === 'online' ? getVideoSrc(d) : '',
      detections: [],
      lastDetect: 0,
      latency: 0,
      frameData: '',
    }));
  } catch (e) {
    console.error('[Dashboard] Failed to load devices:', e);
  }
}

const showMatrix = ref(false);
const nextSlot = ref(0); // Index 0-3 to replace next

// 从设备配置获取视频源
// 优先使用数据库中配置的 video_path（用 /videos/ 前缀映射到 public 目录）
// 若没有配置则按设备序号尝试 demo 文件
const getVideoSrc = (d: any) => {
    if (d.video_path) {
        const normalizedPath = String(d.video_path).replace(/\\/g, '/');
        const filename = normalizedPath.split('/').pop() || '';
        const encodedFilename = encodeURIComponent(filename);
        // 设备管理上传的视频由主后端 /uploads 挂载；仓库内置演示视频
        // 仍由 Vite 的 /videos 目录提供。
        if (normalizedPath.includes('uploads/device_videos/')) {
            return `/uploads/device_videos/${encodedFilename}`;
        }
        return `/videos/${encodedFilename}`;
    }
    // 按设备顺序尝试 demo 文件
    const idx = (typeof d.id === 'number' ? d.id : parseInt(d.id) || 1);
    return `/videos/demo${(idx % 4) || 4}.mov`;
};

// Define interface for clarity
interface CamFeed {
    id: string | number;
    name: string;
    ip: string;
    status: string;
    src: string;
    stats?: any;
    detections?: any[];
    lastDetect?: number;
    latency?: number;
    model?: string;
    frameData?: string; // SSR Image Data
}

const camFeeds = ref<CamFeed[]>([]);  // 由 loadDevices() 初始化

const selectDevice = (d: any) => {
   // Check if already on wall
   const existingIdx = camFeeds.value.findIndex(c => String(c.id) === String(d.id));
   if(existingIdx !== -1) {
       // Toggle Off: Remove from wall (reset to full placeholder object)
       camFeeds.value[existingIdx] = { id: 0, name: 'NO SIGNAL', src: '', ip: '', status: 'offline' };
       return;
   }

   // Find first empty slot (id === 0)
   let slot = camFeeds.value.findIndex(c => c.id === 0);
   
   // If no empty slot, use round-robin pointer
   if (slot === -1) {
       slot = nextSlot.value;
       nextSlot.value = (slot + 1) % 4;
   }

   // If offline, src is empty -> triggers NO SIGNAL view
    camFeeds.value[slot] = {
        ...d,
        ip: d.ip_address || d.ip,
        src: d.status === 'online' ? getVideoSrc(d) : '',
        stats: cameraStatsById[String(d.id)],
    };
};

const isOnWall = (id: string | number) => camFeeds.value.some(c => String(c.id) === String(id));

// Mock Events
const events = ref<any[]>([]);

// An event is published immediately, while its post-event footage is still
// being collected and encoded. Retry the same URL with cache busting so an
// initial 404 does not leave the video element permanently stuck at 0:00.
const eventVideoRetries = new WeakMap<HTMLVideoElement, number>();
const retryEventVideo = (event: Event) => {
    const video = event.currentTarget as HTMLVideoElement;
    const attempt = eventVideoRetries.get(video) ?? 0;
    if (attempt >= 40) return;
    eventVideoRetries.set(video, attempt + 1);
    window.setTimeout(() => {
        if (!video.isConnected) return;
        const source = video.dataset.eventVideoSource || video.getAttribute('src');
        if (!source) return;
        video.dataset.eventVideoSource = source;
        const retryUrl = new URL(source, window.location.href);
        retryUrl.searchParams.set('_clip_retry', String(Date.now()));
        video.src = retryUrl.toString();
        video.load();
    }, 3000);
};
const markEventVideoReady = (event: Event) => {
    eventVideoRetries.delete(event.currentTarget as HTMLVideoElement);
};

const loadViolationStats = async () => {
   try {
       const res = await axios.get('/api/v1/events/stats');
       const v = res.data.violation_counts || {};
       if (radarChart) {
           const dataValues = violationValues(v);
           const maxVal = Math.max(...dataValues, 10);
           radarChart.setOption({
               radar: { indicator: VIOLATION_TYPES.map(item => ({
                   name: item.shortName,
                   max: maxVal * 1.2,
               }))},
               series: [{ data: [{ value: dataValues, name: '违规统计' }] }],
           });
       }
   } catch (e) { console.error('[Dashboard] loadViolationStats failed', e); }
};

const loadDashboardEvents = async () => {
   try {
       const res = await axios.get('/api/v1/events/', { params: { page: 1, page_size: 50, status: 'pending' } });
       const items = res.data.items || res.data || [];
       events.value = (items as any[])
           .sort((a: any, b: any) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime());
       pendingCount.value = events.value.length;
   } catch (e) { console.error("Failed to fetch events", e); }
};

// Helper for Color Class
const getCongestionClass = (level: string) => {
    if(level === 'Free' || level === '畅通') return 'text-green';
    if(level === 'Busy' || level === '缓行') return 'text-orange';
    if(level === 'Jam' || level === '拥堵') return 'text-red';
    return '';
};

const replayInSim = (ev: any) => {
  alert(`Synching event "${ev.title}" to Digital Twin Engine...`);
};

const initCharts = () => {
    // Trend Chart - Traffic Flow (Cyberpunk Line)
    if(trendChartRef.value) {
       trendChart = echarts.init(trendChartRef.value);
       trendChart.setOption({
            backgroundColor: 'transparent',
            tooltip: {
                trigger: 'axis',
                backgroundColor: 'rgba(5,14,30,0.95)',
                borderColor: 'rgba(0,234,255,0.3)',
                textStyle: { color: '#e2e8f0', fontSize: 12 },
                axisPointer: { lineStyle: { color: 'rgba(0,234,255,0.3)' } }
            },
            grid: { top: 12, bottom: 22, left: 36, right: 12 },
            xAxis: {
                type: 'category',
                data: [],
                axisLine: { lineStyle: { color: 'rgba(0,234,255,0.15)' } },
                axisLabel: { color: '#334155', fontSize: 10 },
                axisTick: { show: false },
                splitLine: { show: false }
            },
            yAxis: {
                type: 'value',
                splitLine: { lineStyle: { color: 'rgba(0,234,255,0.07)', type: 'dashed' } },
                axisLabel: { color: '#334155', fontSize: 10 },
                axisLine: { show: false }
            },
            series: [{
                type: 'line',
                data: [],
                smooth: 0.4,
                symbol: 'circle', symbolSize: 4, showSymbol: false,
                lineStyle: { width: 2.5, color: '#00eaff', shadowColor: 'rgba(0,234,255,0.35)', shadowBlur: 8 },
                itemStyle: { color: '#00eaff', borderColor: '#fff', borderWidth: 1 },
                areaStyle: {
                    color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                        { offset: 0, color: 'rgba(0,234,255,0.25)' },
                        { offset: 0.7, color: 'rgba(0,234,255,0.04)' },
                        { offset: 1, color: 'rgba(0,0,0,0)' }
                    ])
                }
            }]
       });
    }

    // Radar Chart (Violation Types) - 与实际检测能力一致
    if(radarChartRef.value) {
       radarChart = echarts.init(radarChartRef.value);
       radarChart.setOption({
           backgroundColor: 'transparent',
           radar: {
               indicator: VIOLATION_TYPES.map(item => ({
                   name: item.shortName,
                   max: 100,
               })),
               shape: 'polygon',
               splitNumber: 4,
               radius: '65%',
               center: ['50%', '55%'],
               axisName: {
                   color: '#00eaff',
                   fontSize: 10,
                   textShadowColor: '#00eaff',
                   textShadowBlur: 5,
                   fontWeight: 'bold'
               },
               splitArea: {
                   show: true,
                   areaStyle: {
                       color: ['rgba(0,234,255,0.05)', 'rgba(0,0,0,0)']
                   }
               },
               splitLine: {
                   lineStyle: {
                       color: 'rgba(0,234,255,0.2)',
                       type: 'dashed'
                   }
               },
               axisLine: { lineStyle: { color: 'rgba(0,234,255,0.2)' } }
           },
           series: [{
               type: 'radar',
               data: [
                   {
                       value: [0, 0, 0, 0],
                       name: 'Violations',
                       symbol: 'circle',
                       symbolSize: 4,
                       itemStyle: { color: '#fff', borderColor: '#00eaff', borderWidth: 2 },
                       lineStyle: { width: 2, color: '#00eaff', shadowColor:'#00eaff', shadowBlur:10 },
                       areaStyle: {
                           color: new echarts.graphic.LinearGradient(0, 0, 1, 1, [
                               { offset: 0, color: 'rgba(0, 234, 255, 0.6)' },
                               { offset: 1, color: 'rgba(0, 234, 255, 0.1)' }
                           ])
                       }
                   }
               ]
           }]
       });
    }
};

let statsInterval: any = null;
let chartUpdateInterval: ReturnType<typeof setInterval> | null = null;
const handleResize = () => {
   trendChart?.resize();
   radarChart?.resize();
};

const loadFlowHistory = async () => {
    try {
        const res = await axios.get('/api/v1/stats/flow');
        const d = res.data as any;
        if (!trendChart) return;
        // prefer minute-level recent data, fall back to hourly
        const source: any[] = d.has_data
            ? (d.recent.length ? d.recent : d.hourly)
            : [];
        trendChart.setOption({
            xAxis: { data: source.map((r: any) => r.time) },
            series: [{ data: source.map((r: any) => r.value) }],
        });
        fallbackTodayFlow.value = Number(d.today_total) || 0;
    } catch (e) {
        // no stats yet — leave chart empty
    }
};

onMounted(async () => {
   initCharts();
   window.addEventListener('resize', handleResize);

   // 先加载设备（填充 camFeeds），再连 WebSocket，避免竞态丢帧
   await loadDevices();

   // Init stats
   loadDashboardEvents();
   loadViolationStats();
   loadFlowHistory();

   // 更新兜底总流量，并让摄像头数据超时状态及时反映到卡片。
   statsInterval = setInterval(async () => {
       statsClock.value = Date.now();
       loadViolationStats();
       try {
           const res = await axios.get('/api/v1/stats/flow');
           const d = res.data;
           fallbackTodayFlow.value = Number(d.today_total) || 0;
       } catch (_) {}
   }, 3000);

   // Valid Interval for Chart Updates (1 sec)
   chartUpdateInterval = setInterval(() => {
       updateChartsGlobal();
   }, 1000);

   // Start WebSocket connection（此时 camFeeds 已就绪）
   setupWebSocket();
});

// Append real-time flow point to trend chart
let _smoothedFlow = 0;  // EMA 平滑值
const updateChartsGlobal = () => {
   if (!trendChart) return;

   const rawVal = latestFlowRate.value;
   if (rawVal === 0) return;

   // 指数移动平均平滑（α=0.15，越小越平滑）
   _smoothedFlow = _smoothedFlow === 0 ? rawVal : _smoothedFlow * 0.85 + rawVal * 0.15;
   const flowVal = Math.round(_smoothedFlow);

   const nowStr = new Date().toTimeString().split(' ')[0];
   const opt = trendChart.getOption() as any;
   let cats = opt.xAxis[0].data as string[];
   let vals = opt.series[0].data as number[];

   if (cats.length > 0 && cats[cats.length - 1] === nowStr) return;

   if (cats.length > 60) { cats = cats.slice(-60); vals = vals.slice(-60); }
   cats.push(nowStr);
   vals.push(flowVal);

   trendChart.setOption({
       xAxis: { data: cats },
       series: [{ data: vals }]
   });
};

// WebSocket Handling
let ws: WebSocket | null = null;
let wsReconnectTimer: ReturnType<typeof setTimeout> | null = null;
let componentDisposed = false;
const clientId = 'dashboard_' + Math.random().toString(36).substring(7);
const wsStatus = ref('Disconnected');

// Connection Strategies to Try
const strategies = [
    // 1. Vite Proxy (Preferred for Dev)
    { protocol: window.location.protocol === 'https:' ? 'wss' : 'ws', host: window.location.host, path: '/ws/' },
    // 2. Direct IPv4 (Robust on Windows)
    { protocol: 'ws', host: '127.0.0.1:8002', path: '/ws/' },
    // 3. Direct Localhost (Fallback)
    { protocol: 'ws', host: 'localhost:8002', path: '/ws/' }
];

let strategyIdx = 0;

const clearDetectionOverlays = () => {
    frameOverlays.clear();
    overlayCanvases.value.forEach((canvas) => {
        const ctx = canvas?.getContext('2d');
        if (canvas && ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
    });
};

const setupWebSocket = () => {
    if (componentDisposed) return;
    if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) {
        return;
    }
    if (wsReconnectTimer) {
        clearTimeout(wsReconnectTimer);
        wsReconnectTimer = null;
    }
    // Pick strategy
    const strat = strategies[strategyIdx];
    // Construct URL
    const wsUrl = `${strat.protocol}://${strat.host}${strat.path}${clientId}`;
    
    wsStatus.value = `Connecting (${strategyIdx + 1}/${strategies.length})...`;
    console.log(`[WS] Attempting Strategy ${strategyIdx+1}: ${wsUrl}`);
    
    try {
        ws = new WebSocket(wsUrl);
    } catch (e) {
        console.error("WS Init Error", e);
        tryNextStrategy();
        return;
    }
    
    ws.onopen = () => {
        console.log(`[WS] Connected using Strategy ${strategyIdx+1}`);
        wsStatus.value = 'Connected';
    };
    
    ws.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);
            if (data.type === 'detection_update' || data.type === 'frame_update') {
               handleDetectionUpdate(data);
            }
        } catch(e) { console.error("WS Parse Error", e); }
    };
    
    ws.onerror = (e) => {
        console.error("WS Error:", e);
        // Dont set status to Error immediately, try next
    };
    
    ws.onclose = (e) => {
        console.log('WS Closed', e);
        ws = null;
        clearDetectionOverlays();
        if (componentDisposed) return;
        if (wsStatus.value !== 'Connected') {
             // If we never connected, try next strategy
             tryNextStrategy();
        } else {
             // We were connected, but lost it. Retry same strategy after delay
             wsStatus.value = 'Disconnected';
             wsReconnectTimer = setTimeout(setupWebSocket, 3000);
        }
    };
};

const tryNextStrategy = () => {
    if (componentDisposed) return;
    strategyIdx++;
    if (strategyIdx >= strategies.length) {
        strategyIdx = 0; // Loop back or stop
        wsStatus.value = 'Failed (Retrying...)';
        wsReconnectTimer = setTimeout(setupWebSocket, 5000); // Wait longer before full retry
    } else {
        wsReconnectTimer = setTimeout(setupWebSocket, 500); // Try next quickly
    }
};

const normalizeCameraStats = (stats: any, timestamp?: number): CameraMetricSnapshot => ({
    count: Number(stats?.count) || 0,
    todayFlow: Number(stats?.today_flow) || 0,
    stoppedCount: Number(stats?.stopped_count) || 0,
    stoppedRatio: Math.max(0, Math.min(1, Number(stats?.stopped_ratio) || 0)),
    trafficState: translateTrafficState(stats?.traffic_state ?? stats?.level),
    congestion: Number(stats?.congestion) || 0,
    flowScope: stats?.flow_scope === 'system' ? 'system' : 'camera',
    analyticsConfigured: stats?.analytics_configured !== false,
    dataStatus: stats?.data_status || 'ok',
    updatedAt: timestamp ? timestamp * 1000 : Date.now(),
});

const handleDetectionUpdate = (data: any) => {
    // Match cam_id (device DB id, may be int or string) to camFeeds slot
    // eslint-disable-next-line eqeqeq
    const idx = camFeeds.value.findIndex(c => c.id == data.cam_id);

    // 摄像头统计独立保存；全局卡片从各摄像头快照汇总，避免最后写入者覆盖。
    let normalizedStats: CameraMetricSnapshot | undefined;
    if (data.stats) {
        normalizedStats = normalizeCameraStats(data.stats, Number(data.timestamp));
        cameraStatsById[String(data.cam_id)] = normalizedStats;
        latestFlowRate.value = Number(data.stats.flow_rate) || latestFlowRate.value;
        statsClock.value = Date.now();
    }

    if (data.latest_events && data.latest_events.length > 0) {
        let added = 0;
        data.latest_events.forEach((ne: any) => {
            const isPending = !ne.status || ne.status === 'pending';
            if (!events.value.find((e: any) => e.id === ne.id)) {
                ne.location = ne.location || data.cam_name || String(data.cam_id);
                ne.status = ne.status || 'pending';
                if (isPending) {
                    events.value.unshift(ne);
                    added++;
                }
            }
        });
        if (added > 0) {
            events.value.sort((a: any, b: any) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime());
            if (events.value.length > 50) events.value = events.value.slice(0, 50);
            pendingCount.value = events.value.length;
        }
    }

    // ── 以下依赖 cam 匹配 ──
    if (idx === -1) return;
    const cam = camFeeds.value[idx];

    // 1. Update video frame (skip if paused)
    if (data.image && !cam.paused) {
        frameOverlays.remember(cam.id, data);
        camFeeds.value[idx] = { ...cam, frameData: data.image };
        // Identical encoded images may not produce another DOM load event.
        const image = overlayCanvases.value[idx]?.parentElement?.querySelector('img.vg-video') as HTMLImageElement;
        if (image?.complete && image.currentSrc === data.image) paintCameraOverlay(idx, image);
    }

    // 3. Update per-camera stats
    if (data.stats && normalizedStats) {
        camFeeds.value[idx] = {
            ...camFeeds.value[idx],
            model: data.model_type || cam.model,
            latency: data.timestamp ? Math.max(0, Math.floor((Date.now() / 1000 - data.timestamp) * 1000)) : 0,
            stats: normalizedStats,
        };

        // 4. Update radar chart (4 violation types)
        const radarNow = performance.now();
        if (data.stats.violations && radarChart && radarNow - lastRadarUpdate >= 250) {
            lastRadarUpdate = radarNow;
            const v = data.stats.violations;
            const dataValues = violationValues(v);
            const maxVal = Math.max(...dataValues, 10);
            radarChart.setOption({
                radar: { indicator: VIOLATION_TYPES.map(item => ({
                    name: item.shortName,
                    max: maxVal * 1.2,
                }))},
                series: [{ data: [{ value: dataValues, name: '违规统计' }] }],
            });
        }
    }

};

function paintCameraOverlay(idx: number, image: HTMLImageElement) {
    const cam = camFeeds.value[idx];
    if (!cam) return;
    const frame = frameOverlays.get(cam.id, image.currentSrc || image.src);
    drawDetectionsOverlay(idx, frame?.detections || [], frame?.detection_settings,
        Number(frame?.image_width) || 640, Number(frame?.image_height) || 360);
}

// [Scheme B] Helper to Draw Detections
const drawDetectionsOverlay = (
    camIdx: number,
    detections: any[],
    profile?: any,
    srcW = 640,
    srcH = 360,
) => {
    const canvas = overlayCanvases.value[camIdx];
    if (!canvas) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    // Get display dimensions
    const rect = canvas.getBoundingClientRect();
    // Match canvas internal resolution to display resolution for crisp drawing
    if (canvas.width !== rect.width || canvas.height !== rect.height) {
        canvas.width = rect.width;
        canvas.height = rect.height;
    }

    // Clear previous frame
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Uniform scale to preserve aspect ratio (matching object-fit: contain)
    const scale = Math.min(canvas.width / srcW, canvas.height / srcH);
    const renderW = srcW * scale;
    const renderH = srcH * scale;
    const offsetX = (canvas.width - renderW) / 2;
    const offsetY = (canvas.height - renderH) / 2;

    detections.forEach((det: any) => {
        // det: [x1, y1, x2, y2, conf, label] (Wait, check perception.py format)
        // Perception returns: {'track_id': tid, 'bbox': [x1,y1,x2,y2], 'class': cls, 'conf': score} IF tracking
        // OR [x1,y1,x2,y2, score, cls] if raw? 
        // streamer.py sends `final_detections` which comes from `tracker.update`
        // tracker.update returns List[Dict] with keys: track_id, bbox, class, conf
        
        // Let's handle both formats just in case
        let x1, y1, x2, y2, cls, score, trackId;
        
        if (Array.isArray(det)) {
             // Raw array: [x1, y1, x2, y2, conf, class]
             x1 = det[0]; y1 = det[1]; x2 = det[2]; y2 = det[3];
             cls = det[5];
             score = Number(det[4] || 0);
        } else {
             // Dict (Tracker output)
             [x1, y1, x2, y2] = det.bbox;
             cls = det.class_name ?? det.class ?? det.label ?? 'object';
             score = Number(det.score ?? det.conf ?? 0);
             trackId = det.track_id;
        }

        if (profile?.visible_classes && !profile.visible_classes.includes(cls)) return;
        const threshold = Number(profile?.class_thresholds?.[cls] ?? 0);
        if (!passesDetectionThreshold(det, score, threshold)) return;

        const labelParts: string[] = [];
        if (profile?.show_labels !== false) labelParts.push(String(cls));
        if (profile?.show_confidence !== false) labelParts.push(`${(score * 100).toFixed(0)}%`);
        if (profile?.show_track_id && trackId !== undefined) labelParts.push(`#${trackId}`);
        const label = labelParts.join(' ');
        const color = profile?.class_colors?.[cls] || '#00eaff';

        // Scale coordinates with uniform scale + letterbox offsets
        const sx1 = offsetX + x1 * scale;
        const sy1 = offsetY + y1 * scale;
        const sw = (x2 - x1) * scale;
        const sh = (y2 - y1) * scale;

        // Draw Box
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.strokeRect(sx1, sy1, sw, sh);

        // Draw Label Background
        if (label) {
            ctx.font = 'bold 12px Consolas';
            const textWidth = ctx.measureText(label).width;
            ctx.fillStyle = color;
            ctx.fillRect(sx1, sy1 - 18, textWidth + 8, 18);
            ctx.fillStyle = '#000';
            ctx.fillText(label, sx1 + 4, sy1 - 4);
        }
    });
};

onUnmounted(() => { // Clean up
  componentDisposed = true;
  frameOverlays.clear();
  if(statsInterval) clearInterval(statsInterval);
  if(chartUpdateInterval) clearInterval(chartUpdateInterval);
  if(wsReconnectTimer) clearTimeout(wsReconnectTimer);
  window.removeEventListener('resize', handleResize);
  if(ws) {
    ws.onclose = null;
    ws.onerror = null;
    ws.close(1000, 'dashboard disposed');
    ws = null;
  }
});
</script>

<style scoped>
.dash-container { display: flex; flex-direction: column; height: calc(100vh - 80px); padding: 20px; box-sizing: border-box; gap: 20px; color: #fff; overflow: hidden; }

/* =====================================================
   DASHBOARD — UNIFIED THEME STYLESHEET
   Primary accent : #00eaff  (cyan)
   Secondary      : #0080ff  (blue)
   Success/Online : #22c55e
   Warning        : #faad14
   Danger         : #ff4d4f
   Panel bg       : rgba(8,20,44,0.6)
   Border         : rgba(0,234,255,0.18)
   ===================================================== */

.dash-container {
  display: flex; flex-direction: column;
  height: calc(100vh - 80px); padding: 16px 20px;
  box-sizing: border-box; gap: 16px;
  color: #e2e8f0; overflow: hidden;
}

/* ---- Layout ---- */
.main-area { flex: 1; display: flex; gap: 16px; min-height: 0; overflow: hidden; }
.col-side   { width: 300px; display: flex; flex-direction: column; gap: 14px; height: 100%; min-height: 0; }
.col-center {
  flex: 1; display: flex; flex-direction: column;
  background: rgba(0,40,100,0.45);
  border: 1px solid rgba(0,234,255,0.28);
  border-radius: 8px; padding: 6px;
  height: 100%; min-height: 0;
}

/* ---- Glass Panel ---- */
.glass-panel {
  background: rgba(15,50,110,0.72);
  border: 1px solid rgba(0,234,255,0.32);
  border-radius: 8px; overflow: hidden;
  display: flex; flex-direction: column;
  backdrop-filter: blur(12px);
  box-shadow: 0 4px 24px rgba(0,60,180,0.25), inset 0 1px 0 rgba(0,234,255,0.14);
  transition: border-color 0.2s, box-shadow 0.2s;
  position: relative; min-height: 0;
}
.glass-panel:hover {
  border-color: rgba(0,234,255,0.55);
  box-shadow: 0 4px 32px rgba(0,80,200,0.35), 0 0 25px rgba(0,234,255,0.12);
}
.flexible { flex: 1; min-height: 0; }
.chart-box { width: 100%; height: 100%; min-height: 150px; }
.fixed-h    { height: 180px; flex-shrink: 0; }
.fixed-h-lg { height: 250px; flex-shrink: 0; }

/* ---- Panel Header ---- */
.panel-header {
  height: 36px; flex-shrink: 0;
  background: linear-gradient(90deg, rgba(0,234,255,0.22) 0%, transparent 80%);
  border-bottom: 1px solid rgba(0,234,255,0.30);
  display: flex; align-items: center; padding: 0 14px; gap: 8px;
  color: #a0e4ff; font-weight: 700; font-size: 14px; letter-spacing: 0.8px;
}
.ph-icon {
  width: 16px; height: 16px; color: #00eaff;
  display: flex; align-items: center;
  filter: drop-shadow(0 0 4px rgba(0,234,255,0.6));
}
.ph-btn {
  cursor: pointer; color: #00eaff; width: 16px; height: 16px; transition: all 0.2s;
}
.ph-btn:hover { transform: scale(1.2); filter: drop-shadow(0 0 5px #00eaff); }

/* ---- 核心指标 ---- */
.core-metrics-header { justify-content: space-between; }
.metric-scope-select {
  width: 150px; min-width: 0; height: 25px;
  padding: 0 24px 0 8px;
  color: #d8f7ff; font-size: 11px;
  background: rgba(2, 20, 50, 0.82);
  border: 1px solid rgba(0,234,255,0.35); border-radius: 4px;
  outline: none; cursor: pointer;
}
.metric-scope-select:focus { border-color: #00eaff; box-shadow: 0 0 8px rgba(0,234,255,0.25); }
.metric-scope-select option { color: #e2e8f0; background: #081a36; }
.compact-stats {
  display: grid; grid-template-columns: 1fr 1fr; gap: 8px;
  padding: 10px 12px 12px;
}
.cs-item {
  position: relative; overflow: hidden;
  padding: 14px 12px 12px 16px;
  border-radius: 6px;
  background: rgba(0, 40, 90, 0.45);
  border: 1px solid rgba(0,180,255,0.18);
  display: flex; flex-direction: column; gap: 4px;
}
/* Left accent bar */
.cs-item::before {
  content: ''; position: absolute; left: 0; top: 0; bottom: 0;
  width: 3px; border-radius: 3px 0 0 3px;
}
.cs-item:nth-child(1)::before { background: #00eaff; box-shadow: 0 0 8px #00eaff; }
.cs-item:nth-child(2)::before { background: #a78bfa; box-shadow: 0 0 8px #a78bfa; }
.cs-item:nth-child(3)::before { background: #faad14; box-shadow: 0 0 8px #faad14; }
.cs-item:nth-child(4)::before { background: #ff4d4f; box-shadow: 0 0 8px #ff4d4f; }
/* Large background icon */
.cs-icon {
  position: absolute; right: 8px; top: 50%; transform: translateY(-50%);
  width: 32px; height: 32px; opacity: 0.12;
}
.cs-item:nth-child(1) .cs-icon { color: #00eaff; }
.cs-item:nth-child(2) .cs-icon { color: #a78bfa; }
.cs-item:nth-child(3) .cs-icon { color: #faad14; }
.cs-item:nth-child(4) .cs-icon { color: #ff4d4f; }

.cs-info { display: flex; flex-direction: column; gap: 3px; z-index: 1; }
.cs-val {
  font-size: 24px; font-weight: 800; color: #f1f5f9;
  font-family: 'Consolas', monospace; line-height: 1;
  min-width: 64px;
}
.cs-val small { font-size: 12px; color: #7ec8e3; margin-left: 2px; font-weight: 400; }
.cs-label { font-size: 12px; line-height: 1.25; color: #7ec8e3; font-weight: 600; letter-spacing: 0.5px; }

/* Accent value colors */
.text-blue   { color: #00eaff !important; }
.text-purple { color: #a78bfa !important; }
.text-orange { color: #faad14 !important; }
.text-red    { color: #ff4d4f !important; }
.text-green  { color: #22c55e !important; }

/* ---- Wall Header ---- */
.wall-header {
  height: 28px; display: flex; align-items: center; justify-content: flex-end;
  margin-bottom: 4px; padding: 0 8px;
}
.wh-control {
  font-size: 10px; color: #64748b;
  display: flex; align-items: center; gap: 10px;
  font-weight: 700; letter-spacing: 1px;
}
.ws-connected    { color: #22c55e; display: flex; align-items: center; gap: 5px; }
.ws-disconnected { color: #ff4d4f; display: flex; align-items: center; gap: 5px; }
.live-dot {
  width: 6px; height: 6px; border-radius: 50%;
  background: #00eaff; box-shadow: 0 0 8px #00eaff;
  animation: blink 1.2s ease-in-out infinite;
}
.live-text { color: #00eaff; font-size: 10px; font-weight: 800; letter-spacing: 2px; }

/* ---- Video Grid ---- */
.video-grid-large {
  flex: 1; display: grid;
  grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr;
  gap: 3px; height: 100%;
  background: rgba(0,234,255,0.05); border-radius: 4px; overflow: hidden;
}
.vg-item {
  position: relative; background: #041428;
  overflow: hidden; cursor: pointer; transition: all 0.25s;
}
.vg-item:hover { box-shadow: inset 0 0 0 2px #00eaff; z-index: 10; }
.vg-video { width: 100%; height: 100%; object-fit: contain; }
.vg-placeholder {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #2a6a9a; font-size: 12px; font-family: monospace; letter-spacing: 1px;
  background: #041428;
}

/* Corner brackets */
.vg-overlay {
  position: absolute; top: 0; left: 0; right: 0; bottom: 0;
  pointer-events: none; display: flex; flex-direction: column;
  justify-content: space-between; padding: 8px;
}
.vg-vignette {
  position: absolute; inset: 0;
  background: radial-gradient(circle, transparent 50%, rgba(0,8,20,0.65) 120%);
}
.vg-corner {
  position: absolute; width: 14px; height: 14px;
  border: 2px solid rgba(0,234,255,0.45); transition: all 0.25s;
}
.vg-item:hover .vg-corner { border-color: #00eaff; width: 22px; height: 22px; }
.tl { top: 6px; left: 6px;   border-right: none; border-bottom: none; }
.tr { top: 6px; right: 6px;  border-left: none;  border-bottom: none; }
.bl { bottom: 6px; left: 6px;  border-right: none; border-top: none; }
.br { bottom: 6px; right: 6px; border-left: none;  border-top: none; }

.vg-header { position: relative; z-index: 2; display: flex; justify-content: space-between; align-items: flex-start; }
.vg-tag {
  background: rgba(0,234,255,0.1);
  color: #00eaff; padding: 2px 8px; font-size: 11px; font-weight: 700;
  border-left: 2px solid #00eaff; letter-spacing: 0.5px; backdrop-filter: blur(2px);
}
.vg-rec {
  color: #ff4d4f; font-size: 10px; font-family: monospace; font-weight: 700;
  display: flex; align-items: center; gap: 4px;
  background: rgba(0,10,30,0.75); padding: 2px 6px; border-radius: 2px;
}
.rec-dot { width: 5px; height: 5px; border-radius: 50%; background: #ff4d4f; animation: blink 1s infinite; }
.vg-scanline {
  position: absolute; top: 0; left: 0; right: 0; height: 1px;
  background: rgba(0,234,255,0.25); animation: scan 5s linear infinite; opacity: 0.5;
}

/* Stats bar on video */
.vg-stats-bar {
  position: relative; z-index: 2; display: flex; gap: 14px;
  background: linear-gradient(90deg, rgba(0,8,20,0.85), rgba(0,8,20,0.5));
  padding: 4px 10px; border-radius: 3px; backdrop-filter: blur(4px);
  width: fit-content; border-top: 1px solid rgba(0,234,255,0.12);
}
.vs-item { display: flex; flex-direction: column; }
.vs-label { font-size: 8px; color: #475569; letter-spacing: 1px; margin-bottom: 1px; }
.vs-val   { font-size: 13px; font-weight: 700; color: #e2e8f0; font-family: 'Consolas', monospace; }
.vs-val small { font-size: 9px; color: #64748b; margin-left: 2px; }

/* ---- Device List ---- */
.device-list {
  overflow-y: auto; display: flex; flex-direction: column;
  gap: 2px; padding: 6px; flex: 1;
}
.device-list::-webkit-scrollbar { width: 3px; }
.device-list::-webkit-scrollbar-thumb { background: rgba(0,234,255,0.25); border-radius: 2px; }
.device-list::-webkit-scrollbar-track { background: transparent; }

.dev-item {
  display: flex; align-items: center; gap: 10px;
  padding: 7px 10px; border-radius: 5px; cursor: pointer;
  transition: all 0.18s;
  border: 1px solid transparent;
  background: transparent;
}
.dev-item:hover {
  background: rgba(0,234,255,0.05);
  border-color: rgba(0,234,255,0.15);
}
.dev-item.on-wall {
  background: linear-gradient(90deg, rgba(0,234,255,0.1), rgba(0,234,255,0.03));
  border-color: rgba(0,234,255,0.25);
}
.dev-icon { color: #334155; transition: color 0.2s; flex-shrink: 0; }
.dev-item.on-wall .dev-icon { color: #00eaff; filter: drop-shadow(0 0 4px rgba(0,234,255,0.7)); }
.icon-online { color: #22c55e; filter: drop-shadow(0 0 4px rgba(34,197,94,0.7)); }
.dev-info { flex: 1; display: flex; justify-content: space-between; align-items: center; min-width: 0; }
.dev-name { font-size: 14px; font-weight: 500; color: #a0d4ef; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dev-name-active { color: #e2e8f0 !important; }
.dev-ip { font-family: 'Consolas', monospace; font-size: 10px; color: #334155; }
.dev-online-count { font-size: 11px; font-weight: 700; color: #22c55e; }

.d-dot { width: 6px; height: 6px; border-radius: 50%; background: #1e293b; margin-left: auto; flex-shrink: 0; }
.d-dot.online { background: #22c55e; box-shadow: 0 0 6px #22c55e; }
.d-dot.maintenance { background: #faad14; }

/* ---- Event List ---- */
.event-list {
  flex: 1; overflow-y: auto; overflow-x: hidden;
  padding: 8px; display: flex; flex-direction: column; gap: 6px;
}
.event-list::-webkit-scrollbar { width: 3px; }
.event-list::-webkit-scrollbar-thumb { background: rgba(0,234,255,0.2); border-radius: 2px; }
.event-list::-webkit-scrollbar-track { background: transparent; }

.event-card {
  display: flex; align-items: center; gap: 10px;
  padding: 9px 10px;
  background: rgba(0, 30, 70, 0.55);
  border: 1px solid rgba(0,150,255,0.18);
  border-left: 3px solid rgba(0,150,255,0.5);
  border-radius: 6px; cursor: pointer; transition: all 0.18s;
}
.event-card:hover {
  background: rgba(0,234,255,0.04);
  border-color: rgba(0,234,255,0.2);
  border-left-color: rgba(0,234,255,0.5);
  transform: translateX(3px);
}
.event-card.danger  { border-left-color: #ff4d4f; }
.event-card.warning { border-left-color: #faad14; }
.event-card.danger:hover  { border-color: rgba(255,77,79,0.3);  border-left-color: #ff4d4f; }
.event-card.warning:hover { border-color: rgba(250,173,20,0.3); border-left-color: #faad14; }
.event-card.confirmed { opacity: 0.5; }
.event-card.ignored   { opacity: 0.3; }

/* Thumbnail */
.ev-thumb {
  width: 60px; height: 44px; flex-shrink: 0;
  background: rgba(0,30,70,0.7); border-radius: 4px;
  border: 1px solid rgba(0,180,255,0.2);
  overflow: hidden; display: flex; align-items: center; justify-content: center;
}
.ev-img { width: 100%; height: 100%; object-fit: cover; }
.ev-img-placeholder { color: #2a6a9a; }

.ev-main-col { flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 3px; min-width: 0; }
.ev-title    { font-size: 14px; font-weight: 700; color: #e2e8f0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ev-subtitle { font-size: 12px; color: #6db8d8; display: flex; gap: 4px; }
.ev-time     { color: #00bcd4; font-family: 'Consolas'; }
.ev-loc      { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 80px; }

.ev-status-col { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; flex-shrink: 0; }
.status-badge {
  font-size: 11px; padding: 2px 6px; border-radius: 4px; font-weight: 600;
  background: rgba(255,255,255,0.06); color: #475569;
  border: 1px solid rgba(255,255,255,0.08);
}
.status-badge.pending   { background: rgba(250,173,20,0.1);  color: #faad14; border-color: rgba(250,173,20,0.25); }
.status-badge.confirmed { background: rgba(34,197,94,0.1);   color: #22c55e; border-color: rgba(34,197,94,0.25); }
.status-badge.ignored   { background: rgba(71,85,105,0.1);   color: #64748b; border-color: rgba(71,85,105,0.2); }
.status-badge.lg        { font-size: 13px; padding: 4px 12px; border-radius: 6px; }

.alert-badge {
  margin-left: auto; min-width: 20px; height: 18px; border-radius: 9px;
  background: #ff4d4f; color: #fff; font-size: 10px; font-weight: 800;
  display: flex; align-items: center; justify-content: center; padding: 0 5px;
  animation: pulse-red 1.5s infinite;
}
@keyframes pulse-red {
  0%, 100% { box-shadow: 0 0 0 0 rgba(255,77,79,0.6); }
  50%       { box-shadow: 0 0 0 5px rgba(255,77,79,0); }
}

/* ---- Canvas Overlay ---- */
.overlay-canvas {
  position: absolute; top: 0; left: 0; width: 100%; height: 100%;
  pointer-events: none; z-index: 5;
}
.detection-layer { position: absolute; top:0; left:0; width:100%; height:100%; pointer-events:none; z-index:1; }

/* ---- Matrix Modal ---- */
.matrix-modal {
  position: fixed; inset: 0; z-index: 2000;
  background: rgba(0,6,16,0.88); backdrop-filter: blur(20px);
  display: flex; align-items: center; justify-content: center;
}
.mm-content {
  width: 90%; height: 90%; display: flex; flex-direction: column; gap: 20px;
  background: rgba(5,14,30,0.5); border: 1px solid rgba(0,234,255,0.18);
  border-radius: 10px; box-shadow: 0 0 60px rgba(0,0,0,0.8); padding: 28px;
}
.mm-header {
  display: flex; justify-content: space-between; align-items: center;
  border-bottom: 1px solid rgba(0,234,255,0.12); padding-bottom: 16px;
}
.mm-title {
  font-size: 18px; font-weight: 800; color: #e2e8f0;
  display: flex; align-items: center; gap: 14px; letter-spacing: 2px;
}
.mm-close {
  cursor: pointer; color: #64748b;
  display: flex; align-items: center; gap: 8px;
  border: 1px solid rgba(255,255,255,0.1);
  padding: 6px 16px; border-radius: 4px; font-size: 12px; transition: all 0.2s;
}
.mm-close:hover { border-color: #ff4d4f; color: #ff4d4f; background: rgba(255,77,79,0.06); }
.mm-grid {
  flex: 1; display: grid; grid-template-columns: repeat(4, 1fr);
  grid-template-rows: repeat(3, 1fr); gap: 12px; overflow-y: auto;
}
.mm-item {
  position: relative; background: #050d1a;
  border: 1px solid rgba(255,255,255,0.08); border-radius: 6px;
  overflow: hidden; cursor: pointer; transition: all 0.2s;
}
.mm-item:hover { border-color: #00eaff; transform: scale(1.02); z-index: 10; box-shadow: 0 0 16px rgba(0,234,255,0.25); }
.mm-item.active { border: 2px solid #00eaff; box-shadow: 0 0 12px rgba(0,234,255,0.2); }
.mm-item.offline { opacity: 0.4; }
.mm-video       { width: 100%; height: 100%; object-fit: cover; }
.mm-placeholder { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; color: #1e3a4a; font-weight: 700; letter-spacing: 2px; font-size: 11px; }
.mm-overlay     { position: absolute; inset: 0; pointer-events: none; padding: 8px; display: flex; flex-direction: column; justify-content: space-between; }
.mm-tag         { background: rgba(0,20,55,0.8); color: #a0e4ff; padding: 2px 8px; align-self: flex-start; font-size: 11px; border-radius: 2px; }
.mm-status      { align-self: flex-end; font-size: 10px; color: #6db8d8; display: flex; align-items: center; gap: 4px; background: rgba(0,20,55,0.8); padding: 2px 6px; border-radius: 2px; }
.mm-status.online { color: #22c55e; }
.mm-on-wall     { position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); border: 2px solid #00eaff; color: #00eaff; font-weight: 800; padding: 4px 14px; font-size: 12px; background: rgba(0,0,0,0.75); letter-spacing: 1px; }

/* ---- Fade & Transition ---- */
.fade-enter-active, .fade-leave-active { transition: opacity 0.25s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
.list-enter-active, .list-leave-active { transition: all 0.3s ease; }
.list-enter-from { opacity: 0; transform: translateX(-10px); }
.list-leave-to   { opacity: 0; transform: translateX(10px); }

/* ---- Alert Detail Modal ---- */
.ed-modal {
  width: 1000px; max-width: 95vw;
  background: linear-gradient(145deg, #0b1929 0%, #060f1a 100%);
  border-radius: 14px; border: 1px solid rgba(0,234,255,0.2);
  box-shadow: 0 0 60px rgba(0,0,0,0.8), 0 0 30px rgba(0,234,255,0.06);
  overflow: hidden; display: flex; flex-direction: column;
}
.ed-top-bar { height: 3px; }
.ed-top-bar.danger  { background: linear-gradient(90deg, #ff4d4f, #ff7875); }
.ed-top-bar.warning { background: linear-gradient(90deg, #faad14, #ffc53d); }
.ed-top-bar.info    { background: linear-gradient(90deg, #00eaff, #0080ff); }
.ed-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 18px 22px 14px; border-bottom: 1px solid rgba(255,255,255,0.07);
}
.ed-header-left  { display: flex; align-items: center; gap: 12px; }
.ed-header-right { display: flex; align-items: center; gap: 12px; }
.ed-type-dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; box-shadow: 0 0 8px currentColor; }
.ed-type-dot.danger  { background: #ff4d4f; color: #ff4d4f; }
.ed-type-dot.warning { background: #faad14; color: #faad14; }
.ed-type-dot.info    { background: #00eaff; color: #00eaff; }
.ed-modal-title { font-size: 17px; font-weight: 700; color: #f1f5f9; }
.ed-modal-sub   { font-size: 11px; color: #475569; margin-top: 2px; }
.ed-close-btn {
  width: 30px; height: 30px; border-radius: 7px;
  background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.1);
  color: #475569; cursor: pointer; display: flex; align-items: center; justify-content: center; transition: all 0.2s;
}
.ed-close-btn:hover { background: rgba(255,77,79,0.1); border-color: #ff4d4f; color: #ff4d4f; }
.ed-status-pill { padding: 3px 12px; border-radius: 20px; font-size: 11px; font-weight: 700; border: 1px solid; }
.ed-status-pill.pending   { background: rgba(250,173,20,0.1);  color: #faad14; border-color: rgba(250,173,20,0.3); }
.ed-status-pill.confirmed { background: rgba(34,197,94,0.1);   color: #22c55e; border-color: rgba(34,197,94,0.3); }
.ed-status-pill.ignored   { background: rgba(71,85,105,0.1);   color: #64748b; border-color: rgba(71,85,105,0.3); }
.ed-body { display: flex; gap: 0; min-height: 420px; }
.ed-left { width: 380px; flex-shrink: 0; display: flex; flex-direction: column; border-right: 1px solid rgba(255,255,255,0.07); }
.ed-snapshot-wrap { flex: 1; position: relative; background: #030a14; display: flex; align-items: center; justify-content: center; min-height: 200px; }
.ed-snap-img   { width: 100%; height: 100%; object-fit: cover; display: block; }
.ed-snap-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; color: #1e3a56; font-size: 12px; }
.ed-snap-tag   { position: absolute; top: 10px; left: 10px; padding: 2px 8px; border-radius: 4px; font-size: 10px; font-weight: 700; }
.ed-snap-tag.danger  { background: rgba(255,77,79,0.9);  color: #fff; }
.ed-snap-tag.warning { background: rgba(250,173,20,0.9); color: #000; }
.ed-snap-tag.info    { background: rgba(0,234,255,0.9);  color: #000; }
.ed-desc-card  { padding: 14px 16px; border-top: 1px solid rgba(255,255,255,0.07); background: rgba(0,0,0,0.18); }
.ed-desc-label { font-size: 10px; font-weight: 700; color: #00eaff; letter-spacing: 1px; margin-bottom: 6px; }
.ed-desc-text  { font-size: 12px; color: #64748b; line-height: 1.7; margin: 0; }
.ed-desc-text strong { color: #94a3b8; }
.ed-right      { flex: 1; display: flex; flex-direction: column; padding: 20px; }
.ed-info-grid  { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 4px; }
.ed-info-item  { background: rgba(255,255,255,0.02); border: 1px solid rgba(255,255,255,0.05); border-radius: 7px; padding: 11px 13px; }
.ed-info-label { font-size: 10px; color: #334155; font-weight: 700; letter-spacing: 0.5px; margin-bottom: 5px; }
.ed-info-val   { font-size: 15px; font-weight: 700; color: #e2e8f0; }
.ed-info-val.accent { color: #00eaff; }
.ed-info-val.danger { color: #ff4d4f; }
.ed-info-val.warn   { color: #faad14; }
.ed-divider    { height: 1px; background: rgba(255,255,255,0.06); margin: 14px 0; }
.ed-action-section { margin-top: auto; }
.ed-action-title   { font-size: 10px; font-weight: 700; color: #334155; letter-spacing: 1px; margin-bottom: 10px; }
.ed-action-btns    { display: flex; gap: 8px; margin-bottom: 8px; }
.ed-act-btn {
  flex: 1; display: flex; align-items: center; justify-content: center; gap: 6px;
  padding: 10px 16px; border-radius: 7px; font-size: 13px; font-weight: 700;
  cursor: pointer; transition: all 0.2s; border: 1px solid;
}
.ed-act-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.ed-act-btn.smart-review { flex: 0 0 auto; align-self: stretch; margin: 14px 16px 0; color: #00eaff; background: rgba(0, 180, 240, .1); border-color: rgba(0, 234, 255, .35); }
.ed-act-btn.smart-review:hover:not(:disabled) { background: rgba(0, 180, 240, .2); }
.ed-left > .ed-action-hint { margin: 8px 16px 14px; color: #85a6c8; line-height: 1.6; }
.ed-act-btn.confirm { background: rgba(34,197,94,0.08);  color: #22c55e; border-color: rgba(34,197,94,0.25); }
.ed-act-btn.confirm:not(:disabled):hover { background: rgba(34,197,94,0.18); border-color: #22c55e; box-shadow: 0 0 12px rgba(34,197,94,0.15); }
.ed-act-btn.ignore  { background: rgba(71,85,105,0.08);  color: #64748b; border-color: rgba(71,85,105,0.2); }
.ed-act-btn.ignore:not(:disabled):hover  { background: rgba(71,85,105,0.18); border-color: #64748b; color: #94a3b8; }
.ed-act-btn.ghost   { background: transparent; color: #00eaff; border-color: rgba(0,234,255,0.2); }
.ed-act-btn.ghost:hover { border-color: #00eaff; box-shadow: 0 0 10px rgba(0,234,255,0.12); }
.ed-action-hint { font-size: 11px; color: #1e3a56; margin: 0; }
.ed-processed-banner {
  display: flex; align-items: center; gap: 8px;
  padding: 11px 14px; border-radius: 7px; font-size: 13px; font-weight: 600;
  margin-bottom: 10px; border: 1px solid;
}
.ed-processed-banner.confirmed { background: rgba(34,197,94,0.07);  color: #22c55e; border-color: rgba(34,197,94,0.2); }
.ed-processed-banner.ignored   { background: rgba(71,85,105,0.07);  color: #64748b; border-color: rgba(71,85,105,0.2); }

/* ---- Misc ---- */
svg { width: 1em; height: 1em; }
::-webkit-scrollbar { width: 4px; }
::-webkit-scrollbar-thumb { background: rgba(0,234,255,0.2); border-radius: 2px; }
::-webkit-scrollbar-track { background: transparent; }
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0.2; } }
@keyframes scan  { 0% { top: 0; opacity: 0; } 10% { opacity: 0.5; } 90% { opacity: 0.5; } 100% { top: 100%; opacity: 0; } }
@keyframes pulse-cyan {
  0%, 100% { box-shadow: 0 0 0 0 rgba(0,234,255,0.4); }
  50%       { box-shadow: 0 0 0 6px rgba(0,234,255,0); }
}
</style>
