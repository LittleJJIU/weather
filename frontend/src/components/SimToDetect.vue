<template>
  <div class="sim2detect-container">
    <div class="breadcrumb-container">
       <el-breadcrumb separator="/">
        <el-breadcrumb-item :to="{ path: '/' }">首页</el-breadcrumb-item>
        <el-breadcrumb-item>仿真检测</el-breadcrumb-item>
      </el-breadcrumb>
    </div>
    
    <div class="meta-grid">
      <!-- COLUMN 1: CONFIGURATION (INPUTS) -->
      <div class="meta-col-left">
        <el-card class="meta-card config-card">
          <div class="meta-section-title">
            <i class="el-icon-setting"></i> 
            <span>环境配置</span>
          </div>
          <el-form label-width="70px" class="meta-form">
            <el-form-item label="天气">
              <el-select v-model="form.weather" placeholder="请选择" size="small">
                 <template #prefix><i class="el-icon-sunny"></i></template>
                 <el-option label="晴朗 (Sunny)" value="sunny" />
                 <el-option label="雨天 (Rainy)" value="rain" />
                 <el-option label="大雾 (Foggy)" value="fog" />
                 <el-option label="暴雪 (Snowy)" value="snow" />
              </el-select>
            </el-form-item>
            <el-form-item label="时间">
              <div class="slider-row">
                 <i class="el-icon-moon" v-if="form.time < 6 || form.time > 18"></i>
                 <i class="el-icon-sunny" v-else></i>
                 <el-slider v-model="form.time" :min="0" :max="24" :step="1" show-tooltip style="flex:1" />
              </div>
            </el-form-item>
            <el-form-item label="车流">
              <el-slider v-model="form.density" :min="0" :max="1" :step="0.1" show-tooltip />
            </el-form-item>
            <el-form-item label="自动保存">
               <el-switch v-model="form.autoSave" active-color="#13ce66" inactive-color="#ff4949"></el-switch>
            </el-form-item>
            
            <div class="form-actions">
              <el-button type="primary" class="glow-btn full-width" @click="onCondConfirm">
                <i class="el-icon-video-play"></i> 启动仿真
              </el-button>
            </div>
          </el-form>
        </el-card>

        <!-- Use empty space or add system stats here? For now, stick to Config -->
        <div class="system-status-mini">
           <div class="status-item">
              <span class="label">GPU Load</span>
              <el-progress :percentage="45" :color="customColors" :stroke-width="6" :show-text="false"></el-progress>
              <span class="value">45%</span>
           </div>
           <div class="status-item">
              <span class="label">Memory</span>
              <el-progress :percentage="62" :color="customColors" :stroke-width="6" :show-text="false"></el-progress>
              <span class="value">12GB</span>
           </div>
        </div>
      </div>

      <!-- COLUMN 2: VIEWPORT (CENTER STAGE) -->
      <div class="meta-col-center">
        <el-card class="meta-card video-card">
           <div class="video-header">
              <div class="live-dot" :class="{ 'off': viewMode === 'result' }"></div>
              <span>{{ viewMode === 'live' ? 'REAL-TIME SIMULATION VIEW' : 'DETECTION RESULT ANALYSIS' }}</span>
              <div class="video-actions">
                 <el-button v-if="viewMode === 'result'" size="tiny" type="primary" plain class="back-live-btn" @click="viewMode = 'live'">
                    <i class="el-icon-video-camera"></i> 返回实时画面
                 </el-button>
                 <i class="el-icon-full-screen action-icon"></i>
              </div>
           </div>
           
           <div class="video-content">
              <!-- Mode: Live -->
              <template v-if="viewMode === 'live'">
                  <video v-if="previewVideo" :src="previewVideo" controls class="main-video"></video>
                  <div v-else class="video-placeholder">
                     <div class="scanner-line"></div>
                     <i class="el-icon-camera"></i>
                     <span>等待仿真信号输入...</span>
                  </div>
                  <!-- Recording Overlay (Only in Live) -->
                  <div class="rec-overlay" v-if="previewVideo">
                     <div class="rec-pill" :class="{ recording: isRecording }" @click="toggleRecording">
                        <div class="rec-icon"></div>
                        <span>{{ isRecording ? formatTime(recordedTime) : 'REC' }}</span>
                     </div>
                  </div>
              </template>
              
              <!-- Mode: Result -->
              <template v-else>
                  <div class="result-large-view">
                      <img v-if="detectResult?.img" :src="detectResult.img" class="main-video" />
                      <div class="analysis-overlay">
                          <div class="ao-badge">CONFIDENCE: 98%</div>
                          <div class="ao-badge">OBJECTS: {{ detectResult?.list?.length || 0 }}</div>
                      </div>
                  </div>
              </template>
           </div>
        </el-card>
      </div>

      <!-- COLUMN 3: DATA & ANALYSIS (OUTPUTS) -->
      <div class="meta-col-right">
        <!-- Records List -->
        <el-card class="meta-card records-card">
          <div class="meta-section-title">
            <i class="el-icon-folder-opened"></i> 数据记录
          </div>
          <el-table :data="records" size="small" class="transparent-table" @row-click="previewRecord" height="100%">
            <el-table-column width="30">
               <template #default="scope">
                  <div class="indicator-bar" :class="{ active: currentRecord?.id === scope.row.id }"></div>
               </template>
            </el-table-column>
            <el-table-column prop="name" label="场景名称" show-overflow-tooltip />
            <el-table-column prop="status" label="状态" width="60" align="right">
               <template #default="scope">
                  <span class="status-tag" :class="scope.row.status">{{ scope.row.status === 'done' ? 'OK' : '...' }}</span>
               </template>
            </el-table-column>
          </el-table>
        </el-card>

        <!-- Detection Results -->
        <el-card class="meta-card detect-card">
           <div class="meta-section-title">
             <i class="el-icon-data-analysis"></i> 分析报告
             <el-button type="text" class="run-btn" @click="onDetect" :loading="detecting">运行检测</el-button>
           </div>
           
           <div class="detect-content-wrapper">
             <el-tabs v-model="activeTab" class="mini-tabs" stretch>
                <el-tab-pane label="数据统计" name="report">
                   <div class="detect-content">
                      <div v-if="detecting" class="loading-scan">
                         <i class="el-icon-loading"></i>
                         <span>Analyzing...</span>
                      </div>
                      <div v-else-if="detectResult" class="result-box">
                         <div class="score-circle">
                            <el-progress type="dashboard" :percentage="92" color="#00eaff" :width="70" :stroke-width="5">
                               <template #default="{ percentage }">
                                  <span class="score-text">{{ percentage }}</span>
                                  <span class="score-label">AVG</span>
                               </template>
                            </el-progress>
                         </div>
                         <div class="detect-list">
                            <div v-for="item in detectResult.list" :key="item.label" class="detect-item">
                               <span class="d-label">{{ item.label }}</span>
                               <div class="d-bar-bg">
                                  <div class="d-bar" :style="{ width: (item.score * 100) + '%' }"></div>
                               </div>
                               <span class="d-val">{{ item.count }}</span>
                            </div>
                         </div>
                      </div>
                      <div v-else class="empty-state">
                         <i class="el-icon-pie-chart"></i>
                         <span>暂无数据</span>
                      </div>
                   </div>
                </el-tab-pane>
                <el-tab-pane label="可视化结果" name="visual">
                   <div class="visual-content">
                      <div v-if="detecting" class="loading-scan">
                         <i class="el-icon-loading"></i>
                         <span>Rendering...</span>
                      </div>
                      <div v-else-if="detectResult" class="visual-box">
                         <img :src="detectResult.img" class="result-img" />
                         <div class="visual-overlay">
                             <el-button type="primary" size="mini" round class="project-btn" @click="viewMode = 'result'">
                                <i class="el-icon-monitor"></i> 大屏查看
                             </el-button>
                         </div>
                      </div>
                      <div v-else class="empty-state">
                         <i class="el-icon-picture-outline"></i>
                         <span>暂无视图</span>
                      </div>
                   </div>
                </el-tab-pane>
             </el-tabs>
           </div>
        </el-card>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { ElMessage } from 'element-plus';
import axios from 'axios';

const form = ref({ weather: '', time: 12, density: 0.5, autoSave: false });
const activeTab = ref('report');
const viewMode = ref('live'); // 'live' or 'result'

// 从数据库加载的仿真记录
const records = ref<any[]>([]);
const recordsLoading = ref(false);

const previewVideo = ref('');
const detectResult = ref<any>(null);
const detecting = ref(false);
const currentRecord = ref<any>(null);

const customColors = [
  {color: '#f56c6c', percentage: 20},
  {color: '#e6a23c', percentage: 40},
  {color: '#5cb87a', percentage: 60},
  {color: '#1989fa', percentage: 80},
  {color: '#6f7ad3', percentage: 100}
];

// Recording Logic
const isRecording = ref(false);
const recordedTime = ref(0);
let recordingInterval: any = null;

// ---------- 数据加载 ----------

async function loadRecords() {
  recordsLoading.value = true;
  try {
    const resp = await axios.get('/api/v1/simulation/history');
    const files = resp.data?.files || [];
    records.value = files.map((r: any) => ({
      id: r.id,
      name: r.mapType ? `${r.mapType} (d=${r.density})` : r.id,
      date: r.createdAt ? r.createdAt.substring(0, 10) : '',
      status: r.status === 'completed' || r.status === 'success' ? 'done' : 'pending',
      videoUrl: r.videoUrl || '',
      raw: r,
    }));
  } catch (e) {
    console.error('[SimToDetect] Failed to load records:', e);
    ElMessage.warning('无法加载仿真记录，请检查后端服务');
  } finally {
    recordsLoading.value = false;
  }
}

onMounted(() => {
  loadRecords();
});

// ---------- 交互逻辑 ----------

function toggleRecording() {
  if (isRecording.value) {
    isRecording.value = false;
    clearInterval(recordingInterval);
    ElMessage.success('录制完成');
  } else {
    isRecording.value = true;
    recordedTime.value = 0;
    detectResult.value = null;
    recordingInterval = setInterval(() => {
      recordedTime.value++;
    }, 1000);
  }
}

function saveRecording() {
  ElMessage.success('录像已保存到服务器');
  recordedTime.value = 0;
}

function formatTime(seconds: number) {
  const m = Math.floor(seconds / 60).toString().padStart(2, '0');
  const s = (seconds % 60).toString().padStart(2, '0');
  return `${m}:${s}`;
}

function previewRecord(row: any) {
  currentRecord.value = row;
  detectResult.value = null;
  // 显示仿真视频（静态文件由后端 /static 挂载）
  if (row.videoUrl) {
    previewVideo.value = row.videoUrl;
  } else {
    previewVideo.value = '';
  }
}

async function onDetect() {
  if (!currentRecord.value) {
    ElMessage.warning('请先在左侧选择一条仿真记录');
    return;
  }

  detecting.value = true;
  detectResult.value = null;

  try {
    const resp = await axios.post(
      `/api/v1/simulation/detect/${currentRecord.value.id}`
    );
    const data = resp.data;

    // 构建 UI 展示格式
    detectResult.value = {
      img: data.annotated_image || null,
      list: (data.summary || []).map((item: any) => ({
        label: item.label,
        score: item.score,
        count: item.count,
      })),
      avg_conf: data.avg_confidence,
      total: data.total_detections,
      frames: data.frames_analyzed,
    };

    ElMessage.success(
      `检测完成：分析 ${data.frames_analyzed} 帧，共发现 ${data.total_detections} 个目标`
    );
  } catch (e: any) {
    const detail = e?.response?.data?.detail || e?.message || '未知错误';
    ElMessage.error(`检测失败：${detail}`);
    console.error('[SimToDetect] Detection error:', e);
  } finally {
    detecting.value = false;
  }
}

async function onCondConfirm() {
  ElMessage.info('正在启动仿真，请稍候...');
  try {
    const resp = await axios.post('/api/v1/simulation/generate', {
      density: form.value.density,
      duration: 20,
      map: 'STSCSTSCS',
      time: form.value.time,
      mode: 'factory',
    });
    ElMessage.success('仿真生成完成，已添加到记录列表');
    previewVideo.value = resp.data.video_url_main || '';
    // 刷新记录列表
    await loadRecords();

    if (form.value.autoSave && !isRecording.value) {
      toggleRecording();
      ElMessage.info('已自动开启录制及保存');
    }
  } catch (e: any) {
    const detail = e?.response?.data?.detail || e?.message || '未知错误';
    ElMessage.error(`仿真失败：${detail}`);
  }
}
</script>

<style scoped>
/* Layout Architecture */
.sim2detect-container {
  width: 100%;
  height: 100%;
  box-sizing: border-box;
  padding: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: transparent;
}
.breadcrumb-container {
  padding: 12px 24px;
}
:deep(.el-breadcrumb__inner) {
  color: var(--meta-text-sub) !important;
  font-weight: 500 !important;
}
:deep(.el-breadcrumb__inner.is-link:hover) {
  color: #fff !important;
}
:deep(.el-breadcrumb__item:last-child .el-breadcrumb__inner) {
  color: #fff !important;
  font-weight: 600;
}
.meta-grid {
  flex: 1;
  display: flex;
  padding: 0 24px 24px 24px;
  gap: 20px;
  overflow: hidden;
}

/* Columns */
.meta-col-left {
  flex: 0 0 280px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.meta-col-center {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0; /* Flex fix */
}
.meta-col-right {
  flex: 0 0 320px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* Card System */
.meta-card {
  background: var(--meta-bg-panel);
  border: 1px solid var(--meta-border);
  box-shadow: var(--meta-shadow-panel);
  backdrop-filter: blur(20px);
  border-radius: 16px;
  color: #fff;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  --el-card-bg-color: transparent; /* Override Element Card default bg */
  --el-card-border-color: transparent; /* Override Element Card default border */
}
.meta-card:hover {
  background: var(--meta-bg-panel-hover);
  border-color: var(--meta-border-highlight);
}
:deep(.el-card__body) {
  padding: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.records-card, .detect-card {
  flex: 1; /* Split right column height 50/50 */
  min-height: 0;
}
.config-card {
  /* Auto height based on content */
  flex-shrink: 0;
}
.video-card {
  height: 100%;
}

/* Headers & Titles */
.meta-section-title {
  padding: 12px 20px;
  font-size: 0.95rem;
  font-weight: 700;
  color: #f8fafc;
  border-bottom: 1px solid var(--meta-border);
  display: flex;
  align-items: center;
  gap: 10px;
  background: rgba(255, 255, 255, 0.02);
  letter-spacing: 0.5px;
}
.meta-section-title i {
  color: var(--meta-primary);
  font-size: 1.1rem;
}
.run-btn {
  margin-left: auto;
  padding: 0;
  color: #f59e0b; /* Amber */
  font-weight: 600;
  letter-spacing: 0.5px;
}
.run-btn:hover { color: #fbbf24; }

/* Forms */
.meta-form {
  padding: 20px;
}
/* Form Labels */
:deep(.el-form-item__label) {
  color: var(--meta-text-sub);
  white-space: nowrap;
  font-weight: 500;
}
:deep(.el-input__wrapper), :deep(.el-select__wrapper) {
  background-color: rgba(15, 23, 42, 0.6);
  box-shadow: 0 0 0 1px var(--meta-border) inset;
  border-radius: 8px;
}
:deep(.el-input__inner) {
  color: #fff;
}
.slider-row {
  display: flex;
  align-items: center;
  gap: 12px;
  color: var(--meta-primary);
}
.form-actions {
  margin-top: 20px;
}
.glow-btn {
  width: 100%;
  background: linear-gradient(90deg, #0ea5e9, #0284c7);
  border: none;
  font-weight: 600;
  border-radius: 8px;
  height: 40px;
  box-shadow: 0 4px 12px rgba(14, 165, 233, 0.3);
  transition: all 0.2s;
}
.glow-btn:hover {
  transform: translateY(-2px);
  box-shadow: 0 6px 16px rgba(14, 165, 233, 0.5);
  background: linear-gradient(90deg, #38bdf8, #0ea5e9);
}

/* System Stats Mini */
.system-status-mini {
  padding: 16px;
  background: rgba(15, 23, 42, 0.4);
  border-radius: 12px;
  border: 1px solid var(--meta-border);
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.status-item {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 0.8rem;
  color: var(--meta-text-sub);
}
.status-item .label {
  width: 60px;
  font-weight: 600;
}
:deep(.el-progress) {
  flex: 1;
}

/* Center Video */
.video-header {
  height: 52px;
  display: flex;
  align-items: center;
  padding: 0 20px;
  background: rgba(15, 23, 42, 0.8);
  font-family: var(--font-main);
  color: #fff;
  border-bottom: 1px solid var(--meta-border);
  letter-spacing: 0.5px;
  font-weight: 600;
  font-size: 0.9rem;
}
.live-dot {
  width: 8px;
  height: 8px;
  background: #ef4444;
  border-radius: 50%;
  margin-right: 12px;
  box-shadow: 0 0 8px #ef4444;
  animation: pulse 2s infinite;
}
.live-dot.off { background: #94a3b8; box-shadow: none; animation: none; }
.video-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 16px;
}
.action-icon {
  cursor: pointer;
  opacity: 0.7;
  transition: opacity 0.2s;
  font-size: 1.1rem;
}
.action-icon:hover {
  opacity: 1;
  color: #fff;
}
.video-content {
  flex: 1;
  background: #000;
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}
.main-video {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.video-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  color: var(--meta-text-sub);
  gap: 16px;
}
.video-placeholder i {
  font-size: 48px;
  opacity: 0.5;
}
.scanner-line {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 2px;
  background: var(--meta-primary);
  box-shadow: 0 0 15px var(--meta-primary);
  opacity: 0.8;
  animation: scan 3s infinite linear;
}
@keyframes scan {
  0% { top: 0; opacity: 0; }
  10% { opacity: 1; }
  90% { opacity: 1; }
  100% { top: 100%; opacity: 0; }
}

/* Rec Overlay */
.rec-overlay {
  position: absolute;
  top: 20px;
  right: 20px;
}
.rec-pill {
  background: rgba(15, 23, 42, 0.8);
  border: 1px solid var(--meta-border);
  padding: 6px 16px;
  border-radius: 20px;
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  transition: all 0.3s;
  backdrop-filter: blur(4px);
  color: #fff;
  font-size: 0.85rem;
  font-weight: 600;
}
.rec-pill:hover {
  background: rgba(255, 255, 255, 0.1);
}
.rec-pill.recording {
  border-color: #ef4444;
  color: #ef4444;
  background: rgba(239, 68, 68, 0.1);
}
.rec-icon {
  width: 10px;
  height: 10px;
  background: #94a3b8;
  border-radius: 50%;
}
.rec-pill.recording .rec-icon {
  background: #ef4444;
  animation: pulse 1s infinite;
}

/* Right Column: Tables & Analysis */
.transparent-table {
  background: transparent;
  --el-table-bg-color: transparent;
  --el-table-tr-bg-color: transparent;
  --el-table-header-bg-color: transparent;
  --el-table-border-color: var(--meta-border);
  font-size: 0.85rem;
}
/* Deep selector for Table */
:deep(.el-table), :deep(.el-table__expanded-cell) {
  background-color: transparent;
}
:deep(.el-table) {
  background-color: transparent;
  height: 100%; /* Important for internal scroll */
}
:deep(.el-table__inner-wrapper) {
  height: 100% !important;
}
:deep(.el-table th), :deep(.el-table tr) {
  background-color: transparent;
}
:deep(.el-table th) {
  color: var(--meta-text-sub);
  border-bottom: 1px solid var(--meta-border) !important;
  font-weight: 600;
}
:deep(.el-table td) {
  color: #e2e8f0;
  border-bottom: 1px solid var(--meta-border) !important;
}
/* Custom row hover */
.transparent-table :deep(.el-table__row) {
  cursor: pointer;
  transition: all 0.2s;
}
.transparent-table :deep(.el-table__row:hover) {
  background: rgba(14, 165, 233, 0.05) !important;
}
.transparent-table :deep(.el-table__row.current-row) {
  background: rgba(14, 165, 233, 0.08) !important;
}
.transparent-table :deep(.el-table__row.current-row) td:first-child {
  border-left: 3px solid var(--meta-primary) !important;
}
.indicator-bar {
  width: 3px;
  height: 16px;
  background: transparent;
  border-radius: 2px;
}
.indicator-bar.active {
  background: var(--meta-primary);
  box-shadow: 0 0 8px var(--meta-primary);
}
.status-tag {
  font-family: var(--font-main);
  font-size: 0.7rem;
  padding: 2px 6px;
  border-radius: 4px;
  border: 1px solid #475569;
  color: #94a3b8;
  font-weight: 600;
}
.status-tag.done {
  border-color: #10b981;
  color: #10b981;
  background: rgba(16, 185, 129, 0.1);
}

/* Detection Content */
.detect-content {
  flex: 1;
  padding: 20px;
  display: flex;
  flex-direction: column;
}
.loading-scan {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: var(--meta-primary);
  font-size: 1.1rem;
  font-weight: 600;
  gap: 12px;
}
.loading-scan i {
  font-size: 2rem;
  animation: spin 1.5s linear infinite;
}
@keyframes spin {
  0% { transform: rotate(0deg); }
  100% { transform: rotate(360deg); }
}
.result-box {
  display: flex;
  gap: 20px;
  align-items: center;
  height: 100%;
}
.score-circle {
  flex-shrink: 0;
}
.score-text {
  display: block;
  font-size: 1.4rem;
  font-weight: bold;
  color: var(--meta-primary);
}
.score-label {
  font-size: 0.6rem;
  color: var(--meta-text-sub);
}
.detect-list {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.detect-item {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 0.85rem;
}
.d-label {
  width: 45px;
  text-align: right;
  color: var(--meta-text-sub);
  font-weight: 500;
}
.d-bar-bg {
  flex: 1;
  height: 6px;
  background: rgba(255,255,255,0.1);
  border-radius: 3px;
  overflow: hidden;
}
.d-bar {
  height: 100%;
  background: linear-gradient(90deg, #f59e0b, #f97316); /* Amber to Orange */
  border-radius: 3px;
}
.d-val {
  width: 24px;
  color: #fff;
  text-align: right;
  font-weight: 600;
}
.empty-state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: var(--meta-text-sub);
  gap: 8px;
}

/* Tabs & Visuals */
.detect-content-wrapper {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.mini-tabs {
  flex: 1;
  display: flex;
  flex-direction: column;
}
:deep(.mini-tabs .el-tabs__header) {
  margin: 0;
  background: rgba(0,0,0,0.1);
  border-bottom: 1px solid var(--meta-border);
}
:deep(.mini-tabs .el-tabs__item) {
  height: 40px;
  line-height: 40px;
  color: var(--meta-text-sub);
  font-size: 0.85rem;
}
:deep(.mini-tabs .el-tabs__item.is-active) {
  color: var(--meta-primary);
  font-weight: 600;
}
:deep(.mini-tabs .el-tabs__active-bar) {
  background-color: var(--meta-primary);
  height: 3px;
  border-radius: 3px 3px 0 0;
}
:deep(.mini-tabs .el-tabs__content) {
  flex: 1;
  padding: 0; /* Let content handle padding */
  overflow: hidden;
}
:deep(.mini-tabs .el-tab-pane) {
  height: 100%;
}

.visual-content {
  height: 100%;
  padding: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.visual-box {
  width: 100%;
  height: 100%;
  position: relative;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid var(--meta-border);
}
.result-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.visual-badge {
  position: absolute;
  top: 10px;
  right: 10px;
  background: rgba(15, 23, 42, 0.8);
  color: var(--meta-primary);
  border: 1px solid var(--meta-primary);
  padding: 4px 8px;
  font-size: 0.7rem;
  border-radius: 6px;
  font-family: var(--font-main);
  backdrop-filter: blur(4px);
}

@keyframes pulse {
  0% { opacity: 1; }
  50% { opacity: 0.5; }
  100% { opacity: 1; }
}
/* Result Projection */
.result-large-view {
  width: 100%;
  height: 100%;
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #000;
}
.analysis-overlay {
  position: absolute;
  bottom: 24px;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  gap: 16px;
  background: rgba(0, 0, 0, 0.7);
  padding: 8px 24px;
  border-radius: 24px;
  border: 1px solid rgba(0, 234, 255, 0.3);
  backdrop-filter: blur(4px);
}
.ao-badge {
  color: #00eaff;
  font-weight: bold;
  font-family: monospace;
  font-size: 1.1rem;
  text-shadow: 0 0 8px rgba(0, 234, 255, 0.5);
}

.visual-overlay {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  background: rgba(0,0,0,0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0;
  transition: opacity 0.3s;
}
.visual-box:hover .visual-overlay {
  opacity: 1;
}
.project-btn {
  background: var(--meta-primary);
  border: none;
  font-weight: bold;
  box-shadow: 0 0 10px rgba(0, 234, 255, 0.6);
  transform: scale(0.9);
  transition: transform 0.2s;
}
.project-btn:hover {
  transform: scale(1);
}

.livedot.off {
  background: #555;
  box-shadow: none;
  animation: none;
}
.back-live-btn {
  margin-right: 12px;
}
</style>
