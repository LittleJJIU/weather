
<template>
  <div class="digital-twin-page">

    <!-- ================= 顶部标题栏 ================= -->
    <header class="twin-header">
      <div class="header-left">
        <span class="status-dot"></span>

        <h1>数字孪生 / 场景重建</h1>

        <span class="dataset-tag">TUMTraf-V2X</span>
      </div>

      <router-link
        class="back-button"
        to="/monitor"
      >
        返回实时感知
      </router-link>
    </header>

    <!-- ================= 主体布局 ================= -->
    <main class="twin-layout">

      <!-- ========== 左侧：RGB 相机 ========== -->
      <section class="panel camera-panel">

        <div class="panel-header">
          <span class="panel-dot"></span>
          <span>多视角 RGB 相机</span>
        </div>

        <div class="camera-grid">

          <div
            v-for="camera in cameras"
            :key="camera.key"
            class="camera-box"
          >
            <div class="camera-name">
              <span class="camera-indicator"></span>
              {{ camera.label }}
            </div>

            <div class="camera-content">
              <span class="waiting-text">
                等待数据接入
              </span>
            </div>
          </div>

        </div>
      </section>

      <!-- ========== 中间：三维场景 ========== -->
      <section class="panel scene-panel">

        <div class="panel-header scene-header">
          <div class="scene-title">
            <span class="panel-dot"></span>
            <span>三维场景重建</span>
          </div>

          <div class="view-options">
            <span class="view-label active">3D</span>
            <span class="view-label">BEV</span>
          </div>
        </div>

        <!-- Three.js 渲染区域 -->
        <div class="scene-viewport">

          <div class="scene-placeholder">
            <div class="point-cloud-icon">◇</div>

            <h2>LiDAR Point Cloud</h2>

            <p>等待接入 Three.js 点云渲染</p>

            <p>RGB + LiDAR + GT 3D Boxes</p>
          </div>

        </div>

        <!-- 时间轴 -->
        <div class="timeline">

          <button
            class="timeline-button"
            type="button"
            disabled
          >
            ◀
          </button>

          <input
            class="timeline-slider"
            type="range"
            min="0"
            max="100"
            value="0"
            disabled
          />

          <button
            class="timeline-button"
            type="button"
            disabled
          >
            ▶
          </button>

          <span class="frame-label">
            Frame -- / --
          </span>

        </div>
      </section>

      <!-- ========== 右侧：场景信息 ========== -->
      <aside class="panel info-panel">

        <div class="panel-header">
          <span class="panel-dot"></span>
          <span>场景信息</span>
        </div>

        <div class="info-list">

          <div class="info-item">
            <span class="info-name">数据集</span>
            <span class="info-value">TUMTraf-V2X</span>
          </div>

          <div class="info-item">
            <span class="info-name">输入模态</span>
            <span class="info-value">RGB + LiDAR</span>
          </div>

          <div class="info-item">
            <span class="info-name">三维标注</span>
            <span class="info-value">待加载</span>
          </div>

          <div class="info-item">
            <span class="info-name">运行模式</span>
            <span class="info-value">离线回放</span>
          </div>

          <div class="info-item">
            <span class="info-name">相机数量</span>
            <span class="info-value">5 路</span>
          </div>

          <div class="info-item">
            <span class="info-name">当前帧</span>
            <span class="info-value">--</span>
          </div>

          <div class="info-item">
            <span class="info-name">场景状态</span>
            <span class="info-value status-waiting">
              等待数据
            </span>
          </div>

        </div>

        <div class="info-footer">
          <span class="footer-dot"></span>
          DIGITAL TWIN SYSTEM
        </div>

      </aside>

    </main>
  </div>
</template>

<script setup lang="ts">

// 五路 RGB 相机
const cameras = [
  {
    key: 'north',
    label: 'North'
  },
  {
    key: 'east',
    label: 'East'
  },
  {
    key: 'south1',
    label: 'South1'
  },
  {
    key: 'south2',
    label: 'South2'
  },
  {
    key: 'vehicle',
    label: 'Vehicle'
  }
];

</script>

<style scoped>

/* ============================================
   1. 页面根容器
   使用 dvh 适配浏览器视口
============================================ */

.digital-twin-page {
  width: 100%;

  height: 100dvh;
  min-height: 600px;

  display: flex;
  flex-direction: column;

  box-sizing: border-box;

  padding: 12px;
  gap: 10px;

  background: #061638;
  color: #dbeafe;

  overflow: hidden;

  font-family:
    'Microsoft YaHei',
    'Segoe UI',
    sans-serif;
}

/* ============================================
   2. 顶部标题栏
============================================ */

.twin-header {
  width: 100%;
  height: 42px;

  flex: 0 0 42px;

  display: flex;
  align-items: center;
  justify-content: space-between;

  gap: 12px;
}

.header-left {
  display: flex;
  align-items: center;

  gap: 12px;

  min-width: 0;
}

.header-left h1 {
  margin: 0;

  font-size: 18px;
  font-weight: 700;

  color: #e0f2fe;
}

.status-dot {
  width: 8px;
  height: 8px;

  background: #22d3ee;
  border-radius: 50%;

  box-shadow: 0 0 10px #22d3ee;
}

.dataset-tag {
  font-size: 12px;
  font-weight: 600;

  color: #38bdf8;
}

.back-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;

  padding: 8px 16px;

  color: #7dd3fc;
  background: #103568;

  border: 1px solid #38bdf8;
  border-radius: 4px;

  text-decoration: none;
  white-space: nowrap;

  font-size: 13px;

  transition: 0.2s;
}

.back-button:hover {
  background: #15549a;
}

/* ============================================
   3. 主体三栏布局
============================================ */

.twin-layout {
  width: 100%;

  flex: 1 1 auto;

  min-height: 0;
  min-width: 0;

  display: grid;

  grid-template-columns:
    minmax(0, 25fr)
    minmax(0, 60fr)
    minmax(0, 15fr);

  grid-template-rows:
    minmax(0, 1fr);

  gap: 10px;
}

/* ============================================
   4. 公共面板样式
============================================ */

.panel {
  display: flex;
  flex-direction: column;

  min-width: 0;
  min-height: 0;

  box-sizing: border-box;

  background: #0c2654;

  border: 1px solid #1765a1;

  padding: 10px;

  overflow: hidden;
}

.panel-header {
  display: flex;
  align-items: center;

  gap: 8px;

  height: 30px;
  min-height: 30px;

  flex-shrink: 0;

  color: #67e8f9;

  font-size: 14px;
  font-weight: 700;
}

.panel-dot {
  width: 5px;
  height: 5px;

  background: #38bdf8;
  border-radius: 50%;

  box-shadow: 0 0 5px #38bdf8;
}

/* ============================================
   5. 左侧五路相机
============================================ */

.camera-panel {
  height: 100%;
}

.camera-grid {
  flex: 1 1 auto;

  min-height: 0;
  min-width: 0;

  display: grid;

  grid-template-columns:
    repeat(2, minmax(0, 1fr));

  grid-template-rows:
    repeat(3, minmax(0, 1fr));

  gap: 10px;
}

.camera-box {
  min-width: 0;
  min-height: 0;

  display: flex;
  flex-direction: column;

  padding: 8px;

  box-sizing: border-box;

  background: #07152f;

  border: 1px solid #194a7a;

  overflow: hidden;
}

/* Vehicle 独占第三行 */
.camera-box:last-child {
  grid-column: 1 / -1;
}

.camera-name {
  display: flex;
  align-items: center;

  gap: 6px;

  color: #93c5fd;

  font-size: 13px;
  font-weight: 600;
}

.camera-indicator {
  width: 5px;
  height: 5px;

  background: #22d3ee;
  border-radius: 50%;
}

.camera-content {
  flex: 1;

  min-height: 0;

  display: flex;
  justify-content: center;
  align-items: center;
}

.waiting-text {
  font-size: 12px;
  color: #64748b;
}

/* ============================================
   6. 中间三维场景
============================================ */

.scene-panel {
  height: 100%;
}

.scene-header {
  justify-content: space-between;
}

.scene-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.view-options {
  display: flex;
  gap: 6px;
}

.view-label {
  padding: 3px 10px;

  border: 1px solid #1d4f81;

  color: #64748b;

  font-size: 11px;
}

.view-label.active {
  color: #67e8f9;

  background: #0b3b68;

  border-color: #38bdf8;
}

.scene-viewport {
  flex: 1 1 auto;

  min-height: 0;
  min-width: 0;

  display: flex;
  justify-content: center;
  align-items: center;

  background: #06152c;

  border: 1px solid #194a7a;

  overflow: hidden;
}

.scene-placeholder {
  text-align: center;

  color: #94a3b8;
}

.point-cloud-icon {
  font-size: 56px;

  color: #38bdf8;

  margin-bottom: 20px;
}

.scene-placeholder h2 {
  font-size: 20px;

  margin-bottom: 18px;
}

.scene-placeholder p {
  font-size: 12px;

  margin: 10px 0;
}

/* ============================================
   7. 时间轴
============================================ */

.timeline {
  height: 48px;
  min-height: 48px;

  flex-shrink: 0;

  display: flex;
  align-items: center;

  gap: 10px;

  padding-top: 8px;

  box-sizing: border-box;
}

.timeline-button {
  width: 34px;
  height: 30px;

  flex-shrink: 0;

  background: #123c76;

  color: #93c5fd;

  border: 1px solid #2563a4;

  font-size: 13px;

  cursor: not-allowed;
}

.timeline-slider {
  flex: 1;

  min-width: 0;

  accent-color: #38bdf8;
}

.frame-label {
  font-size: 12px;

  color: #cbd5e1;

  white-space: nowrap;
}

/* ============================================
   8. 右侧场景信息
============================================ */

.info-panel {
  height: 100%;

  overflow-y: auto;
}

.info-list {
  flex: 1;
}

.info-item {
  display: flex;
  flex-direction: column;

  gap: 8px;

  padding: 14px 4px;

  border-bottom: 1px solid #25456b;
}

.info-name {
  font-size: 12px;
  color: #94a3b8;
}

.info-value {
  font-size: 13px;

  color: #e2e8f0;

  font-weight: 600;

  overflow-wrap: anywhere;
}

.status-waiting {
  color: #fbbf24;
}

.info-footer {
  display: flex;
  align-items: center;

  gap: 8px;

  padding-top: 14px;

  font-size: 10px;

  color: #64748b;

  letter-spacing: 1px;
}

.footer-dot {
  width: 6px;
  height: 6px;

  background: #22d3ee;

  border-radius: 50%;
}

/* ============================================
   9. 中小屏幕适配
============================================ */

@media (max-width: 1100px) {

  .twin-layout {
    grid-template-columns:
      minmax(0, 27fr)
      minmax(0, 53fr)
      minmax(0, 20fr);
  }

}

@media (max-width: 850px) {

  .digital-twin-page {
    height: 100dvh;
    min-height: 0;

    overflow-y: auto;
  }

  .twin-layout {
    flex: 0 0 auto;

    display: flex;
    flex-direction: column;
  }

  .camera-panel {
    height: 450px;
    flex-shrink: 0;
  }

  .scene-panel {
    height: 500px;
    flex-shrink: 0;
  }

  .info-panel {
    height: auto;
    min-height: 260px;
    flex-shrink: 0;
  }

}

/* ============================================
   10. 小屏幕适配
============================================ */

@media (max-width: 520px) {

  .digital-twin-page {
    padding: 8px;
  }

  .header-left {
    gap: 6px;
  }

  .header-left h1 {
    font-size: 14px;
  }

  .dataset-tag {
    display: none;
  }

  .back-button {
    padding: 6px 8px;

    font-size: 11px;
  }

  .camera-panel {
    height: 400px;
  }

  .scene-panel {
    height: 450px;
  }

}

</style>
