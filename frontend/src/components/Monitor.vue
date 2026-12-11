<template>
  <div class="monitor-container">
     <div class="monitor-content">

        <!-- LEFT COLUMN: FEEDS -->
        <div class="col-left">
            <!-- BLOCK 1: REAL WORLD -->
            <div class="video-box block-real">
                <div class="box-header">
                    <div class="live-tag">
                        <span class="blinking-dot"></span> 真实世界
                    </div>
                    <div class="source-switch">
                        <span :class="{active: curSourceMode==='cam'}" @click="curSourceMode='cam'">摄像头</span>
                        <span :class="{active: curSourceMode==='upload'}" @click="curSourceMode='upload'">视频源</span>
                    </div>
                </div>

                <!-- Mode: Camera. The backend sends an image and detections from
                     the same frame, which keeps the overlay perfectly aligned. -->
                <template v-if="curSourceMode==='cam'">
                    <img
                        v-if="liveFrame"
                        :src="liveFrame"
                        ref="streamImageRef"
                        class="main-video"
                        alt="实时监控画面"
                        @load="redrawCameraDetections"
                    />
                    <div v-else class="stream-placeholder">
                        <div class="hex-loader"></div>
                        <span>等待实时视频流...</span>
                    </div>
                </template>
                
                <!-- Mode: Upload -->
                <div v-else class="upload-zone" @click="triggerFileSelect" @drop.prevent="handleDrop" @dragover.prevent>
                    <input type="file" ref="fileInput" hidden @change="handleFileChange" accept="video/*,.avi,.mkv" />
                    
                    <!-- State 1: No File -->
                    <div v-if="!uploadedVideoUrl" class="upload-placeholder">
                        <div class="scanner-line"></div>
                        <span class="icon">＋</span>
                        <p>点击选择/拖入视频</p>
                        <button class="sm-btn" @click.stop="curSourceMode='cam'">返回摄像头</button>
                    </div>

                    <!-- State 2: Content Ready -->
                    <template v-else>
                         <!-- Info Card for non-playable -->
                        <div v-if="!isPreviewable" class="file-card">
                             <span class="f-icon">🎬</span>
                             <div class="f-info">
                                 <div class="f-name">{{ fileInfo.name }}</div>
                                 <div class="f-meta">{{ fileInfo.size }} | {{ fileInfo.type }}</div>
                             </div>
                        </div>
                        <!-- Player for playable -->
                        <video v-else :src="uploadedVideoUrl" ref="uploadVideoRef" class="main-video" controls autoplay loop playsinline></video>
                    </template>
                </div>
                
                <!-- Overlay Toggle -->
                <div class="vid-overlay-ctrl" v-if="curSourceMode==='upload' && uploadedVideoUrl">
                     <span class="mini-tag" @click="uploadedVideoUrl='';fileInfo={name:'',size:'',type:''}">Clear</span>
                </div>
                <!-- Detection Canvas Overlay -->
                <canvas ref="detCanvas" class="det-canvas"></canvas>
                <!-- Detection Toggle -->
                <div class="det-ctrl">
                    <button class="det-btn" :class="{active: isDetecting}" @click="toggleDetection">
                        {{ detectionButtonText }}
                    </button>
                    <span v-if="isDetecting" class="det-fps">{{ detFps }} fps</span>
                </div>
            </div>

            <!-- BLOCK 4: TOP VIEW -->
            <div class="sim-view top-view block-sim-top">
                <div class="box-header small">
                    <div class="live-tag tag-sim">
                         <span class="blinking-dot cyan"></span> 俯视角
                    </div>
                </div>
                <div v-if="!simResult.top" class="sim-placeholder">
                    <div v-if="isSimulating" class="hex-loader" style="width:30px;height:30px;border-width:2px"></div>
                    <span>{{ isSimulating ? '生成中...' : '暂无数据' }}</span>
                </div>
                <img v-else-if="simResult.top.endsWith('.gif')" :src="simResult.top" class="main-video" />
                <video v-else :src="simResult.top" class="main-video" controls autoplay loop muted playsinline></video>
            </div>
        </div>

        <!-- CENTER COLUMN: MAIN SIMULATION -->
        <div class="col-center">
            <!-- BLOCK 2: DIGITAL TWIN MAIN -->
            <div class="sim-view main-view block-sim-main">
                <div class="box-header small">
                    <div class="live-tag tag-sim">
                         <span class="blinking-dot purple"></span> 主视角
                    </div>
                    <!-- 新增：数字孪生正式入口 -->
                    <router-link
                        to="/detection-3d"
                        class="digital-twin-entry"
                        title="CoopDet3D 3D Detection"
                    >
                        <span>3D</span>
                        <span>3D 检测</span>
                        <span>&#8599;</span>
                    </router-link>
                    <router-link
                        to="/digital-twin"
                        class="digital-twin-entry"
                        title="进入数字孪生场景重建与轨迹分析"
                    >
                        <span>◈</span>
                        <span>数字孪生</span>
                        <span>↗</span>
                    </router-link>
                </div>
                <div v-if="!simResult.main" class="sim-placeholder">
                    <div v-if="isSimulating" class="hex-loader"></div>
                    <span>{{ isSimulating ? '场景重建中...' : '等待生成信号' }}</span>
                </div>
                <video v-else :src="simResult.main" class="main-video" controls autoplay loop muted playsinline></video>
            </div>
        </div>

        <!-- RIGHT COLUMN: SPLIT METRICS / LOGS -->
        <div class="col-right">
            <div class="monitor-panel block-metrics">
                
                <!-- UPPER SECTION: METRICS -->
                <div class="mp-section metrics-group">
                    <h3><span class="icon">📊</span> 实时数据 (Live Data)</h3>
                    <div class="hud-stack">
                        <!-- 1. FLOW -->
                        <div class="hud-card compact">
                            <div class="hc-row-head">
                                <span class="lbl">车流量</span>
                                <span class="val cyan">{{ liveInferenceStatus === 'ok' ? stats.count : '—' }}</span>
                            </div>
                             <div class="hc-mini-chart">
                                 <svg viewBox="0 0 100 20" preserveAspectRatio="none"><path :d="flowPath" fill="none" stroke="#0ea5e9" stroke-width="3" /></svg>
                            </div>
                        </div>
                        <!-- 2. SPEED -->
                        <div class="hud-card compact">
                            <div class="hc-row-head">
                                <span class="lbl">均速</span>
                                <span class="val orange">{{ liveInferenceStatus === 'ok' ? stats.speed : '—' }}<small>km/h</small></span>
                            </div>
                             <div class="hc-mini-chart center">
                                 <div class="speed-bar"><div class="sb-fill" :style="{width: (stats.speed/120)*100 + '%'}"></div></div>
                            </div>
                        </div>
                        <!-- 3. DENSITY -->
                        <div class="hud-card compact">
                            <div class="hc-row-head">
                                <span class="lbl">拥堵</span>
                                <span class="val" :class="liveInferenceStatus !== 'ok' ? 'orange' : stats.level==='Congested'?'red':'green'">{{ liveInferenceStatus !== 'ok' ? liveInferenceStatus === 'disabled' ? 'AI未启用' : '等待有效数据' : stats.level==='Congested'?'拥堵':'畅通' }}</span>
                            </div>
                             <div class="hc-mini-chart bottom">
                                <div class="density-bar-container"><div class="density-bar" :style="{width: densityPercent + '%', background: densityColor}"></div></div>
                            </div>
                        </div>
                    </div>
                </div>

                <!-- MIDDLE SECTION: LOGS / INFO -->
                <div class="mp-section info-group">
                    <div class="tab-header">
                        <span :class="{active: rightTab==='logs'}" @click="rightTab='logs'">系统日志</span>
                        <span v-if="uploadedVideoUrl && curSourceMode==='upload'" :class="{active: rightTab==='file'}" @click="rightTab='file'">文件信息</span>
                    </div>
                    
                    <!-- File Info State -->
                    <div v-if="rightTab==='file'" class="file-info-box">
                         <div class="fi-row"><label>文件名:</label> <span>{{ fileInfo.name }}</span></div>
                         <div class="fi-row"><label>大小:</label> <span>{{ fileInfo.size }}</span></div>
                         <div class="fi-row"><label>格式:</label> <span>{{ fileInfo.type }}</span></div>
                         <div class="fi-row"><label>状态:</label> <span class="green">Ready</span></div>
                    </div>

                    <!-- Logs State -->
                    <div v-else class="log-panel-mini">
                        <div class="log-row" v-for="(log, i) in logs" :key="i">
                            <span class="tm">{{ log.tm }}</span>
                            <span class="msg" :class="{ err: log.type === 'err', ok: log.type === 'ok' }">{{ log.msg }}</span>
                        </div>
                    </div>
                </div>

                <!-- BOTTOM SECTION: BUTTONS -->
                 <div class="mp-section controls-group">
                    <button class="action-btn" @click="startSim" :class="{active: isSimulating}" :disabled="isSimulating">
                        <span class="icon">⚡</span> 
                        {{ isSimulating ? '重建中...' : '开始场景重建' }}
                    </button>
                    <button class="back-btn" @click="$router.push('/')">EXIT</button>
                </div>

            </div>
        </div>

     </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed, onUnmounted, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import axios from 'axios';
import { FrameOverlays, passesDetectionThreshold } from '../utils/frameOverlays';
import { rememberTrafficBrowserFrame } from '../utils/trafficBrowserEvidence';
import { useAuthStore } from '../store/auth';

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

const camId = computed(() => {
    const c = route.query.cam;
    return Array.isArray(c) ? c[0] : (c || '');
});

const streamImageRef = ref<HTMLImageElement | null>(null);
const uploadVideoRef = ref<HTMLVideoElement | null>(null);
const liveFrame = ref('');
const frameOverlays = new FrameOverlays();
const liveDetections = ref<any[]>([]);
const liveFrameWidth = ref(640);
const liveFrameHeight = ref(360);
const activeStreamCamId = ref('');
const stats = ref({ count: 0, speed: 0, level: 'Free' });
const liveInferenceStatus = ref('waiting');
const detectionProfile = ref<any>({
    visible_classes: null,
    class_thresholds: {},
    class_colors: {},
    show_labels: true,
    show_confidence: true,
    show_track_id: false,
});

const curSourceMode = ref('cam');
const rightTab = ref('logs');
const uploadedVideoUrl = ref('');
const fileInput = ref<HTMLInputElement | null>(null);
const fileInfo = ref({ name: '', size: '', type: '' });

const isSimulating = ref(false);
const simResult = ref({ main: '', top: '' });
const genConfig = ref({ map: 'STSCSTSCS', time: 80, density: 0.2, duration: 15 });

const startSim = async () => {
    isSimulating.value = true;
    simResult.value = { main: '', top: '' };
    try {
        const res = await axios.post('/api/v1/simulation/generate', genConfig.value);
        if (res.data.status === 'success') {
            simResult.value.main = res.data.video_url_main;
            simResult.value.top = res.data.video_url_top;
        }
    } catch (e) {
        console.error('Gen Error', e);
        alert('Generation Failed');
    } finally {
        isSimulating.value = false;
    }
};

const isPreviewable = ref(true);

// --- 流量趋势数据（由 WebSocket 实时填充）---
const flowHistory = ref<number[]>(new Array(15).fill(0));
const flowPath = computed(() => {
    const max = Math.max(...flowHistory.value, 1);
    const h = 20; const w = 100;
    const step = w / (flowHistory.value.length - 1);
    let d = `M 0 ${h - (flowHistory.value[0] / max) * h}`;
    flowHistory.value.forEach((v, i) => {
        d += ` L ${i * step} ${h - (v / max) * h}`;
    });
    return d;
});

const densityPercent = computed(() => {
    return stats.value.level === 'Congested' ? 85 : 30;
});
const densityColor = computed(() => {
    return stats.value.level === 'Congested' ? '#ef4444' : '#22c55e';
});

// --- 实时系统日志（由 WebSocket 事件填充）---
const logs = ref<{ tm: string; msg: string; type: string }[]>([
    { tm: '--:--:--', msg: '等待数据连接...', type: 'info' },
]);
function addLog(msg: string, type = 'info') {
    const now = new Date().toTimeString().split(' ')[0];
    logs.value.unshift({ tm: now, msg, type });
    if (logs.value.length > 20) logs.value.pop();
}

// --- WebSocket 连接（消费 stream_manager 广播）---
let ws: WebSocket | null = null;
let wsReconnectTimer: ReturnType<typeof setTimeout> | null = null;
let componentDisposed = false;

function setupWebSocket() {
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    // 保留当前端口，开发环境下才能命中 Vite 的 /ws 代理。
    const host = window.location.host;
    const clientId = 'monitor_' + Math.random().toString(36).substring(7);
    const wsUrl = `${proto}://${host}/ws/${clientId}`;

    try {
        ws = new WebSocket(wsUrl);
    } catch (e) {
        addLog('WebSocket 连接失败', 'err');
        return;
    }

    ws.onopen = () => addLog('WebSocket 已连接', 'ok');

    ws.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);
            if (data.type !== 'frame_update') return;

            // 路由指定摄像头时严格匹配；未指定时锁定第一路流，避免
            // 多路摄像头画面交替覆盖。
            if (camId.value && data.cam_id !== camId.value) return;
            if (!camId.value) {
                if (!activeStreamCamId.value) activeStreamCamId.value = data.cam_id;
                if (data.cam_id !== activeStreamCamId.value) return;
            }

            // 图像与 detections 属于同一个后端帧，不再由浏览器重复截图推理。
            if (typeof data.image === 'string' && data.image) {
                liveFrameWidth.value = Number(data.image_width) || 640;
                liveFrameHeight.value = Number(data.image_height) || 360;
                if (data.detections_updated !== false && Array.isArray(data.detections)) {
                    liveDetections.value = data.detections;
                }
                if (data.detection_settings) detectionProfile.value = data.detection_settings;
                frameOverlays.remember(data.cam_id, data);
                liveFrame.value = data.image;
                if (streamImageRef.value?.complete && streamImageRef.value.currentSrc === data.image) {
                    redrawCameraDetections();
                }
                if (isDetecting.value) detFrameCount++;
            }

            const s = data.stats || {};
            liveInferenceStatus.value = data.inference_status || s.data_status || 'ok';

            // 更新实时统计
            const count = typeof s.count === 'number' ? s.count : 0;
            const speed = parseInt(s.speed) || 0;
            const congestion = parseFloat(s.congestion) || 0;

            if (liveInferenceStatus.value === 'ok') {
                stats.value.count = count;
                stats.value.speed = speed;
                stats.value.level = congestion > 0.6 ? 'Congested' : 'Free';

                // 仅追加有效观测，避免推理中断形成零值曲线。
                flowHistory.value.shift();
                flowHistory.value.push(count);
            }

            // 有新告警则写日志
            if (data.latest_events?.length) {
                for (const ev of data.latest_events) {
                    addLog(`[${ev.type?.toUpperCase()}] ${ev.title}`, 'err');
                }
            }
        } catch (e) {
            // ignore parse error
        }
    };

    ws.onclose = () => {
        ws = null;
        frameOverlays.clear();
        liveDetections.value = [];
        clearDetectionCanvas();
        if (componentDisposed) return;
        addLog('连接断开，3s 后重试...', 'err');
        wsReconnectTimer = setTimeout(setupWebSocket, 3000);
    };
}

// Upload Handlers
const triggerFileSelect = () => fileInput.value?.click();
const handleFileChange = (e: Event) => {
    const file = (e.target as HTMLInputElement).files?.[0];
    if (file) loadVideo(file);
};
const handleDrop = (e: DragEvent) => {
    const file = e.dataTransfer?.files[0];
    if (file) loadVideo(file);
};
const loadVideo = (file: File) => {
    uploadedVideoUrl.value = URL.createObjectURL(file);
    const ext = file.name.split('.').pop()?.toLowerCase();
    isPreviewable.value = ['mp4', 'webm', 'mov', 'ogg'].includes(ext || '');
    fileInfo.value = {
        name: file.name.length > 20 ? file.name.substring(0, 18) + '...' : file.name,
        size: (file.size / (1024 * 1024)).toFixed(2) + ' MB',
        type: file.type.split('/')[1]?.toUpperCase() || ext?.toUpperCase() || 'VIDEO',
    };
};

// ── 实时检测 ──────────────────────────────────────────────
const detCanvas = ref<HTMLCanvasElement | null>(null);
const isDetecting = ref(false);
const detectionButtonText = computed(() => {
    if (curSourceMode.value === 'cam') {
        return isDetecting.value ? '隐藏检测框' : '显示检测框';
    }
    return isDetecting.value ? '⏹ 停止检测' : '▶ 实时检测';
});
const detFps = ref(0);
let detTimer: ReturnType<typeof setInterval> | null = null;
let detFrameCount = 0;
let detFpsTimer: ReturnType<typeof setInterval> | null = null;
let detectInFlight = false;

function toggleDetection() {
    isDetecting.value ? stopDetection() : startDetection();
}

function startDetection() {
    if (isDetecting.value) return;
    isDetecting.value = true;
    detFrameCount = 0;
    detFpsTimer = setInterval(() => {
        detFps.value = detFrameCount;
        detFrameCount = 0;
    }, 1000);
    configureDetectionSource();
    addLog('实时检测已启动', 'ok');
}

function stopDetection() {
    isDetecting.value = false;
    if (detTimer) { clearInterval(detTimer); detTimer = null; }
    if (detFpsTimer) { clearInterval(detFpsTimer); detFpsTimer = null; }
    detFps.value = 0;
    // 清空 canvas
    const canvas = detCanvas.value;
    if (canvas) {
        const ctx = canvas.getContext('2d');
        ctx?.clearRect(0, 0, canvas.width, canvas.height);
    }
    addLog('实时检测已停止', 'info');
}

function configureDetectionSource() {
    if (detTimer) { clearInterval(detTimer); detTimer = null; }
    clearDetectionCanvas();
    if (!isDetecting.value) return;

    if (curSourceMode.value === 'upload') {
        // 上传视频仍需浏览器截帧；禁止请求重叠，并将上限提升到约 4 FPS。
        void runDetectFrame();
        detTimer = setInterval(runDetectFrame, 250);
    } else {
        redrawCameraDetections();
    }
}

function clearDetectionCanvas() {
    const canvas = detCanvas.value;
    if (!canvas) return;
    canvas.getContext('2d')?.clearRect(0, 0, canvas.width, canvas.height);
}

function sizeCanvasToElement(canvas: HTMLCanvasElement, element: HTMLElement) {
    const rect = element.getBoundingClientRect();
    const width = Math.max(1, Math.round(rect.width));
    const height = Math.max(1, Math.round(rect.height));
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
}

function redrawCameraDetections() {
    const canvas = detCanvas.value;
    const image = streamImageRef.value;
    if (!canvas || !image) return;
    sizeCanvasToElement(canvas, image);
    const camera = camId.value || activeStreamCamId.value;
    const frame = frameOverlays.get(camera, image.currentSrc || image.src);
    if (!isDetecting.value) {
        clearDetectionCanvas();
        if (frame) rememberTrafficBrowserFrame(auth.sessionKey, 'monitor', camera, frame, {}, false);
        return;
    }
    const counts = drawDetections(
        canvas,
        frame?.detections || [],
        Number(frame?.image_width) || liveFrameWidth.value,
        Number(frame?.image_height) || liveFrameHeight.value,
        frame?.detection_settings || detectionProfile.value,
    );
    if (frame && counts) rememberTrafficBrowserFrame(auth.sessionKey, 'monitor', camera, frame, counts);
}

async function runDetectFrame() {
    if (detectInFlight || curSourceMode.value !== 'upload') return;
    const video = uploadVideoRef.value;
    if (!video || video.readyState < 2 || video.paused || video.ended) return;

    const canvas = detCanvas.value;
    if (!canvas) return;

    sizeCanvasToElement(canvas, video);

    // 截完整原始帧发给推理服务器（坐标基于原始分辨率）
    const tmp = document.createElement('canvas');
    tmp.width = video.videoWidth || 640;
    tmp.height = video.videoHeight || 480;
    const tctx = tmp.getContext('2d')!;
    tctx.drawImage(video, 0, 0, tmp.width, tmp.height);
    const base64 = tmp.toDataURL('image/jpeg', 0.7).split(',')[1];

    detectInFlight = true;
    try {
        const res = await axios.post('/api/v1/detect/frame', {
            image: base64,
            cam_id: camId.value || 'default',
        });

        const { detections, anomaly, detection_settings } = res.data;
        if (detection_settings) detectionProfile.value = detection_settings;
        drawDetections(canvas, detections, tmp.width, tmp.height);
        detFrameCount++;

        if (anomaly) {
            addLog(`[异常] ${anomaly.title}`, 'err');
        }
    } catch (e) {
        // 推理服务器不可达时静默跳过，不打断检测循环
    } finally {
        detectInFlight = false;
    }
}

function drawDetections(
    canvas: HTMLCanvasElement,
    detections: any[],
    sourceWidth: number,
    sourceHeight: number,
    profile = detectionProfile.value,
) {
    const ctx = canvas.getContext('2d');
    if (!ctx || canvas.width < 2 || canvas.height < 2) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const counts: Record<string, number> = Object.create(null);
    if (!detections.length) return counts;

    // 计算 object-fit:contain 下画面的实际渲染区域。
    const vw = sourceWidth || canvas.width;
    const vh = sourceHeight || canvas.height;
    const cw = canvas.width;
    const ch = canvas.height;

    const scale = Math.min(cw / vw, ch / vh);
    const renderW = vw * scale;
    const renderH = vh * scale;
    const offsetX = (cw - renderW) / 2;
    const offsetY = (ch - renderH) / 2;

    ctx.lineWidth = 2;
    ctx.font = '12px monospace';

    for (const det of detections) {
        const box = det.bbox ?? det.box;
        if (!Array.isArray(box) || box.length !== 4) continue;
        const [x1, y1, x2, y2] = box;
        const cx1 = offsetX + x1 * scale;
        const cy1 = offsetY + y1 * scale;
        const cw2 = (x2 - x1) * scale;
        const ch2 = (y2 - y1) * scale;
        if (![cx1, cy1, cw2, ch2].every(Number.isFinite) || cw2 <= 0 || ch2 <= 0) continue;

        const className = det.class_name ?? det.class ?? det.label ?? 'object';
        const score = Number(det.score ?? det.conf ?? 0);
        if (Array.isArray(profile.visible_classes) && !profile.visible_classes.includes(className)) continue;
        if (!passesDetectionThreshold(det, score, Number(profile.class_thresholds?.[className] ?? 0))) continue;

        const color = profile.class_colors?.[className] || '#00eaff';
        ctx.strokeStyle = color;
        ctx.strokeRect(cx1, cy1, cw2, ch2);
        const key = String(className).toLowerCase();
        counts[key] = (counts[key] ?? 0) + 1;

        const labelParts: string[] = [];
        if (profile.show_labels !== false) labelParts.push(className);
        if (profile.show_confidence !== false) labelParts.push(`${(score * 100).toFixed(0)}%`);
        if (profile.show_track_id && det.track_id !== undefined) labelParts.push(`#${det.track_id}`);
        const label = labelParts.join(' ');
        if (!label) continue;
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = color;
        ctx.fillRect(cx1, cy1 - 16, tw + 6, 16);
        ctx.fillStyle = '#000';
        ctx.fillText(label, cx1 + 3, cy1 - 3);
    }
    return counts;
}

watch(curSourceMode, configureDetectionSource);

onMounted(() => {
    setupWebSocket();
    startDetection();
});

onUnmounted(() => {
    componentDisposed = true;
    frameOverlays.clear();
    stopDetection();
    if (wsReconnectTimer) clearTimeout(wsReconnectTimer);
    if (ws) ws.close();
    if (uploadedVideoUrl.value) URL.revokeObjectURL(uploadedVideoUrl.value);
});
</script>

<style scoped>
/* --- HIGH-END HUD AESTHETICS --- */
.monitor-container {
    height: 100%; display: flex; flex-direction: column;
    padding: 24px 32px; box-sizing: border-box; color: #fff;
    background: transparent; 
}

/* 3-COLUMN COMMAND CENTER LAYOUT */
.monitor-content {
    display: grid;
    grid-template-columns: 460px 1fr 340px; /* Fixed Left/Right, Flexible Center */
    grid-template-rows: 100%;
    gap: 20px;
    height: 100%;
    width: 100%;
    min-height: 0;
}

/* Column Wrappers */
.col-left { display: grid; grid-template-rows: 1fr 1fr; gap: 20px; height: 100%; min-height: 0; }
.col-center { display: flex; height: 100%; min-height: 0; }
.col-right { display: flex; height: 100%; min-height: 0; }

/* SHARED BOX STYLES */
.video-box, .sim-view, .monitor-panel {
    background: rgba(10, 35, 80, 0.60);
    border: 1px solid rgba(0, 220, 255, 0.30);
    border-radius: 4px;
    position: relative;
    overflow: hidden;
    min-height: 0;
    box-shadow: 0 0 18px rgba(0, 80, 200, 0.25);
    transition: all 0.3s;
    width: 100%; height: 100%; /* Fill Column */
}

/* RIGHT COLUMN SPLIT LAYOUT */
.block-metrics { height: 100%; display: flex; flex-direction: column; padding: 20px; gap: 0; }

.metrics-group { flex: 0 0 auto; margin-bottom: 20px; }
.info-group { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: hidden; margin-bottom: 20px; }
.controls-group { flex: 0 0 auto; }

.hud-stack { display: flex; flex-direction: column; gap: 10px; }
.hud-card.compact {
    padding: 12px; min-height: 70px; display: flex; flex-direction: column; justify-content: space-between;
    background: linear-gradient(90deg, rgba(15, 55, 120, 0.70) 0%, rgba(30, 80, 160, 0.50) 100%);
    border: 1px solid rgba(56, 189, 248, 0.30); border-radius: 6px;
}
.hc-row-head { display: flex; justify-content: space-between; align-items: center; }
.hc-row-head .lbl { font-size: 13px; color: #94a3b8; font-weight: 700; }
.hc-row-head .val { font-size: 24px; font-weight: 700; font-family: 'Rajdhani', sans-serif; line-height: 1; }
.hc-row-head .val.cyan { color: #0ea5e9; }
.hc-row-head .val.orange { color: #f97316; }
.hc-row-head .val.red { color: #ef4444; }
.hc-row-head .val.green { color: #22c55e; }

/* Mini Charts */
.hc-mini-chart { width: 100%; height: 30px; display: flex; align-items: flex-end; opacity: 0.8; margin-top: 4px; }
.speed-bar { width: 100%; height: 6px; background: #1e293b; border-radius: 3px; overflow: hidden; align-self: center; }
.sb-fill { height: 100%; background: linear-gradient(90deg, #f97316, #fbbf24); transition: width 0.5s; }
.density-bar-container { width: 100%; height: 8px; background: rgba(255,255,255,0.1); border-radius: 4px; overflow: hidden; align-self: center; }
.density-bar { height: 100%; transition: width 0.5s, background-color 0.5s; }

/* Info / Logs Tab */
.tab-header { 
    display: flex; gap: 16px; border-bottom: 1px solid #334155; padding-bottom: 8px; margin-bottom: 12px;
}
.tab-header span { font-size: 12px; font-weight: 700; color: #64748b; cursor: pointer; }
.tab-header span.active { color: #38bdf8; border-bottom: 2px solid #38bdf8; padding-bottom: 6px; margin-bottom: -10px; }

.log-panel-mini { 
    flex: 1; background: #0d2a52; border: 1px solid rgba(0,150,255,0.25); padding: 10px; overflow-y: auto; font-family: 'Consolas', monospace; border-radius: 4px;
}
.log-row { display: grid; grid-template-columns: 60px 1fr; gap: 8px; font-size: 11px; margin-bottom: 4px; line-height: 1.4; }
.log-row .tm { color: #64748b; }
.log-row .msg { color: #cbd5e1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.log-row .msg.err { color: #f87171; }
.log-row .msg.ok { color: #22c55e; }
.log-row.highlight { color: #eab308; }

.file-info-box { padding: 10px; background: rgba(15, 23, 42, 0.6); border: 1px solid rgba(56, 189, 248, 0.2); border-radius: 4px; }
.fi-row { display: flex; justify-content: space-between; font-size: 12px; padding: 4px 0; border-bottom: 1px solid rgba(255,255,255,0.05); }
.fi-row label { color: #94a3b8; }
.fi-row span { color: #fff; font-weight: 700; }
.fi-row span.green { color: #22c55e; }

/* BUTTONS */
.panel-actions { display: flex; gap: 10px; }
.action-btn { flex: 2; display: flex; align-items: center; justify-content: center; background: rgba(14, 165, 233, 0.2); color: #38bdf8; border: 1px solid rgba(14, 165, 233, 0.5); font-weight: 600; cursor: pointer; height: 40px; }
.action-btn:hover { background: rgba(14, 165, 233, 0.4); box-shadow: 0 0 15px rgba(14, 165, 233, 0.4); }
.back-btn { flex: 1; background: transparent; border: 1px solid #475569; color: #94a3b8; cursor: pointer; }
.back-btn:hover { border-color: #cbd5e1; color: #fff; }

/* ... Keep other styles (video-box, etc) ... */
.box-header { display: flex; justify-content: space-between; align-items: center; padding: 12px 16px; background: rgba(255,255,255,0.02); height: 40px; box-sizing: border-box; border-bottom: 1px solid rgba(255,255,255,0.05); }
.live-tag { display: flex; align-items: center; gap: 8px; color: #38bdf8; font-weight: 700; font-size: 14px; text-transform: uppercase; letter-spacing: 1px; }
.blinking-dot { width: 8px; height: 8px; background-color: #ef4444; border-radius: 50%; box-shadow: 0 0 8px #ef4444; animation: blink 1.5s infinite; }
.blinking-dot.cyan { background-color: #0ea5e9; box-shadow: 0 0 8px #0ea5e9; }
.blinking-dot.purple { background-color: #a855f7; box-shadow: 0 0 8px #a855f7; }

.source-switch span { font-size: 12px; color: #64748b; margin-left: 10px; cursor: pointer; transition: color 0.3s; }
.source-switch span.active { color: #38bdf8; font-weight: bold; text-shadow: 0 0 8px rgba(56, 189, 248, 0.5); }

.video-box, .sim-view, .monitor-panel {
    background: rgba(5, 5, 16, 0.5); /* [MOD] Increased transparency (was #050510) */
    border: 1px solid rgba(0, 220, 255, 0.1); /* Brighter base border */
    border-radius: 4px;
    position: relative;
    overflow: hidden;
    min-height: 0;
    box-shadow: 0 0 10px rgba(0, 0, 0, 0.3); /* Base shadow */
    transition: all 0.3s;
}

/* 1. Real World (TL) */
.video-box {
    /* Subtle Grid */
    background-image: 
        linear-gradient(rgba(14, 165, 233, 0.1) 1px, transparent 1px),
        linear-gradient(90deg, rgba(14, 165, 233, 0.1) 1px, transparent 1px);
    background-size: 40px 40px;
    display: flex; align-items: center; justify-content: center;
    border-color: rgba(14, 165, 233, 0.6); /* [MOD] Brighter Blue */
    box-shadow: 0 0 15px rgba(14, 165, 233, 0.15); /* [MOD] Glow */
}
/* Corner Accents - Brighter */
.video-box::before {
    content: ''; position: absolute; top: -1px; left: -1px; width: 20px; height: 20px;
    border-top: 2px solid #38bdf8; border-left: 2px solid #38bdf8; z-index: 5; /* Lighter blue */
    filter: drop-shadow(0 0 4px #38bdf8);
}
.video-box::after {
    content: ''; position: absolute; bottom: -1px; right: -1px; width: 20px; height: 20px;
    border-bottom: 2px solid #38bdf8; border-right: 2px solid #38bdf8; z-index: 5;
    filter: drop-shadow(0 0 4px #38bdf8);
}

/* 2. Sim Main (TR) & 4. Top View (BR) */
.sim-view {
    background: rgba(10, 10, 26, 0.5); /* [MOD] Transparent */
    display: flex; align-items: center; justify-content: center;
    border: 1px solid rgba(168, 85, 247, 0.6); /* [MOD] Brighter Purple */
    box-shadow: 0 0 15px rgba(168, 85, 247, 0.15); /* [MOD] Glow */
}
.sim-view::before {
    content: ''; position: absolute; top: -1px; right: -1px; width: 20px; height: 20px;
    border-top: 2px solid #c084fc; border-right: 2px solid #c084fc; z-index: 5; /* Lighter Purple */
    filter: drop-shadow(0 0 4px #c084fc);
}

/* 3. Metrics (BL) */
.monitor-panel {
    /* Dashboard Glass Style */
    background: rgba(10, 30, 60, 0.4); /* [MOD] much more transparent (was 0.85) */
    border: 1px solid rgba(0, 234, 255, 0.6); /* [MOD] Brighter Cyan border */
    box-shadow: 0 0 20px rgba(0, 234, 255, 0.1); /* [MOD] Cyan Glow */
    padding: 20px; display: flex; flex-direction: column; gap: 20px;
    backdrop-filter: blur(8px); /* Reduced blur slightly for transparency feel */
    overflow: visible;
}

/* Video Fit */
.main-video { 
    position: absolute; top: 0; left: 0; 
    width: 100%; height: 100%; 
    object-fit: contain; 
    background: #000; 
    z-index: 1; /* Ensure above background */
}

.stream-placeholder {
    width: 100%; height: 100%;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 14px; color: #38bdf8; font-size: 13px; letter-spacing: 1px;
    background: rgba(0, 10, 28, 0.75);
}

/* FILE CARD STYLE (AVI Placeholder) */
.file-card {
    display: flex; align-items: center; gap: 16px;
    padding: 20px 30px;
    background: rgba(15, 23, 42, 0.8);
    border: 1px solid rgba(56, 189, 248, 0.3);
    border-radius: 8px;
    backdrop-filter: blur(4px);
}
.f-icon { font-size: 32px; }
.f-info { display: flex; flex-direction: column; gap: 4px; }
.f-name { color: #fff; font-weight: bold; font-size: 16px; letter-spacing: 1px; }
.f-meta { color: #94a3b8; font-size: 12px; }


/* Box Header */
.box-header {
    position: absolute; top: 0; left: 0; right: 0; height: 40px;
    display: flex; justify-content: space-between; align-items: center; 
    padding: 0 16px; z-index: 10;
    pointer-events: none; 
    background: linear-gradient(to bottom, rgba(0,0,0,0.8), transparent);
}
.box-header.small { padding: 0 8px; height: 32px; }
.box-header > div { pointer-events: auto; }

.live-tag {
    color: #e2e8f0; font-family: 'Rajdhani'; font-weight: 700;
    font-size: 14px; letter-spacing: 1px; display: flex; align-items: center; gap: 8px;
    text-shadow: 0 0 4px rgba(0,0,0,0.5);
}
.blinking-dot {
    width: 6px; height: 6px; background: #ef4444; border-radius: 50%;
    box-shadow: 0 0 8px #ef4444; animation: blink 1s infinite;
}
.blinking-dot.purple { background: #a855f7; box-shadow: 0 0 8px #a855f7; }
.blinking-dot.cyan { background: #0ea5e9; box-shadow: 0 0 8px #0ea5e9; }

/* Source Switch */
.source-switch span {
    padding: 2px 10px; font-size: 12px; cursor: pointer; color: #7ab8d8;
    font-weight: 700; border: 1px solid rgba(0,150,220,0.3); margin-left: -1px; background: rgba(0,30,70,0.6);
}
.source-switch span:first-child { border-radius: 4px 0 0 4px; }
.source-switch span:last-child { border-radius: 0 4px 4px 0; }
.source-switch span.active {
    background: #0ea5e9; color: #0f172a; border-color: #0ea5e9; z-index: 1;
}

/* Upload Zone */
.upload-zone {
    width: 100%; height: 100%; 
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    cursor: pointer; transition: all 0.3s;
    background: radial-gradient(circle, rgba(14, 165, 233, 0.05) 0%, rgba(15, 23, 42, 0.4) 100%);
}
.upload-zone:hover { box-shadow: inset 0 0 20px rgba(14, 165, 233, 0.1); }
.upload-zone:hover .icon { transform: scale(1.1); color: #fff; text-shadow: 0 0 10px #0ea5e9; }

.upload-placeholder {
    display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px;
    z-index: 2;
}
.upload-placeholder .icon { 
    font-size: 48px; color: rgba(56, 189, 248, 0.5); 
    display: flex; align-items: center; justify-content: center;
    transition: all 0.3s;
}
.upload-placeholder p {
    font-size: 14px; font-weight: 600; letter-spacing: 2px; color: #a0d8ef;
    text-transform: uppercase;
}

/* Styled Small Button */
.sm-btn {
    background: transparent; border: 1px solid rgba(56, 189, 248, 0.5);
    color: #38bdf8; font-size: 12px; padding: 6px 12px; border-radius: 4px;
    cursor: pointer; transition: all 0.2s; font-family: 'Rajdhani', sans-serif; font-weight: 600;
    margin-top: 10px;
}
.sm-btn:hover {
    background: rgba(14, 165, 233, 0.2); color: #fff; border-color: #0ea5e9;
    box-shadow: 0 0 10px rgba(14, 165, 233, 0.4);
}

/* Scanner Animation */
.scanner-line {
    width: 100%; height: 2px; background: linear-gradient(90deg, transparent, #0ea5e9, transparent);
    position: absolute; top: 0; animation: scan 3s infinite linear; opacity: 0.5;
    box-shadow: 0 0 10px #0ea5e9;
}

.hex-loader {
    width: 40px; height: 40px; border: 4px solid rgba(139, 92, 246, 0.2);
    border-top-color: #a855f7; border-radius: 50%; animation: spin 1s infinite linear;
}
.sim-placeholder {
    width: 100%; height: 100%;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 16px; color: #a855f7; font-weight: 700; letter-spacing: 2px;
}

/* Metrics Grid - Horizontal optimization */
.hud-grid { 
    display: grid; grid-template-columns: 1fr 1fr 1fr; /* 3 cols for horizontal strip */
    gap: 12px; margin-top: 8px; flex: 1;
}
.hud-item {
    background: rgba(0, 40, 90, 0.65);
    padding: 12px; border-radius: 4px;
    display: flex; flex-direction: column; justify-content: center; gap: 4px;
    border: 1px solid rgba(0, 180, 255, 0.2);
    border-top: 3px solid rgba(0, 200, 255, 0.6);
    transition: all 0.3s ease;
}
.hud-item:hover {
    background: rgba(0, 55, 120, 0.75);
    border-top-color: #00eaff;
    box-shadow: 0 5px 15px rgba(0, 200, 255, 0.15);
}
.hud-item .lbl {
    font-size: 11px; color: #7ec8e3; font-weight: 800; opacity: 0.9;
}
.hud-item .val { 
    font-family: 'Share Tech Mono', monospace; 
    font-size: 24px; font-weight: 700; line-height: 1;
}
.val-group { display: flex; align-items: baseline; }

.val.cyan { color: #38bdf8; }
.val.orange { color: #fbbf24; }
.val.red { color: #f87171; }
.hud-item .unit { font-size: 12px; color: #7ab8d8; margin-left: 2px; }

/* Status Bar */
.status-bar { display: flex; align-items: center; justify-content: space-between; width: 100%; margin-top: 4px; }
.bar-indicator {
    flex: 1; height: 4px; margin-left: 8px; background: rgba(0,80,150,0.4); position: relative; border-radius: 2px;
}
.bar-indicator::after {
    content: ''; position: absolute; left: 0; top: 0; height: 100%; width: 30%; background: #22c55e;
}
.bar-indicator.high::after { background: #ef4444; width: 80%; box-shadow: 0 0 8px #ef4444; }

/* Detection overlay */
.det-canvas {
    position: absolute; top: 0; left: 0;
    width: 100%; height: 100%;
    pointer-events: none; z-index: 5;
}
.det-ctrl {
    position: absolute; bottom: 10px; left: 50%; transform: translateX(-50%);
    display: flex; align-items: center; gap: 8px; z-index: 10;
}
.det-btn {
    padding: 4px 14px; font-size: 12px; font-weight: 700;
    background: rgba(0,20,60,0.7); border: 1px solid rgba(0,234,255,0.5);
    color: #00eaff; border-radius: 20px; cursor: pointer; transition: all 0.2s;
}
.det-btn:hover { background: rgba(0,234,255,0.15); }
.det-btn.active { border-color: #ef4444; color: #ef4444; }
.det-fps { font-size: 11px; color: #7ec8e3; font-family: monospace; }

/* Utils */
.mp-section h3 {
    color: #00eaff; font-size: 16px; font-weight: bold; 
    border-bottom: 1px solid rgba(0, 234, 255, 0.3);
    padding-bottom: 8px; margin-bottom: 8px; display: flex; align-items: center; gap: 8px;
    font-family: 'Rajdhani', sans-serif;
}
.p-corner {
    position: absolute; width: 12px; height: 12px; 
    border: 2px solid #0ea5e9; pointer-events: none;
    box-shadow: 0 0 8px #0ea5e9;
}
.p-tl { top: -1px; left: -1px; border-right: 0; border-bottom: 0; }
.p-tr { top: -1px; right: -1px; border-left: 0; border-bottom: 0; }
.p-bl { bottom: -1px; left: -1px; border-right: 0; border-top: 0; }
.p-br { bottom: -1px; right: -1px; border-left: 0; border-top: 0; }

.action-btn {
    width: 100%; padding: 12px; position: relative;
    background: rgba(0, 234, 255, 0.1);
    border: 1px solid rgba(0, 234, 255, 0.5);
    color: #00eaff; font-weight: bold; font-size: 14px;
    cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 10px;
    transition: all 0.2s; letter-spacing: 1px;
}
.action-btn:hover {
    background: rgba(0, 234, 255, 0.2);
    box-shadow: 0 0 15px rgba(0, 234, 255, 0.3);
}
.action-btn.active {
    background: rgba(75, 85, 99, 0.5); border-color: #9ca3af; color: #ddd; cursor: not-allowed;
}

.gen-controls {
    display: flex; gap: 10px; margin-bottom: 10px;
    font-size: 12px; color: #94a3b8;
}
.gen-controls label { display: flex; align-items: center; gap: 4px; }
.mini-select, input {
    background: #0f172a; border: 1px solid #334155; color: #fff; padding: 4px; border-radius: 2px; width: 80px;
}

.back-btn {
    margin-top: 10px; align-self: center;
    background: transparent; border: 1px solid #334155; padding: 6px 20px;
    color: #64748b; font-size: 12px; font-weight: 700;
    cursor: pointer; transition: all 0.2s; border-radius: 20px;
}
.back-btn:hover { border-color: #94a3b8; color: #fff; }

/* Loaders & Animation */
@keyframes blink { 50% { opacity: 0.5; } }
@keyframes scan { 0% { top: 0; } 100% { top: 100%; } }
@keyframes spin { to { transform: rotate(360deg); } }
.hex-loader {
    width: 40px; height: 40px; border: 4px solid rgba(139, 92, 246, 0.2);
    border-top-color: #a855f7; border-radius: 50%; animation: spin 1s infinite linear;
}
.sim-placeholder {
    width: 100%; height: 100%;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 16px; color: #a855f7; font-weight: 700; letter-spacing: 2px;
}
.scanner-line {
    width: 100%; height: 2px; background: linear-gradient(90deg, transparent, #0ea5e9, transparent);
    position: absolute; top: 0; animation: scan 3s infinite linear; opacity: 0.3;
}

/* 数字孪生入口按钮 */
.block-sim-main .box-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
}

.digital-twin-entry {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    margin-left: auto;
    padding: 5px 12px;

    color: #7dd3fc;
    font-size: 12px;
    font-weight: 600;
    text-decoration: none;
    white-space: nowrap;

    background: rgba(0, 80, 150, 0.35);
    border: 1px solid rgba(56, 189, 248, 0.55);
    border-radius: 4px;

    transition: all 0.2s ease;
}

.digital-twin-entry:hover {
    color: #ffffff;
    background: rgba(0, 130, 220, 0.45);
    border-color: #67e8f9;
    box-shadow: 0 0 12px rgba(56, 189, 248, 0.25);
}
/* 恢复三维感知与数字孪生入口的点击事件 */
.block-sim-main .box-header > .digital-twin-entry {
    pointer-events: auto;
    cursor: pointer;
}
</style>
