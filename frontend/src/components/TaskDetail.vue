<template>
  <div class="task-report-container">
    <div class="breadcrumb-container">
       <el-breadcrumb separator="/">
        <el-breadcrumb-item :to="{ path: '/' }">首页</el-breadcrumb-item>
        <el-breadcrumb-item :to="{ path: '/tasks' }">任务管理</el-breadcrumb-item>
        <el-breadcrumb-item>分析报告 #{{ taskId }}</el-breadcrumb-item>
      </el-breadcrumb>
    </div>

    <!-- Header Summary Section -->
    <div class="report-header">
       <div class="rh-left">
          <div class="rh-title">
             <i class="el-icon-data-analysis"></i>
             <span>MISSION ANALYSIS REPORT</span>
          </div>
          <div class="rh-meta">
             <span class="meta-tag">ID: {{ taskId }}</span>
             <span class="meta-tag">SCENE: {{ taskData.name }}</span>
             <span class="meta-tag full-date">{{ taskData.created_at }}</span>
          </div>
       </div>
       <div class="rh-right">
          <div class="status-stamp" :class="taskData.status?.toLowerCase()">
             {{ taskData.status }}
          </div>
       </div>
    </div>

    <!-- KPI Grid -->
    <div class="kpi-grid">
       <div class="kpi-card">
          <div class="kpi-label">AVG CONFIDENCE</div>
          <div class="kpi-value text-cyan">94.2<small>%</small></div>
          <div class="kpi-bar"><div class="fill cyan" style="width: 94%"></div></div>
       </div>
       <div class="kpi-card">
          <div class="kpi-label">TOTAL OBJECTS</div>
          <div class="kpi-value text-purple">1,245</div>
          <div class="kpi-bar"><div class="fill purple" style="width: 75%"></div></div>
       </div>
       <div class="kpi-card">
          <div class="kpi-label">PROCESSING TIME</div>
          <div class="kpi-value">01:20<small>s</small></div>
          <div class="kpi-bar"><div class="fill" style="width: 40%"></div></div>
       </div>
       <div class="kpi-card">
          <div class="kpi-label">FPS PERFORMANCE</div>
          <div class="kpi-value">58.4</div>
          <div class="kpi-bar"><div class="fill" style="width: 95%"></div></div>
       </div>
    </div>

    <!-- Main Split Layout -->
    <div class="report-body">
       <!-- Left: Evidence (Visual) -->
       <div class="rb-col-visual">
          <div class="panel-title">VISUAL EVIDENCE</div>
          <div class="evidence-player">
             <img src="https://placehold.co/600x400/111/00eaff?text=REPLAY+EVIDENCE" class="evidence-img" />
             <div class="player-overlay">
                <i class="el-icon-video-play play-icon"></i>
                <div class="timeline"></div>
             </div>
             <!-- Decorative Corners -->
             <div class="corner c-tl"></div><div class="corner c-tr"></div>
             <div class="corner c-bl"></div><div class="corner c-br"></div>
          </div>
          <div class="download-section">
             <el-button type="primary" plain size="small" class="dl-btn">
                <i class="el-icon-download"></i> DOWNLOAD RAW VIDEO
             </el-button>
             <el-button type="primary" plain size="small" class="dl-btn">
                <i class="el-icon-document"></i> DOWNLOAD REPORT (PDF)
             </el-button>
          </div>
       </div>

       <!-- Right: Analytics (Data) -->
       <div class="rb-col-data">
          <!-- Mock Chart: Confidence Trend -->
          <div class="data-panel chart-panel">
             <div class="panel-title">CONFIDENCE TREND ANALYSIS</div>
             <div class="mock-chart">
                <!-- CSS generated bars -->
                <div class="chart-bar" v-for="n in 20" :key="n" :style="{height: Math.floor(Math.random() * 60 + 20) + '%'}"></div>
             </div>
             <div class="chart-axis">
                <span>00:00</span>
                <span>00:20</span>
                <span>00:40</span>
                <span>01:00</span>
             </div>
          </div>

          <!-- Class Distribution -->
          <div class="data-panel class-panel">
             <div class="panel-title">CLASS DISTRIBUTION</div>
             <div class="class-list">
                <div class="class-item">
                   <span class="lbl">CAR</span>
                   <div class="bar-container">
                      <div class="bar-fill cyan" style="width: 85%"></div>
                   </div>
                   <span class="val">85%</span>
                </div>
                <div class="class-item">
                   <span class="lbl">PEDESTRIAN</span>
                   <div class="bar-container">
                      <div class="bar-fill purple" style="width: 12%"></div>
                   </div>
                   <span class="val">12%</span>
                </div>
                <div class="class-item">
                   <span class="lbl">CYCLIST</span>
                   <div class="bar-container">
                      <div class="bar-fill" style="width: 3%"></div>
                   </div>
                   <span class="val">3%</span>
                </div>
             </div>
          </div>
          
          <!-- System Logs (Condensed) -->
          <div class="data-panel log-panel">
             <div class="panel-title">SYSTEM EVENT LOGS</div>
             <div class="log-list">
                <div class="log-item" v-for="(log, idx) in logs" :key="idx">
                   <span class="log-ts">{{ log.time }}</span>
                   <span class="log-type" :class="log.type">{{ log.type }}</span>
                   <span class="log-txt">{{ log.message }}</span>
                </div>
             </div>
          </div>
       </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import { useRoute } from 'vue-router';

const route = useRoute();
const taskId = ref(route.params.id || '1001');

const taskData = ref({
  id: 1001,
  type: 0,
  name: 'Urban_Daylight_Congestion_Test',
  status: 'COMPLETED',
  created_at: '2025-12-15 10:23',
  duration: '01:20',
});

const logs = ref([
 { time: '10:23:01', message: 'Task initialized', type: 'INFO' },
 { time: '10:23:05', message: 'Scene loaded: Urban_City', type: 'INFO' },
 { time: '10:23:45', message: 'Detection started', type: 'INFO' },
 { time: '10:24:20', message: 'Warning: Low FPS detected', type: 'WARN' },
 { time: '10:24:21', message: 'Task completed successfully', type: 'SUCCESS' },
]);
</script>

<style scoped>
.task-report-container {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: transparent;
  color: #fff;
  overflow-y: auto;
  overflow-x: hidden;
  padding-bottom: 32px;
}

.breadcrumb-container {
  padding: 16px 32px;
}
:deep(.el-breadcrumb__inner) { color: var(--meta-text-sub) !important; font-weight: 500 !important; }
:deep(.el-breadcrumb__item:last-child .el-breadcrumb__inner) { color: #fff !important; }

/* Header */
.report-header {
  padding: 0 32px 24px 32px;
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  border-bottom: 1px solid var(--meta-border);
}
.rh-title {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 1.8rem;
  font-weight: 800;
  letter-spacing: 1px;
  color: #fff;
}
.rh-title i { color: var(--meta-primary); filter: drop-shadow(0 0 8px rgba(14, 165, 233, 0.4)); }
.rh-meta {
  margin-top: 8px;
  display: flex;
  gap: 16px;
  color: var(--meta-text-sub);
  font-family: var(--font-main);
  font-size: 0.9rem;
}
.meta-tag {
  background: rgba(255,255,255,0.05);
  padding: 2px 8px;
  border-radius: 4px;
}

.status-stamp {
  font-size: 1rem;
  font-weight: 700;
  padding: 8px 24px;
  border: 1px solid rgba(255,255,255,0.2);
  border-radius: 8px;
  text-transform: uppercase;
  letter-spacing: 2px;
  opacity: 1;
  background: rgba(255,255,255,0.05);
  backdrop-filter: blur(10px);
}
.status-stamp.completed {
  color: #10b981;
  border-color: rgba(16, 185, 129, 0.3);
  background: rgba(16, 185, 129, 0.1);
  box-shadow: 0 0 15px rgba(16, 185, 129, 0.1);
}

/* KPI Grid */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 24px;
  padding: 24px 32px;
}
.kpi-card {
  background: var(--meta-bg-panel);
  border: 1px solid var(--meta-border);
  border-radius: 16px;
  padding: 20px 24px;
  backdrop-filter: blur(20px);
  box-shadow: var(--meta-shadow-panel);
  transition: transform 0.2s;
}
.kpi-card:hover {
  transform: translateY(-2px);
  background: var(--meta-bg-panel-hover);
  border-color: var(--meta-border-highlight);
}
.kpi-label {
  font-size: 0.75rem;
  color: var(--meta-text-sub);
  letter-spacing: 1px;
  margin-bottom: 8px;
  font-weight: 600;
}
.kpi-value {
  font-size: 2rem;
  font-weight: 700;
  color: #fff;
  margin-bottom: 12px;
  font-feature-settings: "tnum";
}
.kpi-value small { font-size: 1rem; opacity: 0.6; margin-left: 2px; }
.text-cyan { color: var(--meta-primary); }
.text-purple { color: #8b5cf6; }

.kpi-bar {
  height: 6px;
  background: rgba(255,255,255,0.1);
  border-radius: 3px;
  overflow: hidden;
}
.kpi-bar .fill { height: 100%; background: #fff; border-radius: 3px; }
.kpi-bar .fill.cyan { background: var(--meta-primary); }
.kpi-bar .fill.purple { background: #8b5cf6; }

/* Report Body */
.report-body {
  flex: 1;
  display: flex;
  gap: 32px;
  padding: 0 32px;
}
.rb-col-visual {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.rb-col-data {
  flex: 1.2;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.panel-title {
  font-size: 0.9rem;
  font-weight: 700;
  color: #f8fafc;
  border-left: 3px solid var(--meta-primary);
  padding-left: 12px;
  letter-spacing: 0.5px;
  margin-bottom: 16px;
}

/* Evidence Player */
.evidence-player {
  width: 100%;
  aspect-ratio: 16/9;
  background: #000;
  border-radius: 12px;
  position: relative;
  overflow: hidden;
  border: 1px solid var(--meta-border);
  box-shadow: 0 4px 20px rgba(0,0,0,0.3);
}
.evidence-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  opacity: 0.8;
}
.player-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  background: rgba(0,0,0,0.4);
  transition: background 0.3s;
}
.evidence-player:hover .player-overlay { background: rgba(0,0,0,0.2); }
.play-icon {
  font-size: 56px;
  color: #fff;
  opacity: 0.9;
  cursor: pointer;
  filter: drop-shadow(0 4px 12px rgba(0,0,0,0.5));
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}
.play-icon:hover { transform: scale(1.1); color: var(--meta-primary); }

.corner { display: none; }

.download-section {
  display: flex;
  gap: 16px;
}
.dl-btn { flex: 1; font-weight: 600; }

/* Data Panels */
.data-panel {
  background: var(--meta-bg-panel);
  border: 1px solid var(--meta-border);
  border-radius: 12px;
  padding: 24px;
  box-shadow: var(--meta-shadow-panel);
}

/* Chart */
.mock-chart {
  height: 140px;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 6px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--meta-border);
}
.chart-bar {
  flex: 1;
  background: linear-gradient(to top, rgba(14, 165, 233, 0.2), #0ea5e9);
  border-radius: 4px 4px 0 0;
  opacity: 0.8;
  transition: all 0.3s;
}
.chart-bar:hover { opacity: 1; background: #0ea5e9; }
.chart-axis {
  display: flex;
  justify-content: space-between;
  font-size: 0.75rem;
  color: var(--meta-text-sub);
  margin-top: 8px;
  font-weight: 500;
}

/* Class List */
.class-list {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.class-item {
  display: flex;
  align-items: center;
  gap: 16px;
}
.class-item .lbl { width: 90px; font-size: 0.75rem; color: var(--meta-text-sub); text-align: right; font-weight: 600; }
.class-item .val { width: 45px; font-size: 0.85rem; font-weight: 700; color: #fff; text-align: right; }
.bar-container { flex: 1; height: 8px; background: rgba(255,255,255,0.05); border-radius: 4px; overflow: hidden; }
.bar-fill { height: 100%; background: #94a3b8; border-radius: 4px; }
.bar-fill.cyan { background: var(--meta-primary); }
.bar-fill.purple { background: #8b5cf6; }

/* Log List */
.log-list {
  max-height: 140px;
  overflow-y: auto;
  font-family: var(--font-main);
  font-size: 0.8rem;
  padding-right: 8px;
}
.log-item {
  display: flex;
  gap: 16px;
  padding: 6px 0;
  border-bottom: 1px solid rgba(255,255,255,0.03);
}
.log-ts { color: var(--meta-text-sub); font-family: monospace; }
.log-type { font-weight: 700; width: 70px; font-size: 0.75rem; }
.log-type.INFO { color: #94a3b8; }
.log-type.WARN { color: #f59e0b; }
.log-type.SUCCESS { color: #10b981; }
.log-txt { color: #e2e8f0; }
</style>
