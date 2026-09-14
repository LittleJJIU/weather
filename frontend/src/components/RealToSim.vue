<template>
  <div class="real2sim-container">
    <div class="breadcrumb-container">
       <el-breadcrumb separator="/">
        <el-breadcrumb-item :to="{ path: '/' }">首页</el-breadcrumb-item>
        <el-breadcrumb-item>视频流驱动仿真 (Real-to-Sim)</el-breadcrumb-item>
      </el-breadcrumb>
    </div>

    <!-- Main Split View -->
    <div class="r2s-grid">
      <!-- Left: Real World Video -->
      <div class="r2s-panel real-panel">
        <div class="panel-header">
           <div class="header-left">
             <i class="el-icon-video-camera-solid"></i>
             <span class="panel-title">真实路采画面</span>
           </div>
           <div class="tag-real">REALITY INPUT</div>
        </div>
        
        <div class="video-display">
           <!-- Decorative Corners -->
           <div class="corner c-tl"></div><div class="corner c-tr"></div>
           <div class="corner c-bl"></div><div class="corner c-br"></div>
           
           <div class="video-placeholder" v-if="!realVideoSrc">
              <el-upload
                class="upload-demo"
                drag
                action="https://jsonplaceholder.typicode.com/posts/"
                :on-success="handleUploadSuccess"
                :before-upload="beforeUpload"
                :show-file-list="false"
                accept="video/*"
                >
                <div class="upload-content">
                  <i class="el-icon-upload"></i>
                  <div class="el-upload__text">
                    DROP SOURCE VIDEO
                    <br><span class="sub-text">点击或拖拽上传真实路测视频</span>
                  </div>
                </div>
              </el-upload>
           </div>
           
           <div v-else class="video-wrapper">
              <video :src="realVideoSrc" class="r2s-video" controls></video>
              <div class="close-btn" @click="clearVideo">
                 <i class="el-icon-close"></i>
              </div>
           </div>
        </div>
      </div>

      <!-- Center: Sync Status (Optional Connector) -->
      <!-- <div class="sync-connector">
         <i class="el-icon-sort"></i>
      </div> -->

      <!-- Right: Simulation Digital Twin -->
      <div class="r2s-panel sim-panel">
        <div class="panel-header">
           <div class="header-left">
             <i class="el-icon-cpu"></i>
             <span class="panel-title">仿真数字孪生</span>
           </div>
           <div class="tag-sim">DIGITAL TWIN</div>
        </div>
        
        <div class="video-display">
           <!-- Decorative Corners -->
           <div class="corner c-tl"></div><div class="corner c-tr"></div>
           <div class="corner c-bl"></div><div class="corner c-br"></div>
           
           <div class="video-placeholder" v-if="!simVideoSrc">
              <div class="loading-anim">
                 <div class="scan-grid"></div>
              </div>
              <i class="el-icon-monitor" style="font-size:48px; margin-bottom:16px; opacity:0.7;"></i>
              <div class="status-text">Awaiting Input Signal...</div>
           </div>
           <video v-else :src="simVideoSrc" class="r2s-video" controls></video>
        </div>
      </div>
    </div>

    <!-- Bottom Control Bar -->
    <div class="r2s-controls-bar">
       <div class="control-panel">
          <div class="cp-left">
             <el-button circle class="play-btn" @click="togglePlay">
                <i :class="isPlaying ? 'el-icon-video-pause' : 'el-icon-video-play'"></i>
             </el-button>
             <div class="time-group">
                <span class="curr-time">00:12:45</span>
                <span class="divider">/</span>
                <span class="total-time">00:45:00</span>
             </div>
          </div>
          
          <div class="cp-center">
             <el-slider v-model="progress" :show-tooltip="false" class="sci-fi-slider"></el-slider>
          </div>
          
          <div class="cp-right">
             <div class="stat-box">
                <span class="s-label">FPS</span>
                <span class="s-val">60.0</span>
             </div>
             <div class="stat-box">
                <span class="s-label">DELAY</span>
                <span class="s-val">12ms</span>
             </div>
             <div class="stat-box">
                <span class="s-label">OBJECTS</span>
                <span class="s-val">24</span>
             </div>
          </div>
       </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { useRoute } from 'vue-router';
import { ElMessage } from 'element-plus';

const route = useRoute();
const realVideoSrc = ref('');
const simVideoSrc = ref('');
const progress = ref(30);
const isPlaying = ref(false);

onMounted(() => {
    if(route.query.source) {
        realVideoSrc.value = route.query.source as string;
        // Auto-trigger sim loading for demo effect
        setTimeout(() => {
             simVideoSrc.value = 'https://www.w3schools.com/html/mov_bbb.mp4'; // Placeholder/Demo
             isPlaying.value = true;
        }, 1500);
    }
});

function handleUploadSuccess(response: any, file: any) {
  realVideoSrc.value = URL.createObjectURL(file.raw);
  // Mock sim start logic
  setTimeout(() => {
     simVideoSrc.value = 'https://www.w3schools.com/html/mov_bbb.mp4';
     isPlaying.value = true;
  }, 1500);
}

function beforeUpload(file: File) {
  const isVideo = file.type.startsWith('video/');
  if (!isVideo) {
    ElMessage.error('Invalid format! Please upload a video file.');
    return false;
  }
  return true;
}

function clearVideo() {
  realVideoSrc.value = '';
  simVideoSrc.value = '';
  isPlaying.value = false;
}

function togglePlay() {
  isPlaying.value = !isPlaying.value;
}
</script>

<style scoped>
/* Container & Layout */
.real2sim-container {
  width: 100%;
  height: 100%;
  padding: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: transparent;
}
.breadcrumb-container {
  padding: 16px 24px;
}
:deep(.el-breadcrumb__inner) {
  color: var(--meta-text-sub) !important;
  font-weight: 500 !important;
}
:deep(.el-breadcrumb__item:last-child .el-breadcrumb__inner) {
  color: #fff !important;
}

/* Grid Layout */
.r2s-grid {
  flex: 1;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 24px;
  padding: 0 24px 16px 24px;
  overflow: hidden;
  width: 100%;
  box-sizing: border-box;
}

/* Panel Common */
.r2s-panel {
  flex: 1;
  background: var(--meta-bg-panel);
  border: 1px solid var(--meta-border);
  border-radius: 16px;
  display: flex;
  flex-direction: column;
  backdrop-filter: blur(20px);
  position: relative;
  overflow: hidden;
  box-shadow: var(--meta-shadow-panel);
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
}
.r2s-panel:hover {
  background: var(--meta-bg-panel-hover);
  border-color: var(--meta-border-highlight);
}

/* Real Panel Styling */
.real-panel {
  border-top: 1px solid rgba(14, 165, 233, 0.3);
}
.real-panel .panel-header {
  background: linear-gradient(90deg, rgba(14, 165, 233, 0.08), transparent);
  border-bottom: 1px solid rgba(14, 165, 233, 0.1);
}
.tag-real {
  border: 1px solid rgba(14, 165, 233, 0.3);
  color: #0ea5e9;
  background: rgba(14, 165, 233, 0.05);
  box-shadow: 0 0 12px rgba(14, 165, 233, 0.1);
}

/* Sim Panel Styling */
.sim-panel {
  border-top: 1px solid rgba(139, 92, 246, 0.3);
}
.sim-panel .panel-header {
  background: linear-gradient(90deg, rgba(139, 92, 246, 0.08), transparent);
  border-bottom: 1px solid rgba(139, 92, 246, 0.1);
}
.tag-sim {
  border: 1px solid rgba(139, 92, 246, 0.3);
  color: #a855f7;
  background: rgba(139, 92, 246, 0.05);
  box-shadow: 0 0 12px rgba(139, 92, 246, 0.1);
}

/* Header */
.panel-header {
  height: 56px;
  display: flex;
  align-items: center;
  padding: 0 24px;
  justify-content: space-between;
}
.header-left {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 1.1rem;
  font-weight: 600;
  letter-spacing: 0.5px;
  color: #f8fafc;
}
.header-left i {
  font-size: 1.2rem;
  opacity: 0.8;
  color: var(--meta-text-sub);
}
.tag-real, .tag-sim {
  font-size: 0.7rem;
  padding: 4px 10px;
  border-radius: 6px;
  font-family: var(--font-main);
  letter-spacing: 0.5px;
  font-weight: 700;
}

/* Video Display Area */
.video-display {
  flex: 1;
  background: rgba(0,0,0,0.4);
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}
.video-wrapper {
  width: 100%;
  height: 100%;
  position: relative;
}
.r2s-video {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.close-btn {
  position: absolute;
  top: 12px;
  right: 12px;
  width: 36px;
  height: 36px;
  background: rgba(0, 0, 0, 0.5);
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  color: #fff;
  transition: all 0.2s;
  z-index: 10;
  backdrop-filter: blur(4px);
}
.close-btn:hover {
  background: rgba(239, 68, 68, 0.8);
  border-color: transparent;
  transform: rotate(90deg);
}

/* Placeholders */
.video-placeholder {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: var(--meta-text-sub);
}
.upload-content {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
  color: var(--meta-primary);
}
.upload-content i {
  font-size: 64px;
  filter: drop-shadow(0 0 15px rgba(14, 165, 233, 0.3));
}
:deep(.el-upload-dragger) {
  background: transparent !important;
  border: 2px dashed rgba(14, 165, 233, 0.2) !important;
  border-radius: 16px;
  width: 100%;
  max-width: 400px;
  height: 240px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.3s;
}
:deep(.el-upload-dragger:hover) {
  border-color: var(--meta-primary) !important;
  background: rgba(14, 165, 233, 0.05) !important;
  transform: scale(1.02);
}
.sub-text {
  font-size: 0.85rem;
  color: var(--meta-text-sub);
  margin-top: 12px;
  display: block;
}

/* Control Bar */
.r2s-controls-bar {
  height: 88px;
  background: transparent;
  padding: 0 24px 24px 24px;
  flex-shrink: 0;
}
.control-panel {
  width: 100%;
  height: 100%;
  background: rgba(15, 23, 42, 0.7);
  border: 1px solid var(--meta-border);
  border-radius: 20px;
  display: flex;
  align-items: center;
  padding: 0 32px;
  gap: 32px;
  box-shadow: 0 8px 32px rgba(0,0,0,0.2);
  backdrop-filter: blur(20px);
}
.cp-left {
  display: flex;
  align-items: center;
  gap: 24px;
}
.play-btn {
  width: 48px;
  height: 48px;
  border-radius: 50%;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #fff;
  border: none;
  font-size: 1.4rem;
  color: var(--meta-primary);
  box-shadow: 0 4px 12px rgba(0,0,0,0.1);
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}
.play-btn:hover {
  transform: scale(1.05);
  box-shadow: 0 0 20px rgba(255, 255, 255, 0.4);
}
.time-group {
  font-family: var(--font-main);
  font-size: 1.1rem;
  display: flex;
  gap: 8px;
  color: #fff;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.divider { color: rgba(255,255,255,0.2); }
.total-time { color: rgba(255,255,255,0.4); }

.cp-center {
  flex: 1;
}
.sci-fi-slider {
  --el-slider-main-bg-color: var(--meta-primary);
  --el-slider-runway-bg-color: rgba(255,255,255,0.1);
  --el-slider-button-size: 20px;
}
:deep(.sci-fi-slider .el-slider__bar) {
  background: linear-gradient(90deg, #38bdf8, #0ea5e9);
}
:deep(.sci-fi-slider .el-slider__button) {
  border: 3px solid #fff;
  background: var(--meta-primary);
  box-shadow: 0 2px 8px rgba(0,0,0,0.2);
}

.cp-right {
  display: flex;
  gap: 32px;
}
.stat-box {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}
.s-label {
  font-size: 0.7rem;
  color: var(--meta-text-sub);
  letter-spacing: 1px;
  font-weight: 600;
}
.s-val {
  font-size: 1.25rem;
  font-weight: 700;
  font-family: var(--font-main);
  color: #fff;
  font-feature-settings: "tnum";
}

/* Loading Anim */
.loading-anim {
  width: 64px;
  height: 64px;
  border-radius: 50%;
  border: 3px solid rgba(139, 92, 246, 0.1);
  border-top-color: #a855f7;
  animation: spin 1s infinite linear;
  margin-bottom: 24px;
}
@keyframes spin {
  to { transform: rotate(360deg); }
}

/* Remove corner decorations for cleaner look */
.corner { display: none; }
</style>
