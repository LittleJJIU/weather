
<template>
  <div class="digital-twin-page">
    <header class="twin-header">
      <div class="header-left">
        <span class="status-dot"></span>
        <h1>数字孪生 / 场景重建</h1>
        <span class="dataset-tag">TUMTraf-V2X</span>
      </div>

      <router-link class="back-button" to="/monitor">
        返回实时感知
      </router-link>
    </header>

    <main class="twin-layout">
      <!-- 五路 RGB 相机 -->
      <section class="panel camera-panel">
        <div class="panel-header">
          <span class="panel-dot"></span>
          <span>多视角 RGB 相机</span>
          <span class="header-count">5 CAMERAS</span>
        </div>

        <div class="camera-grid">
          <div
            v-for="cam in cameras"
            :key="cam.key"
            class="camera-box"
          >
            <div class="camera-name">
              <span class="camera-indicator"></span>
              <span>{{ cam.label }}</span>
              <span class="camera-type">RGB</span>
            </div>

            <div class="camera-content">
              <img
                v-if="currentFrame && !cameraErrors[cam.key]"
                class="camera-image"
                :src="getCameraUrl(cam.key)"
                :alt="cam.label"
                @error="onCameraError(cam.key)"
              />

              <div v-else class="camera-placeholder">
                {{
                  cameraErrors[cam.key]
                    ? '图像加载失败'
                    : '等待数据'
                }}
              </div>
            </div>
          </div>
        </div>

        <div class="camera-footer">
          <span class="sync-indicator"></span>
          <span>
            {{
              currentFrame
                ? '多相机同步数据已连接'
                : '等待数据连接'
            }}
          </span>
        </div>
      </section>

      <!-- 三维场景 -->
      <section class="panel scene-panel">
        <div class="panel-header scene-header">
          <div class="scene-title">
            <span class="panel-dot"></span>
            <span>三维场景重建</span>
          </div>

          <div class="view-options">
            <button
              type="button"
              class="view-label"
              :class="{ active: viewMode === '3d' }"
              @click="viewMode = '3d'"
            >
              3D
            </button>

            <button
              type="button"
              class="view-label"
              :class="{ active: viewMode === 'bev' }"
              @click="viewMode = 'bev'"
            >
              BEV
            </button>
          </div>
        </div>

        <div class="scene-viewport">
          <PointCloudViewer
            v-if="currentFrame"
            :pointcloud-url="assetUrl(currentFrame.pointcloud)"
            :boxes-url="assetUrl(currentFrame.boxes)"
            :next-pointcloud-url="
              nextFrame
                ? assetUrl(nextFrame.pointcloud)
                : undefined
            "
            :next-boxes-url="
              nextFrame
                ? assetUrl(nextFrame.boxes)
                : undefined
            "
            :frame-index="frameIndex"
            :view-mode="viewMode"
            :show-tracks="showTracks"
            :selected-track-id="selectedTrackId"
            :focus-request-id="focusRequestId"
            tracks-url="/twin-data/replay/tracks.json"
            @frame-ready="onPointCloudReady"
            @tracks-loaded="onTracksLoaded"
            @focus-result="onFocusResult"
          />

          <div v-else class="scene-placeholder">
            {{ loadError || '正在连接场景数据...' }}
          </div>

          <div class="scene-badge">
            <span class="scene-badge-dot"></span>
            LiDAR + 3D GT
          </div>

          <!-- 新增：目标轨迹控制面板 -->
          <div class="track-panel">
            <div class="track-panel-title">
              <span>动态目标与运动轨迹</span>
              <span class="track-count">
                {{ trackRecords.length }} TRACKS
              </span>
            </div>

            <div class="track-panel-controls">
              <label class="track-checkbox">
                <input
                  v-model="showTracks"
                  type="checkbox"
                />
                <span>显示轨迹</span>
              </label>

              <select
                v-model="selectedTrackId"
                class="track-select"
                aria-label="选择目标轨迹"
              >
                <option value="">选择目标</option>

                <option
                  v-for="track in trackRecords"
                  :key="track.track_id"
                  :value="track.track_id"
                >
                  {{ trackLabel(track) }}
                </option>
              </select>

              <button
                class="focus-button"
                type="button"
                :disabled="!canFocus"
                @click="focusSelectedTrack"
              >
                聚焦
              </button>
            </div>

            <div
              v-if="selectedTrack"
              class="track-detail"
            >
              <div>
                <span class="detail-label">目标：</span>
                {{ selectedTrack.category }}
                · {{ shortId(selectedTrack.track_id) }}
              </div>

              <div>
                <span class="detail-label">位置：</span>
                <template v-if="selectedPosition">
                  ({{ formatCoord(selectedPosition.center[0]) }},
                  {{ formatCoord(selectedPosition.center[1]) }},
                  {{ formatCoord(selectedPosition.center[2]) }}) m
                </template>
                <template v-else>
                  当前帧无该目标
                </template>
              </div>

              <div>
                <span class="detail-label">轨迹：</span>
                {{ selectedTrack.points.length }} 个位置点
              </div>
            </div>

            <div
              v-if="focusMessage"
              class="focus-message"
            >
              {{ focusMessage }}
            </div>
          </div>
        </div>

        <!-- 时间轴 -->
        <div class="timeline">
          <button
            class="timeline-button"
            type="button"
            title="上一帧"
            :disabled="!hasFrames || frameIndex === 0"
            @click="previousFrame"
          >
            ◀
          </button>

          <button
            class="timeline-button play-button"
            type="button"
            :disabled="frames.length < 2"
            :title="playing ? '暂停' : '播放'"
            @click="togglePlay"
          >
            {{ playing ? 'Ⅱ' : '▶' }}
          </button>

          <input
            class="timeline-slider"
            type="range"
            min="0"
            :max="Math.max(frames.length - 1, 0)"
            :value="frameIndex"
            :disabled="!hasFrames"
            @input="onTimelineInput"
          />

          <button
            class="timeline-button"
            type="button"
            title="下一帧"
            :disabled="
              !hasFrames ||
              frameIndex === frames.length - 1
            "
            @click="nextFrameManual"
          >
            ▶
          </button>

          <span class="frame-label">
            Frame {{ hasFrames ? frameIndex + 1 : 0 }}
            / {{ frames.length }}
          </span>
        </div>
      </section>

      <!-- 场景信息 -->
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
            <span class="info-value">GT 3D Boxes</span>
          </div>

          <div class="info-item">
            <span class="info-name">运行模式</span>
            <span class="info-value">离线回放</span>
          </div>

          <div class="info-item">
            <span class="info-name">观察视角</span>
            <span class="info-value">
              {{ viewMode === 'bev' ? 'BEV 俯视' : '3D 三维' }}
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">相机数量</span>
            <span class="info-value">5 路</span>
          </div>

          <div class="info-item">
            <span class="info-name">当前帧</span>
            <span class="info-value">
              {{ hasFrames ? frameIndex + 1 : 0 }}
              / {{ frames.length }}
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">LiDAR 点数</span>
            <span class="info-value">
              {{
                currentFrame
                  ? currentFrame.point_count.toLocaleString()
                  : '--'
              }}
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">GT 目标数</span>
            <span class="info-value">
              {{ currentFrame?.object_count ?? '--' }}
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">目标轨迹数</span>
            <span class="info-value">
              {{ trackRecords.length || '--' }}
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">轨迹状态</span>
            <span
              class="info-value"
              :class="showTracks ? 'status-success' : ''"
            >
              {{ showTracks ? '已开启' : '已关闭' }}
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">时间戳</span>
            <span class="info-value timestamp">
              {{
                currentFrame
                  ? currentFrame.timestamp.toFixed(3) + ' s'
                  : '--'
              }}
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">图像同步差</span>
            <span class="info-value">
              {{ imageTimeDelta }} ms
            </span>
          </div>

          <div class="info-item">
            <span class="info-name">场景状态</span>
            <span
              class="info-value"
              :class="
                loadError
                  ? 'status-error'
                  : 'status-success'
              "
            >
              {{
                loadError
                  ? '连接失败'
                  : playing
                    ? '正在回放'
                    : currentFrame
                      ? '数据已连接'
                      : '连接中'
              }}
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
import {
  computed,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from 'vue';

import PointCloudViewer from './PointCloudViewer.vue';

type CameraKey =
  | 'north'
  | 'east'
  | 'south1'
  | 'south2'
  | 'vehicle';

type Vec3 = [number, number, number];

interface FrameMeta {
  index: number;
  frame_id: string;
  timestamp: number;
  image_timestamp: number;
  image: string;
  pointcloud: string;
  boxes: string;
  point_count: number;
  object_count: number;
  gt_image?: string;
  cameras: Record<CameraKey, string>;
}

interface TrackPoint {
  frame: number;
  timestamp: number;
  center: Vec3;
}

interface TrackRecord {
  track_id: string;
  category: string;
  frame_count: number;
  points: TrackPoint[];
}

const cameras: Array<{
  key: CameraKey;
  label: string;
}> = [
  { key: 'north', label: 'North' },
  { key: 'east', label: 'East' },
  { key: 'south1', label: 'South1' },
  { key: 'south2', label: 'South2' },
  { key: 'vehicle', label: 'Vehicle' }
];

const frames = ref<FrameMeta[]>([]);
const frameIndex = ref(0);
const playing = ref(false);
const loadError = ref('');

const viewMode = ref<'3d' | 'bev'>('3d');

// 轨迹相关状态
const showTracks = ref(false);
const trackRecords = ref<TrackRecord[]>([]);
const selectedTrackId = ref('');
const focusRequestId = ref(0);
const focusMessage = ref('');

const cameraErrors = ref<
  Partial<Record<CameraKey, boolean>>
>({});

const hasFrames = computed(
  () => frames.value.length > 0
);

const currentFrame = computed<FrameMeta | null>(
  () => frames.value[frameIndex.value] ?? null
);

const nextFrame = computed<FrameMeta | null>(
  () => frames.value[frameIndex.value + 1] ?? null
);

const selectedTrack = computed(
  () =>
    trackRecords.value.find(
      track => track.track_id === selectedTrackId.value
    ) ?? null
);

const selectedPosition = computed(
  () =>
    selectedTrack.value?.points.find(
      point => point.frame === frameIndex.value
    ) ?? null
);

const canFocus = computed(
  () =>
    !!currentFrame.value &&
    !!selectedTrackId.value &&
    !!selectedPosition.value
);

const imageTimeDelta = computed(() => {
  if (!currentFrame.value) return '--';

  return (
    Math.abs(
      currentFrame.value.timestamp -
      currentFrame.value.image_timestamp
    ) * 1000
  ).toFixed(1);
});

const PLAY_INTERVAL_MS = 1000;

let timer: ReturnType<typeof setTimeout> | null = null;
let manifestController: AbortController | null = null;
let disposed = false;

const readyPointcloudUrl = ref('');
const imageCache = new Set<string>();

function assetUrl(path: string): string {
  return '/twin-data/' +
    path.replace(/^\.\//, '').replace(/^\/+/, '');
}

function getCameraUrl(key: CameraKey): string {
  const path = currentFrame.value?.cameras?.[key];
  return path ? assetUrl(path) : '';
}

function onCameraError(key: CameraKey) {
  cameraErrors.value = {
    ...cameraErrors.value,
    [key]: true
  };
}

function onTracksLoaded(records: TrackRecord[]) {
  trackRecords.value = [...records].sort((a, b) =>
    a.category.localeCompare(b.category) ||
    a.track_id.localeCompare(b.track_id)
  );

  // 默认选择第一条轨迹
  if (
    !selectedTrackId.value &&
    trackRecords.value.length
  ) {
    selectedTrackId.value =
      trackRecords.value[0].track_id;
  }
}

function shortId(id: string): string {
  return id.slice(0, 12);
}

function trackLabel(track: TrackRecord): string {
  return (
    `${track.category} · ` +
    `${shortId(track.track_id)} ` +
    `(${track.frame_count}帧)`
  );
}

function formatCoord(value: number): string {
  return value.toFixed(2);
}

function focusSelectedTrack() {
  if (!canFocus.value) {
    focusMessage.value = '该目标在当前帧没有位置数据';
    return;
  }

  // 每次点击递增，允许连续聚焦同一个目标
  focusRequestId.value++;
  focusMessage.value = '';
}

function onFocusResult(
  success: boolean,
  message: string
) {
  focusMessage.value = message;

  if (!success) {
    console.warn('[DigitalTwin] 聚焦失败:', message);
  }
}

// 切换目标或时间轴时清除旧提示
watch(
  [selectedTrackId, frameIndex],
  () => {
    focusMessage.value = '';
  }
);

function preloadImages(frame: FrameMeta | null) {
  if (!frame) return;

  for (const cam of cameras) {
    const path = frame.cameras[cam.key];
    if (!path) continue;

    const url = assetUrl(path);

    if (imageCache.has(url)) continue;

    imageCache.add(url);

    const image = new Image();
    image.src = url;

    image.onerror = () => {
      imageCache.delete(url);
    };
  }
}

function clearPlayTimer() {
  if (timer !== null) {
    clearTimeout(timer);
    timer = null;
  }
}

function pause() {
  playing.value = false;
  clearPlayTimer();
}

function scheduleNextFrame() {
  clearPlayTimer();

  if (!playing.value || !currentFrame.value) {
    return;
  }

  const expectedUrl = assetUrl(
    currentFrame.value.pointcloud
  );

  if (readyPointcloudUrl.value !== expectedUrl) {
    return;
  }

  if (frameIndex.value >= frames.value.length - 1) {
    pause();
    return;
  }

  timer = setTimeout(() => {
    timer = null;

    if (!playing.value) return;

    setFrame(frameIndex.value + 1);
  }, PLAY_INTERVAL_MS);
}

function setFrame(index: number) {
  if (!hasFrames.value) return;

  const next = Math.max(
    0,
    Math.min(index, frames.value.length - 1)
  );

  if (next === frameIndex.value) return;

  clearPlayTimer();

  frameIndex.value = next;
  cameraErrors.value = {};
  readyPointcloudUrl.value = '';

  preloadImages(frames.value[next + 1] ?? null);
}

function previousFrame() {
  pause();
  setFrame(frameIndex.value - 1);
}

function nextFrameManual() {
  pause();
  setFrame(frameIndex.value + 1);
}

function onTimelineInput(event: Event) {
  const target = event.target as HTMLInputElement;

  pause();
  setFrame(Number(target.value));
}

function onPointCloudReady(url: string) {
  if (!currentFrame.value) return;

  if (
    url !== assetUrl(currentFrame.value.pointcloud)
  ) {
    return;
  }

  readyPointcloudUrl.value = url;
  scheduleNextFrame();
}

function togglePlay() {
  if (frames.value.length < 2) return;

  if (playing.value) {
    pause();
    return;
  }

  if (frameIndex.value >= frames.value.length - 1) {
    setFrame(0);
  }

  playing.value = true;
  scheduleNextFrame();
}

async function loadManifest() {
  loadError.value = '';

  manifestController = new AbortController();

  try {
    const response = await fetch(
      '/twin-data/replay/manifest_multicam.json',
      {
        signal: manifestController.signal,
        cache: 'no-cache'
      }
    );

    if (!response.ok) {
      throw new Error(
        `manifest 请求失败：HTTP ${response.status}`
      );
    }

    const data: unknown = await response.json();

    if (!Array.isArray(data) || !data.length) {
      throw new Error('没有可用的回放帧');
    }

    const valid = data.every((item: any) =>
      typeof item.pointcloud === 'string' &&
      typeof item.boxes === 'string' &&
      typeof item.timestamp === 'number' &&
      typeof item.image_timestamp === 'number' &&
      typeof item.point_count === 'number' &&
      typeof item.object_count === 'number' &&
      item.cameras &&
      cameras.every(
        cam => typeof item.cameras[cam.key] === 'string'
      )
    );

    if (!valid) {
      throw new Error('manifest 数据字段不完整');
    }

    if (disposed) return;

    frames.value = data as FrameMeta[];
    frameIndex.value = 0;

    preloadImages(frames.value[0]);
    preloadImages(frames.value[1] ?? null);
  } catch (error) {
    if (disposed) return;

    if (
      error instanceof Error &&
      error.name === 'AbortError'
    ) {
      return;
    }

    loadError.value =
      error instanceof Error
        ? error.message
        : '场景数据加载失败';

    console.error('[DigitalTwin]', error);
  }
}

onMounted(() => {
  void loadManifest();
});

onBeforeUnmount(() => {
  disposed = true;
  pause();
  manifestController?.abort();
  imageCache.clear();
});
</script>

<style scoped>
.digital-twin-page {
  width: 100%;
  height: 100dvh;
  min-height: 600px;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  padding: 12px;
  gap: 10px;
  overflow: hidden;
  background: #061638;
  color: #dbeafe;
  font-family: 'Microsoft YaHei', 'Segoe UI', sans-serif;
}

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
  flex-shrink: 0;
  background: #22d3ee;
  border-radius: 50%;
  box-shadow: 0 0 10px #22d3ee;
}

.dataset-tag {
  color: #38bdf8;
  font-size: 12px;
  font-weight: 600;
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
  font-size: 13px;
  text-decoration: none;
  white-space: nowrap;
}

.back-button:hover {
  background: #15549a;
}

.twin-layout {
  width: 100%;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: grid;
  grid-template-columns:
    minmax(0, 25fr)
    minmax(0, 60fr)
    minmax(0, 15fr);
  grid-template-rows: minmax(0, 1fr);
  gap: 10px;
}

.panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  box-sizing: border-box;
  padding: 10px;
  background: #0c2654;
  border: 1px solid #1765a1;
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
  flex-shrink: 0;
  background: #38bdf8;
  border-radius: 50%;
}

.header-count {
  margin-left: auto;
  color: #64748b;
  font-size: 10px;
  font-weight: 500;
}

/* 五路相机 */
.camera-panel {
  height: 100%;
}

.camera-grid {
  flex: 1;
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
  box-sizing: border-box;
  padding: 8px;
  background: #07152f;
  border: 1px solid #194a7a;
  overflow: hidden;
}

.camera-box:last-child {
  grid-column: 1 / -1;
}

.camera-name {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 20px;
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

.camera-type {
  margin-left: auto;
  color: #547aa6;
  font-size: 10px;
}

.camera-content {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  justify-content: center;
  align-items: center;
  overflow: hidden;
}

.camera-image {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  object-position: center;
}

.camera-placeholder {
  color: #64748b;
  font-size: 12px;
}

.camera-footer {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: 0 0 24px;
  padding-top: 5px;
  color: #7da8c7;
  font-size: 11px;
}

.sync-indicator {
  width: 6px;
  height: 6px;
  background: #22c55e;
  border-radius: 50%;
}

/* 三维场景 */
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
  background: transparent;
  border: 1px solid #1d4f81;
  color: #64748b;
  font-family: inherit;
  font-size: 11px;
  cursor: pointer;
}

.view-label.active {
  color: #67e8f9;
  background: #0b3b68;
  border-color: #38bdf8;
}

.view-label:hover {
  border-color: #38bdf8;
}

.scene-viewport {
  position: relative;
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: #06152c;
  border: 1px solid #194a7a;
}

.scene-viewport :deep(.pointcloud-viewer) {
  flex: 1;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
}

.scene-placeholder {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #93c5fd;
  font-size: 13px;
}

.scene-badge {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  color: #93c5fd;
  font-size: 10px;
  background: rgba(3, 15, 35, 0.78);
  border: 1px solid rgba(56, 189, 248, 0.25);
  pointer-events: none;
}

.scene-badge-dot {
  width: 5px;
  height: 5px;
  background: #22c55e;
  border-radius: 50%;
}

/* 新增：轨迹聚焦面板 */
.track-panel {
  position: absolute;
  top: 42px;
  right: 12px;
  z-index: 5;

  width: 300px;
  max-width: calc(100% - 24px);

  box-sizing: border-box;
  padding: 10px;

  background: rgba(5, 22, 49, 0.94);
  border: 1px solid #265d8c;
  border-radius: 5px;
  box-shadow: 0 4px 18px rgba(0, 0, 0, 0.3);
}

.track-panel-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding-bottom: 9px;
  color: #7dd3fc;
  font-size: 12px;
  font-weight: 700;
}

.track-count {
  color: #64748b;
  font-size: 10px;
  font-weight: 400;
}

.track-panel-controls {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.track-checkbox {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  color: #cbd5e1;
  font-size: 10px;
  white-space: nowrap;
  cursor: pointer;
}

.track-checkbox input {
  width: 12px;
  height: 12px;
  margin: 0;
  accent-color: #38bdf8;
}

.track-select {
  flex: 1;
  min-width: 0;
  height: 26px;
  padding: 0 4px;
  color: #e0f2fe;
  background: #102f5d;
  border: 1px solid #356793;
  border-radius: 3px;
  outline: none;
  font-size: 10px;
}

.track-select:focus {
  border-color: #38bdf8;
}

.track-select option {
  color: #e0f2fe;
  background: #102f5d;
}

.focus-button {
  height: 26px;
  padding: 0 9px;
  flex-shrink: 0;
  color: #e0f2fe;
  background: #164b80;
  border: 1px solid #328aca;
  border-radius: 3px;
  font-size: 11px;
  cursor: pointer;
}

.focus-button:hover:not(:disabled) {
  background: #1d639f;
}

.focus-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.track-detail {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-top: 9px;
  padding-top: 8px;
  border-top: 1px solid #24476f;
  color: #bdd9ec;
  font-size: 10px;
  line-height: 1.5;
}

.detail-label {
  color: #7a9dba;
}

.focus-message {
  margin-top: 7px;
  color: #67e8f9;
  font-size: 10px;
}

/* 时间轴 */
.timeline {
  display: flex;
  align-items: center;
  gap: 9px;
  height: 48px;
  min-height: 48px;
  padding-top: 8px;
  box-sizing: border-box;
}

.timeline-button {
  width: 32px;
  height: 30px;
  flex-shrink: 0;
  background: #123c76;
  color: #93c5fd;
  border: 1px solid #2563a4;
  font-size: 12px;
  cursor: pointer;
}

.timeline-button:hover:not(:disabled) {
  background: #15549a;
}

.timeline-button:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.play-button {
  color: #67e8f9;
}

.timeline-slider {
  flex: 1;
  min-width: 0;
  accent-color: #38bdf8;
  cursor: pointer;
}

.frame-label {
  color: #cbd5e1;
  font-size: 12px;
  white-space: nowrap;
}

/* 场景信息 */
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
  padding: 12px 4px;
  border-bottom: 1px solid #25456b;
}

.info-name {
  color: #94a3b8;
  font-size: 12px;
}

.info-value {
  color: #e2e8f0;
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.timestamp {
  font-size: 12px;
}

.status-success {
  color: #4ade80;
}

.status-error {
  color: #f87171;
}

.info-footer {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-top: 14px;
  color: #64748b;
  font-size: 10px;
  letter-spacing: 1px;
}

.footer-dot {
  width: 6px;
  height: 6px;
  background: #22d3ee;
  border-radius: 50%;
}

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
    min-height: 0;
    overflow-y: auto;
  }

  .twin-layout {
    display: flex;
    flex-direction: column;
    flex: 0 0 auto;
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

@media (max-width: 520px) {
  .digital-twin-page {
    padding: 8px;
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

  .track-panel {
    top: 42px;
    right: 6px;
    width: 278px;
    max-width: calc(100% - 12px);
  }

  .view-label {
    padding: 3px 6px;
  }
}
</style>
