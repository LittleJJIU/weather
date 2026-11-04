<template>
  <teleport to="body">
    <div v-if="modelValue" ref="editorMaskRef" class="cre-mask" @click.self="closeEditor">
      <div class="cre-dialog">
        <header class="cre-header">
          <div>
            <h2>摄像头规则区域编辑器</h2>
            <p>{{ device?.name }} · 坐标按画面比例保存</p>
          </div>
          <div class="header-actions">
            <button type="button" @click="refreshPreview">刷新画面</button>
            <button type="button" class="close-btn" @click="closeEditor">×</button>
          </div>
        </header>

        <div class="cre-body">
          <section class="canvas-column">
            <div
              ref="stageRef"
              class="preview-stage"
              :style="{ aspectRatio: previewAspect }"
            >
              <img
                :src="previewUrl"
                alt="摄像头规则参考画面"
                @load="onPreviewLoaded"
                @error="onPreviewError"
              />
              <canvas
                ref="canvasRef"
                @click="addPoint"
              />
              <div v-if="previewLoading" class="stage-state">正在加载参考画面...</div>
              <div v-else-if="previewError" class="stage-state error">
                {{ previewError }}
              </div>
            </div>

            <div class="draw-toolbar">
              <div class="tool-grid">
                <button
                  v-for="tool in tools"
                  :key="tool.type"
                  type="button"
                  class="tool-btn"
                  :class="{ active: activeTool === tool.type }"
                  :style="{ '--tool-color': tool.color }"
                  @click="selectTool(tool.type)"
                >
                  <span class="tool-mark" />{{ tool.label }}
                </button>
              </div>

              <div v-if="activeTool === 'lane_direction'" class="lane-target">
                <span>关联车道</span>
                <select v-model="selectedLaneId">
                  <option value="" disabled>请选择车道</option>
                  <option v-for="lane in laneRegions" :key="lane.id" :value="lane.id">
                    {{ lane.name }}
                  </option>
                </select>
              </div>

              <div class="pending-actions">
                <span>{{ currentHint }}</span>
                <button type="button" :disabled="pendingPoints.length === 0" @click="undoPoint">撤销点</button>
                <button type="button" :disabled="pendingPoints.length === 0" @click="cancelDrawing">取消绘制</button>
                <button
                  v-if="isPolygonTool"
                  type="button"
                  class="finish-btn"
                  :disabled="pendingPoints.length < 3"
                  @click="finishShape"
                >完成区域
                </button>
              </div>
            </div>
          </section>

          <aside class="rule-panel">
            <div class="rule-note">
              <label for="camera-traffic-scene">监控场景</label>
              <select id="camera-traffic-scene" v-model="config.traffic_scene">
                <option value="road">普通路段 / 高速</option>
                <option value="signalized">信号灯路口</option>
              </select>
              <span>场景决定拥堵持续时间；路口采用系统设置中的较长排队门槛。</span>
              <strong>三步完成配置</strong>
              <span>绘制车道区域 → 设置车道方向 → 按需绘制禁止跨越的实线。</span>
              <span>所有车道的并集参与统计；总流量计数截面由系统自动生成，无需手工绘制。</span>
            </div>

            <div class="shape-list">
              <div v-if="allShapes.length === 0" class="empty-rules">尚未绘制规则</div>
              <div v-for="shape in allShapes" :key="shape.id" class="shape-row">
                <span class="shape-color" :style="{ background: toolFor(shape.type).color }" />
                <div class="shape-info">
                  <strong>{{ shape.name }}</strong>
                  <small>{{ toolFor(shape.type).label }} · {{ shape.points.length }} 点</small>
                </div>
                <label class="enabled-toggle">
                  <input v-model="shape.enabled" type="checkbox" @change="drawCanvas" />
                  启用
                </label>
                <button type="button" class="delete-shape" @click="deleteShape(shape)">删除</button>
              </div>
            </div>
          </aside>
        </div>

        <footer class="cre-footer">
          <span v-if="config.updated_at">上次保存：{{ formatTime(config.updated_at) }}</span>
          <span v-else>尚未保存规则配置</span>
          <div>
            <button type="button" class="danger-btn" :disabled="saving" @click="clearAll">清空全部</button>
            <button type="button" @click="closeEditor">取消</button>
            <button type="button" class="save-btn" :disabled="saving" @click="saveRules">
              {{ saving ? '保存中...' : '保存规则' }}
            </button>
          </div>
        </footer>
      </div>
    </div>
  </teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import request from '../utils/request';
import { ElMessage, ElMessageBox } from 'element-plus';

interface DeviceSummary { id: string; name: string; }
interface Point { x: number; y: number; }
type RegionType = 'lane';
type LineType = 'solid_boundary' | 'lane_direction';
type ShapeType = RegionType | LineType;
interface RuleShape {
  id: string;
  name: string;
  type: ShapeType;
  points: Point[];
  enabled: boolean;
  lane_id?: string;
}
interface CameraRuleConfig {
  version: number;
  device_id: string;
  traffic_scene: 'road' | 'signalized';
  regions: RuleShape[];
  lines: RuleShape[];
  updated_at?: string | null;
}
interface ToolDefinition {
  type: ShapeType;
  label: string;
  color: string;
  collection: 'regions' | 'lines';
}

const props = defineProps<{
  modelValue: boolean;
  device: DeviceSummary | null;
}>();
const emit = defineEmits<{ (event: 'update:modelValue', value: boolean): void }>();

const tools: ToolDefinition[] = [
  { type: 'lane', label: '车道区域', color: '#3b82f6', collection: 'regions' },
  { type: 'lane_direction', label: '车道方向', color: '#22c55e', collection: 'lines' },
  { type: 'solid_boundary', label: '实线边界', color: '#ef4444', collection: 'lines' },
];

const emptyConfig = (): CameraRuleConfig => ({
  version: 2,
  device_id: props.device?.id || '',
  traffic_scene: 'road',
  regions: [],
  lines: [],
  updated_at: null,
});

const config = ref<CameraRuleConfig>(emptyConfig());
const activeTool = ref<ShapeType>('lane');
const selectedLaneId = ref('');
const pendingPoints = ref<Point[]>([]);
const previewUrl = ref('');
const previewAspect = ref('16 / 9');
const previewLoading = ref(false);
const previewError = ref('');
const saving = ref(false);
const editorMaskRef = ref<HTMLElement | null>(null);
const stageRef = ref<HTMLElement | null>(null);
const canvasRef = ref<HTMLCanvasElement | null>(null);
let resizeObserver: ResizeObserver | null = null;

const polygonTypes = new Set<ShapeType>(['lane']);
const isPolygonTool = computed(() => polygonTypes.has(activeTool.value));
const laneRegions = computed(() => config.value.regions.filter(item => item.type === 'lane'));
const allShapes = computed(() => [...config.value.regions, ...config.value.lines]);

const toolFor = (type: ShapeType) => tools.find(item => item.type === type) || tools[0];
const currentTool = computed(() => toolFor(activeTool.value));
const currentHint = computed(() => {
  if (isPolygonTool.value) {
    return `点击画面添加顶点（当前 ${pendingPoints.value.length} 个），至少3点后完成`;
  }
  return pendingPoints.value.length === 0 ? '点击设置起点' : '点击设置终点，线段将自动完成';
});

const makeId = () => {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID();
  return `rule_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
};

const nextName = (type: ShapeType) => {
  const tool = toolFor(type);
  const count = allShapes.value.filter(item => item.type === type).length + 1;
  return `${tool.label}${count}`;
};

const closeEditor = () => {
  if (saving.value) return;
  emit('update:modelValue', false);
};

const loadRules = async () => {
  if (!props.device) return;
  try {
    const response = await request.get<CameraRuleConfig, CameraRuleConfig>(
      `/api/v1/settings/camera-rules/${encodeURIComponent(props.device.id)}`,
    );
    config.value = { ...emptyConfig(), ...response };
    if (!laneRegions.value.some(item => item.id === selectedLaneId.value)) {
      selectedLaneId.value = laneRegions.value[0]?.id || '';
    }
  } catch {
    config.value = emptyConfig();
    ElMessage.error('规则配置加载失败');
  }
  await nextTick();
  drawCanvas();
};

const refreshPreview = () => {
  if (!props.device) return;
  previewLoading.value = true;
  previewError.value = '';
  previewUrl.value = `/api/v1/devices/${encodeURIComponent(props.device.id)}/rule-preview?t=${Date.now()}`;
};

const onPreviewLoaded = (event: Event) => {
  const image = event.target as HTMLImageElement;
  previewAspect.value = `${image.naturalWidth || 16} / ${image.naturalHeight || 9}`;
  previewLoading.value = false;
  previewError.value = '';
  nextTick(resizeCanvas);
};

const onPreviewError = () => {
  previewLoading.value = false;
  previewError.value = '无法获取参考画面，请确认设备视频源可读取';
  nextTick(resizeCanvas);
};

const resizeCanvas = () => {
  const canvas = canvasRef.value;
  const stage = stageRef.value;
  if (!canvas || !stage) return;
  const rect = stage.getBoundingClientRect();
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(rect.width * ratio));
  canvas.height = Math.max(1, Math.round(rect.height * ratio));
  canvas.style.width = `${rect.width}px`;
  canvas.style.height = `${rect.height}px`;
  drawCanvas();
};

const addPoint = (event: MouseEvent) => {
  if (previewError.value || previewLoading.value) return;
  if (activeTool.value === 'lane_direction' && !selectedLaneId.value) {
    ElMessage.warning('请先绘制并选择一个车道区域');
    return;
  }
  const canvas = canvasRef.value;
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  pendingPoints.value.push({
    x: Math.min(1, Math.max(0, (event.clientX - rect.left) / Math.max(rect.width, 1))),
    y: Math.min(1, Math.max(0, (event.clientY - rect.top) / Math.max(rect.height, 1))),
  });
  if (!isPolygonTool.value && pendingPoints.value.length === 2) finishShape();
  else drawCanvas();
};

const selectTool = (type: ShapeType) => {
  if (pendingPoints.value.length) pendingPoints.value = [];
  activeTool.value = type;
  if (type === 'lane_direction' && !selectedLaneId.value) {
    selectedLaneId.value = laneRegions.value[0]?.id || '';
  }
  drawCanvas();
};

const finishShape = () => {
  const minimum = isPolygonTool.value ? 3 : 2;
  if (pendingPoints.value.length < minimum) return;
  if (activeTool.value === 'lane_direction' && !selectedLaneId.value) {
    ElMessage.warning('车道方向必须关联车道');
    return;
  }
  const shape: RuleShape = {
    id: makeId(),
    name: nextName(activeTool.value),
    type: activeTool.value,
    points: pendingPoints.value.map(point => ({ ...point })),
    enabled: true,
  };
  if (activeTool.value === 'lane_direction') shape.lane_id = selectedLaneId.value;

  if (activeTool.value === 'lane_direction') {
    config.value.lines = config.value.lines.filter(
      item => item.type !== 'lane_direction' || item.lane_id !== selectedLaneId.value,
    );
  }
  config.value[currentTool.value.collection].push(shape);
  pendingPoints.value = [];
  if (shape.type === 'lane') {
    selectedLaneId.value = shape.id;
    activeTool.value = 'lane_direction';
    ElMessage.info('车道区域已完成，请拖动设置该车道的合法方向');
  } else if (shape.type === 'lane_direction') {
    activeTool.value = 'lane';
  }
  drawCanvas();
};

const undoPoint = () => {
  pendingPoints.value.pop();
  drawCanvas();
};

const cancelDrawing = () => {
  pendingPoints.value = [];
  drawCanvas();
};

const deleteShape = (shape: RuleShape) => {
  config.value.regions = config.value.regions.filter(item => item.id !== shape.id);
  config.value.lines = config.value.lines.filter(
    item => item.id !== shape.id && item.lane_id !== shape.id,
  );
  if (selectedLaneId.value === shape.id) selectedLaneId.value = laneRegions.value[0]?.id || '';
  drawCanvas();
};

const clearAll = async () => {
  if (!allShapes.value.length) return;
  try {
    await ElMessageBox.confirm('确认清空该摄像头的全部规则区域？', '清空规则', {
      // Keep the confirmation inside the editor's elevated stacking context.
      appendTo: editorMaskRef.value || document.body,
      type: 'warning',
      confirmButtonText: '清空',
      cancelButtonText: '取消',
    });
  } catch {
    return;
  }
  config.value.regions = [];
  config.value.lines = [];
  selectedLaneId.value = '';
  pendingPoints.value = [];
  drawCanvas();
};

const saveRules = async () => {
  if (!props.device) return;
  const directedLaneIds = new Set(
    config.value.lines
      .filter(item => item.type === 'lane_direction' && item.enabled)
      .map(item => item.lane_id),
  );
  const missingDirection = config.value.regions.find(
    lane => lane.enabled && !directedLaneIds.has(lane.id),
  );
  if (missingDirection) {
    ElMessage.warning(`请先为“${missingDirection.name}”设置行驶方向`);
    selectedLaneId.value = missingDirection.id;
    activeTool.value = 'lane_direction';
    return;
  }
  saving.value = true;
  try {
    const response = await request.put<CameraRuleConfig, CameraRuleConfig>(
      `/api/v1/settings/camera-rules/${encodeURIComponent(props.device.id)}`,
      {
        version: 2,
        traffic_scene: config.value.traffic_scene,
        regions: config.value.regions,
        lines: config.value.lines,
      },
    );
    config.value = response;
    ElMessage.success('摄像头规则已保存并立即生效');
  } catch (error: any) {
    const detail = error?.response?.data?.detail;
    ElMessage.error(typeof detail === 'string' ? detail : '规则保存失败');
  } finally {
    saving.value = false;
  }
};

const drawShape = (ctx: CanvasRenderingContext2D, shape: RuleShape, width: number, height: number) => {
  if (!shape.enabled || !shape.points.length) return;
  const tool = toolFor(shape.type);
  const points = shape.points.map(point => ({ x: point.x * width, y: point.y * height }));
  ctx.save();
  ctx.strokeStyle = tool.color;
  ctx.fillStyle = `${tool.color}24`;
  ctx.lineWidth = Math.max(2, width / 500);
  ctx.beginPath();
  ctx.moveTo(points[0].x, points[0].y);
  points.slice(1).forEach(point => ctx.lineTo(point.x, point.y));
  if (polygonTypes.has(shape.type)) {
    ctx.closePath();
    ctx.fill();
  }
  ctx.stroke();

  if (shape.type === 'lane_direction' && points.length >= 2) {
    const start = points[0];
    const end = points[1];
    const angle = Math.atan2(end.y - start.y, end.x - start.x);
    const head = 12;
    ctx.beginPath();
    ctx.moveTo(end.x, end.y);
    ctx.lineTo(end.x - head * Math.cos(angle - Math.PI / 6), end.y - head * Math.sin(angle - Math.PI / 6));
    ctx.moveTo(end.x, end.y);
    ctx.lineTo(end.x - head * Math.cos(angle + Math.PI / 6), end.y - head * Math.sin(angle + Math.PI / 6));
    ctx.stroke();
  }

  const labelPoint = points[0];
  ctx.font = `${Math.max(12, width / 70)}px sans-serif`;
  ctx.fillStyle = tool.color;
  ctx.fillText(shape.name, labelPoint.x + 5, Math.max(14, labelPoint.y - 5));
  ctx.restore();
};

const drawCanvas = () => {
  const canvas = canvasRef.value;
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const width = canvas.width;
  const height = canvas.height;
  ctx.clearRect(0, 0, width, height);
  allShapes.value.forEach(shape => drawShape(ctx, shape, width, height));

  if (pendingPoints.value.length) {
    const tool = currentTool.value;
    const points = pendingPoints.value.map(point => ({ x: point.x * width, y: point.y * height }));
    ctx.save();
    ctx.strokeStyle = tool.color;
    ctx.fillStyle = tool.color;
    ctx.lineWidth = Math.max(2, width / 500);
    ctx.setLineDash([5, 5]);
    ctx.beginPath();
    ctx.moveTo(points[0].x, points[0].y);
    points.slice(1).forEach(point => ctx.lineTo(point.x, point.y));
    ctx.stroke();
    ctx.setLineDash([]);
    points.forEach(point => {
      ctx.beginPath();
      ctx.arc(point.x, point.y, Math.max(4, width / 250), 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.restore();
  }
};

const formatTime = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false });

watch(
  () => [props.modelValue, props.device?.id] as const,
  async ([visible]) => {
    if (!visible || !props.device) return;
    config.value = emptyConfig();
    activeTool.value = 'lane';
    selectedLaneId.value = '';
    pendingPoints.value = [];
    previewAspect.value = '16 / 9';
    refreshPreview();
    await loadRules();
    await nextTick();
    resizeObserver?.disconnect();
    if (stageRef.value) {
      resizeObserver = new ResizeObserver(resizeCanvas);
      resizeObserver.observe(stageRef.value);
    }
  },
  { immediate: true },
);

onBeforeUnmount(() => resizeObserver?.disconnect());
</script>

<style scoped>
.cre-mask {
  position: fixed; inset: 0; z-index: 3200; display: flex; align-items: center; justify-content: center;
  padding: 22px; background: rgba(2, 12, 30, 0.9); backdrop-filter: blur(8px);
}
.cre-dialog {
  width: min(1240px, 96vw); max-height: 94vh; display: flex; flex-direction: column;
  border: 1px solid rgba(0,234,255,.35); border-radius: 12px; overflow: hidden;
  background: #07162c; color: #dbeafe; box-shadow: 0 25px 80px rgba(0,0,0,.65);
}
.cre-header, .cre-footer { display: flex; align-items: center; justify-content: space-between; padding: 14px 18px; background: #0a2040; }
.cre-header { border-bottom: 1px solid rgba(255,255,255,.08); }
.cre-header h2 { margin: 0; font-size: 18px; color: #e6f9ff; }
.cre-header p { margin: 4px 0 0; font-size: 12px; color: #6f8baa; }
.header-actions, .cre-footer > div { display: flex; gap: 8px; }
button, select {
  border: 1px solid rgba(255,255,255,.16); border-radius: 5px; background: rgba(255,255,255,.06);
  color: #cdefff; padding: 7px 11px; cursor: pointer;
}
button:disabled { opacity: .45; cursor: not-allowed; }
.close-btn { font-size: 20px; line-height: 16px; }
.cre-body { display: grid; grid-template-columns: minmax(0, 1fr) 310px; gap: 14px; padding: 14px; overflow: hidden; }
.canvas-column { min-width: 0; overflow-y: auto; }
.preview-stage { position: relative; width: 100%; min-height: 280px; background: #020817; overflow: hidden; border: 1px solid rgba(0,234,255,.2); }
.preview-stage img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: fill; user-select: none; }
.preview-stage canvas { position: absolute; inset: 0; cursor: crosshair; }
.stage-state { position: absolute; inset: 0; display: grid; place-items: center; color: #94a3b8; background: rgba(2,8,23,.78); pointer-events: none; }
.stage-state.error { color: #fca5a5; }
.draw-toolbar { margin-top: 10px; padding: 10px; border: 1px solid rgba(255,255,255,.08); background: rgba(5,25,55,.75); border-radius: 7px; }
.tool-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.tool-btn { display: flex; align-items: center; justify-content: center; gap: 5px; font-size: 12px; padding: 7px 5px; }
.tool-btn.active { border-color: var(--tool-color); color: var(--tool-color); background: color-mix(in srgb, var(--tool-color) 12%, transparent); }
.tool-mark, .shape-color { width: 9px; height: 9px; border-radius: 2px; background: var(--tool-color); flex: 0 0 auto; }
.lane-target, .pending-actions { display: flex; align-items: center; gap: 8px; margin-top: 9px; font-size: 12px; color: #8ba5c2; }
.lane-target select { min-width: 180px; }
.lane-target option { color: #111827; }
.pending-actions span { flex: 1; }
.finish-btn, .save-btn { background: #0786b5; border-color: #00c8ff; color: #fff; }
.rule-panel { display: flex; flex-direction: column; min-height: 0; border-left: 1px solid rgba(255,255,255,.08); padding-left: 14px; }
.rule-note { display: flex; flex-direction: column; gap: 5px; padding: 10px; font-size: 12px; line-height: 1.45; background: rgba(0,200,255,.07); border: 1px solid rgba(0,200,255,.16); border-radius: 6px; }
.rule-note strong { color: #67e8f9; }
.rule-note span { color: #8199b4; }
.shape-list { margin-top: 10px; overflow-y: auto; min-height: 180px; }
.empty-rules { padding: 40px 0; text-align: center; color: #52677f; }
.shape-row { display: grid; grid-template-columns: 10px minmax(0,1fr) auto auto; align-items: center; gap: 8px; padding: 9px 5px; border-bottom: 1px solid rgba(255,255,255,.06); }
.shape-info { min-width: 0; display: flex; flex-direction: column; }
.shape-info strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; }
.shape-info small { color: #64748b; font-size: 10px; }
.enabled-toggle { font-size: 11px; color: #8ba5c2; white-space: nowrap; }
.delete-shape { padding: 4px 6px; color: #fda4af; font-size: 11px; }
.cre-footer { border-top: 1px solid rgba(255,255,255,.08); color: #657f9b; font-size: 12px; }
.danger-btn { color: #fda4af; border-color: rgba(244,63,94,.35); }
@media (max-width: 900px) {
  .cre-body { grid-template-columns: 1fr; overflow-y: auto; }
  .rule-panel { border-left: 0; border-top: 1px solid rgba(255,255,255,.08); padding: 12px 0 0; }
  .tool-grid { grid-template-columns: repeat(2, 1fr); }
}
</style>
