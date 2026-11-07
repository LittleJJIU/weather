<template>
  <div class="d3d-page">
    <header class="page-head">
      <div>
        <div class="eyebrow">INTELLIGENT PERCEPTION / 3D PERCEPTION</div>
        <h1>三维感知 <span>CoopDet3D</span></h1>
        <p>TUMTraf-V2X · RGB + LiDAR · 模型评估与离线检测可视化</p>
      </div>
      <div class="head-actions">
        <span class="state"><i></i>推理服务待接入</span>
        <a class="back" href="/monitor">返回智能感知</a>
      </div>
    </header>

    <nav class="perception-tabs" aria-label="三维感知模块">
      <button type="button" :class="{active: moduleTab === 'metrics'}" @click="moduleTab = 'metrics'">
        <span class="tab-number">01</span><span>性能指标展示</span>
      </button>
      <button type="button" :class="{active: moduleTab === 'detection'}" @click="moduleTab = 'detection'">
        <span class="tab-number">02</span><span>三维检测</span>
      </button>
      <span class="tab-meta">{{ moduleTab === 'metrics' ? 'CoopDet3D · 50 样本 / 7 类评估' : 'RGB + LiDAR · 离线结果回放' }}</span>
    </nav>
    <template v-if="moduleTab === 'metrics'">
    <div class="summary-grid">
      <div class="metric primary"><div class="metric-label">3D mAP <small>7 类评估</small></div><strong>93.82<span>%</span></strong><div class="metric-foot">平均检测精度</div></div>
      <div class="metric primary"><div class="metric-label">NDS <small>7 类评估</small></div><strong>93.60<span>%</span></strong><div class="metric-foot">综合检测得分</div></div>
      <div class="metric"><div class="metric-label">mATE</div><strong>0.1694<span> m</span></strong><div class="metric-foot">平均平移误差 · 越低越好</div></div>
      <div class="metric"><div class="metric-label">mASE</div><strong>0.0573</strong><div class="metric-foot">平均尺度误差 · 越低越好</div></div>
      <div class="metric"><div class="metric-label">mAOE</div><strong>0.0399<span> rad</span></strong><div class="metric-foot">平均方向误差 · 越低越好</div></div>
    </div>

    <div class="main-grid metrics-panels">
      <section class="panel class-panel">
        <div class="panel-title"><span>03</span> 分类别 AP <em>PER-CLASS RESULTS</em></div>
        <div class="class-items"><div class="class-item" v-for="item in classScores" :key="item.name"><div class="class-name">{{ item.name }}</div><div class="progress"><div :style="{ width: `${item.value}%` }"></div></div><strong>{{ item.value.toFixed(1) }}%</strong></div></div>
      </section>

      <section class="panel details-panel">
        <div class="panel-title"><span>04</span> 模型与评估信息 <em>MODEL INFO</em></div>
        <dl><div><dt>模型</dt><dd>CoopDet3D</dd></div><div><dt>数据集</dt><dd>TUMTraf-V2X</dd></div><div><dt>输入模态</dt><dd>RGB + LiDAR</dd></div><div><dt>融合模块</dt><dd>ConvFuser</dd></div><div><dt>点云编码器</dt><dd>PointPillars</dd></div><div><dt>检测头</dt><dd>TransFusion Head</dd></div><div><dt>评估样本</dt><dd>50 帧</dd></div><div><dt>评估类别</dt><dd>7 类</dd></div><div><dt>运行状态</dt><dd class="pending">离线结果 / 未部署推理 API</dd></div></dl>
      </section>
    </div>
    </template>
    <template v-else>
      <div class="detection-intro">
        <div><strong>三维检测 / 真实结果回放</strong><p>当前展示服务器已保存的 CoopDet3D 预测结果；未来可接入同步 RGB 视频和 LiDAR 点云流。</p></div>
        <span class="offline-tag">离线可视化 · 非实时推理</span>
      </div>
      <div class="main-grid detection-panels">
      <section class="panel input-panel">
        <div class="panel-title"><span>01</span> 多模态输入 <em>INPUT SOURCES</em></div>
        <div class="input-grid">
          <div class="input-card"><div class="input-heading"><span>RGB 视频流</span><b>待接入</b></div><div class="input-placeholder"><svg viewBox="0 0 64 64" fill="none" stroke="currentColor" stroke-width="2"><rect x="7" y="13" width="38" height="38" rx="5"/><path d="m45 26 13-8v28L45 38"/><circle cx="26" cy="32" r="8"/></svg><p>相机视频 / 视频文件</p></div><div class="input-footer">预计支持 RTSP / 上传视频</div></div>
          <div class="input-card"><div class="input-heading"><span>LiDAR 点云</span><b>待接入</b></div><div class="input-placeholder"><svg viewBox="0 0 64 64" fill="none" stroke="currentColor" stroke-width="2"><circle cx="32" cy="32" r="4"/><circle cx="32" cy="32" r="15" stroke-dasharray="3 5"/><circle cx="32" cy="32" r="25" stroke-dasharray="5 5"/><path d="M32 32 53 18"/></svg><p>雷达数据 / PCD 文件</p></div><div class="input-footer">预计支持点云文件 / 数据流</div></div>
        </div>
        <div class="pipeline"><span>RGB 特征提取</span><i>+</i><span>PointPillars</span><i>→</i><span>ConvFuser</span><i>→</i><span>TransFusion Head</span></div>
      </section>

      <section class="panel preview-panel">
        <div class="panel-title"><span>02</span> 三维检测输出 <em>DETECTION OUTPUT</em></div>
        <div class="replay-toolbar">
          <strong class="dual-replay-title">RGB 3D + BEV 同步回放</strong>
          <span class="frame-counter">{{ frames.length ? `Frame ${String(frameIndex + 1).padStart(3, '0')} / ${frames.length}` : '等待回放数据' }}</span>
        </div>
        <div class="dual-viewport">
          <div class="dual-view">
            <div class="dual-view-title">RGB 三维检测</div>
            <div class="dual-view-image">
              <img v-if="currentFrame && rgbUrl && !rgbError" :src="rgbUrl" :alt="`第 ${frameIndex + 1} 帧 RGB 三维检测`" @load="preloadNextFrame" @error="rgbError = true" />
              <div v-else class="result-empty">
                <strong>{{ rgbError ? 'RGB 图片加载失败' : loadError || '正在加载 RGB 结果...' }}</strong>
              </div>
            </div>
          </div>
          <div class="dual-view">
            <div class="dual-view-title">BEV 鸟瞰检测</div>
            <div class="dual-view-image">
              <img v-if="currentFrame && bevUrl && !bevError" :src="bevUrl" :alt="`第 ${frameIndex + 1} 帧 BEV 鸟瞰检测`" @error="bevError = true" />
              <div v-else class="result-empty">
                <strong>{{ bevError ? 'BEV 图片加载失败' : loadError || '正在加载 BEV 结果...' }}</strong>
              </div>
            </div>
          </div>
        </div>
        <div class="replay-controls">
          <button type="button" :disabled="!frames.length || frameIndex === 0" @click="stepFrame(-1)">上一帧</button>
          <button type="button" :disabled="frames.length < 2" @click="togglePlayback">{{ playing ? '暂停' : '播放' }}</button>
          <input type="range" min="0" :max="Math.max(frames.length - 1, 0)" :value="frameIndex"
                 :disabled="!frames.length" aria-label="选择回放帧" @input="onFrameSlider" />
          <button type="button" :disabled="!frames.length || frameIndex === frames.length - 1" @click="stepFrame(1)">下一帧</button>
        </div>
        <div class="result-note"><span class="dot"></span>真实离线检测结果 · 无在线推理 · {{ currentFrame ? `样本 ${currentFrame.frame_id}` : '数据待连接' }}</div>
      </section>

      </div>
    </template>
    <footer>指标来源：CoopDet3D 服务器输出 outputs/performance_eval_20261103/eval.log；本页仅采用该次 50 样本、7 类评估口径。权重与评估运行命令的对应关系待进一步核验；不代表正式全类别测试集指标。</footer>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';

const moduleTab = ref<'metrics' | 'detection'>('metrics');
interface ReplayFrame { index?: number; frame_id: string; rgb3d: string; bev: string }
interface ReplayManifest { frames: ReplayFrame[]; frame_count: number }

const frames = ref<ReplayFrame[]>([]);
const frameIndex = ref(0);
const playing = ref(false);
const rgbError = ref(false);
const bevError = ref(false);
const loadError = ref('');
const currentFrame = computed(() => frames.value[frameIndex.value] ?? null);
const controller = new AbortController();
const imageCache = new Set<string>();
let playbackTimer: ReturnType<typeof setInterval> | null = null;

// 统一指向已解压到 frontend/public/coopdet3d-fusion-demo 的静态资源。
const REPLAY_BASE = `${import.meta.env.BASE_URL}coopdet3d-fusion-demo/`;
function assetUrl(path?: string): string {
  if (!path || path.startsWith('/') || path.includes('..') || path.includes('\\') || /^[a-z][a-z0-9+.-]*:/i.test(path)) return '';
  return REPLAY_BASE + path.replace(/^\.\//, '');
}
const rgbUrl = computed(() => assetUrl(currentFrame.value?.rgb3d));
const bevUrl = computed(() => assetUrl(currentFrame.value?.bev));

function stopPlayback() {
  playing.value = false;
  if (playbackTimer !== null) {
    clearInterval(playbackTimer);
    playbackTimer = null;
  }
}
function changeFrame(index: number) {
  if (!frames.value.length) return;
  frameIndex.value = Math.min(frames.value.length - 1, Math.max(0, index));
}
function stepFrame(delta: number) {
  stopPlayback();
  changeFrame(frameIndex.value + delta);
}
function onFrameSlider(event: Event) {
  stopPlayback();
  changeFrame(Number((event.target as HTMLInputElement).value));
}
function togglePlayback() {
  if (playing.value) { stopPlayback(); return; }
  if (frames.value.length < 2) return;
  if (frameIndex.value >= frames.value.length - 1) changeFrame(0);
  playing.value = true;
  playbackTimer = setInterval(() => {
    if (frameIndex.value >= frames.value.length - 1) { stopPlayback(); return; }
    changeFrame(frameIndex.value + 1);
  }, 1000);
}
function preloadNextFrame() {
  const next = frames.value[frameIndex.value + 1];
  if (!next) return;
  for (const path of [next.rgb3d, next.bev]) {
    const url = assetUrl(path);
    if (!url || imageCache.has(url)) continue;
    imageCache.add(url);
    const image = new Image();
    image.onerror = () => imageCache.delete(url);
    image.src = url;
  }
}
watch(frameIndex, () => {
  rgbError.value = false;
  bevError.value = false;
  preloadNextFrame();
});
watch(moduleTab, tab => { if (tab !== 'detection') stopPlayback(); });

onMounted(async () => {
  try {
    const response = await fetch(`${REPLAY_BASE}manifest.json`, { signal: controller.signal, cache: 'no-cache' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const manifest = await response.json() as ReplayManifest;
    if (!Array.isArray(manifest.frames)) throw new Error('manifest 格式不正确');
    frames.value = manifest.frames.filter(item =>
      typeof item.frame_id === 'string' && typeof item.rgb3d === 'string' && typeof item.bev === 'string');
    if (!frames.value.length) throw new Error('没有可用的回放帧');
    preloadNextFrame();
  } catch (err) {
    if (controller.signal.aborted) return;
    loadError.value = `数据连接失败：${err instanceof Error ? err.message : String(err)}`;
  }
});
onBeforeUnmount(() => { controller.abort(); stopPlayback(); imageCache.clear(); });

const classScores = [
  { name: 'CAR', value: 93.0 },
  { name: 'TRAILER', value: 90.1 },
  { name: 'TRUCK', value: 96.6 },
  { name: 'VAN', value: 95.1 },
  { name: 'PEDESTRIAN', value: 87.7 },
  { name: 'BUS', value: 95.7 },
  { name: 'BICYCLE', value: 98.6 },
];
</script>

<style scoped>
.d3d-page{box-sizing:border-box;width:100%;min-height:100%;padding:18px 22px 30px;color:#deedff;background:radial-gradient(ellipse at 50% -20%,#143d6b 0%,#09182b 55%,#06111f 100%);font-family:'Microsoft YaHei',Arial,sans-serif;overflow:auto}
.d3d-page *{box-sizing:border-box}.page-head{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:18px}.eyebrow{color:#58c5ed;font-size:11px;letter-spacing:1.6px}.page-head h1{margin:6px 0;font-size:23px;letter-spacing:1px}.page-head h1 span{font-weight:400;color:#6dd6ff}.page-head p{color:#8caecb;font-size:12px;margin:0}.head-actions{display:flex;align-items:center;gap:14px}.state{font-size:12px;color:#ffca80;white-space:nowrap}.state i{display:inline-block;width:7px;height:7px;margin-right:8px;border-radius:50%;background:#ffb65e}.back{color:#a8e5ff;border:1px solid #356383;background:#10283d;padding:9px 12px;border-radius:5px;text-decoration:none;font-size:12px;white-space:nowrap}.back:hover{background:#15446b}
.summary-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:11px;margin-bottom:14px}.metric{border:1px solid #24445e;background:linear-gradient(155deg,#112940,#0c1c31);padding:15px;border-radius:8px;min-width:0}.metric.primary{border-color:#237ca1;background:linear-gradient(140deg,#153d59,#0c253e)}.metric-label{font-size:13px;color:#a7c5df}.metric-label small{font-size:10px;color:#66c4df;margin-left:5px}.metric strong{display:block;font-size:clamp(20px,2.6vw,37px);color:#f1fbff;font-family:Arial,sans-serif;margin:12px 0;font-weight:700;white-space:nowrap}.metric.primary strong{color:#67deff}.metric strong span{font-size:14px;margin-left:3px;color:#9bc8d9}.metric-foot{font-size:11px;color:#7798ae}
.main-grid{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:14px}.panel{min-width:0;border:1px solid #25445d;border-radius:8px;background:rgba(11,29,47,.92);padding:15px}.panel-title{display:flex;align-items:center;gap:9px;font-size:15px;font-weight:600;margin-bottom:14px;color:#ebf5ff}.panel-title span{font-size:11px;color:#59c8f2;background:#143852;padding:5px 7px;border-radius:3px}.panel-title em{margin-left:auto;color:#537a99;font-size:10px;font-style:normal;letter-spacing:1px}.input-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.input-card{border:1px dashed #2f536b;border-radius:6px;background:#0b1c2f;overflow:hidden}.input-heading{display:flex;align-items:center;justify-content:space-between;font-size:13px;padding:10px 12px;border-bottom:1px solid #243d52}.input-heading b{font-size:10px;font-weight:400;color:#d4a866}.input-placeholder{height:124px;display:flex;align-items:center;justify-content:center;flex-direction:column;gap:7px;color:#517c9a}.input-placeholder svg{width:50px;height:50px}.input-placeholder p{font-size:11px;color:#829eb6;margin:0}.input-footer{padding:8px 12px;border-top:1px solid #243d52;color:#6587a0;font-size:10px}.pipeline{margin-top:13px;display:flex;align-items:center;flex-wrap:wrap;gap:8px}.pipeline span{font-size:10px;padding:7px 8px;border:1px solid #25617d;border-radius:4px;background:#102f49;color:#90d9f7}.pipeline i{font-style:normal;color:#70b7cb}
.result-placeholder{height:215px;display:flex;position:relative;align-items:center;justify-content:center;overflow:hidden;border:1px solid #203e58;background:linear-gradient(135deg,#0c2138,#091526);border-radius:6px}.result-grid{position:absolute;inset:0;opacity:.25;background-image:linear-gradient(#245579 1px,transparent 1px),linear-gradient(90deg,#245579 1px,transparent 1px);background-size:28px 28px;transform:perspective(300px) rotateX(18deg) scale(1.3)}.result-content{z-index:1;display:flex;flex-direction:column;align-items:center;gap:8px;padding:20px;text-align:center}.result-content svg{width:58px;height:58px;color:#4785ad}.result-content strong{font-size:14px;color:#b6d4e8}.result-content p{font-size:11px;color:#7397af;max-width:330px;line-height:1.6;margin:0}.result-note{font-size:11px;color:#b1a17d;padding-top:12px}.dot{display:inline-block;border-radius:50%;width:6px;height:6px;background:#dcb67b;margin-right:6px}
.class-items{display:flex;flex-direction:column;gap:12px}.class-item{display:grid;grid-template-columns:100px 1fr 56px;gap:11px;align-items:center;font-size:12px}.class-name{color:#9dbcd3}.progress{height:8px;background:#18354b;border-radius:8px;overflow:hidden}.progress div{height:100%;background:linear-gradient(90deg,#1976b6,#62d6e9);border-radius:8px}.class-item strong{color:#b1e6fb;font-family:Arial,sans-serif;text-align:right;font-size:12px}.details-panel dl{margin:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 18px}.details-panel dl div{display:flex;justify-content:space-between;gap:8px;padding:10px 0;border-bottom:1px solid #203b51;font-size:11px}.details-panel dt{color:#7699b1}.details-panel dd{margin:0;color:#cae6fb;text-align:right}.details-panel dd.pending{color:#f4be76}.d3d-page footer{color:#6d8aa2;font-size:11px;margin-top:15px;line-height:1.7}
@media(max-width:1100px){.summary-grid{grid-template-columns:repeat(3,minmax(0,1fr))}.main-grid{grid-template-columns:1fr}}@media(max-width:600px){.d3d-page{padding:14px}.page-head{align-items:flex-start;flex-direction:column}.summary-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.input-grid{grid-template-columns:1fr}.details-panel dl{grid-template-columns:1fr}.class-item{grid-template-columns:85px 1fr 50px;gap:5px}}

/* Offline CoopDet3D image replay */
.replay-toolbar{display:flex;justify-content:space-between;align-items:center;gap:8px;margin:-3px 0 9px}
.replay-tabs{display:flex;gap:5px}.replay-tabs button,.replay-controls button{border:1px solid #285b78;border-radius:4px;background:#0c253b;color:#9bc9df;cursor:pointer;padding:6px 10px;font-size:11px}
.replay-tabs button.active{color:#fff;border-color:#36b7ed;background:#155278}.replay-tabs button:disabled,.replay-controls button:disabled{opacity:.4;cursor:not-allowed}
.frame-counter{color:#83b2cc;font-size:11px;white-space:nowrap}
.result-viewport{height:clamp(250px,30vh,430px);border:1px solid #244662;border-radius:6px;background:#071525;display:flex;justify-content:center;align-items:center;overflow:hidden}
.result-viewport img{width:100%;height:100%;object-fit:contain}
.result-empty{text-align:center;padding:18px;color:#b4d5e9}.result-empty strong{font-size:13px}.result-empty p{font-size:11px;color:#7296b2}
.replay-controls{display:flex;gap:9px;align-items:center;margin-top:9px}.replay-controls input{min-width:0;flex:1;accent-color:#38bdf8}
@media(max-width:600px){.replay-toolbar{flex-wrap:wrap}.result-viewport{height:240px}}


/* New two-level perception navigation */
.perception-tabs{display:flex;align-items:center;gap:10px;padding:7px;margin:0 0 16px;border:1px solid #284865;border-radius:8px;background:#091b30}
.perception-tabs button{display:flex;align-items:center;gap:10px;border:1px solid transparent;border-radius:6px;padding:12px 19px;background:transparent;color:#9cbcd3;cursor:pointer;font-size:14px;font-weight:600;font-family:inherit}
.perception-tabs button:hover{color:#d8f5ff;background:#10314c}
.perception-tabs button.active{color:#eafbff;background:linear-gradient(120deg,#174d73,#123a58);border-color:#2885a9}
.tab-number{color:#61bfe6;font-size:11px}
.tab-meta{margin-left:auto;color:#779bb4;font-size:11px;padding-right:12px}
.metrics-panels{grid-template-columns:minmax(0,1.2fr) minmax(0,1fr)}
.detection-panels{grid-template-columns:minmax(0,0.83fr) minmax(0,1.17fr)}
.detection-panels .input-grid{grid-template-columns:1fr}
.detection-panels .input-placeholder{height:98px}
.detection-intro{display:flex;align-items:center;justify-content:space-between;gap:15px;margin-bottom:14px;padding:14px 17px;background:#0b2237;border:1px solid #23445d;border-radius:7px}
.detection-intro strong{color:#e2f7ff;font-size:15px}
.detection-intro p{font-size:11px;color:#8daac1;margin:7px 0 0}
.offline-tag{color:#f5c985;font-size:11px;white-space:nowrap}
@media(max-width:1100px){.detection-panels{grid-template-columns:1fr}.detection-panels .input-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:600px){.perception-tabs{flex-wrap:wrap}.perception-tabs button{flex:1;justify-content:center;padding:10px 8px}.tab-meta{width:100%;margin:0;padding:0 8px 5px}.detection-intro{align-items:flex-start;flex-direction:column}.detection-panels .input-grid{grid-template-columns:1fr}}

/* Full-screen adaptive layout. Scoped exclusively to Detection3D.vue. */
.d3d-page {
  min-height: calc(100dvh - 64px);
  display: flex;
  flex-direction: column;
  gap: 0;
}
.d3d-page footer {
  margin-top: auto;
  padding-top: 14px;
  flex-shrink: 0;
}
.page-head,.perception-tabs,.summary-grid,.detection-intro {
  flex-shrink: 0;
}
/* Metrics: use the available vertical space, instead of leaving a blank lower half. */
.summary-grid {
  grid-auto-rows: minmax(150px, 20vh);
}
.metrics-panels {
  flex: 1 1 auto;
  min-height: 290px;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
}
.metrics-panels .panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.metrics-panels .class-items {
  flex: 1;
  justify-content: space-evenly;
}
.metrics-panels .details-panel dl {
  flex: 1;
  align-content: space-evenly;
}
.metrics-panels .details-panel dl div { min-height: 37px; align-items: center; }
/* Detection: expand the RGB/BEV output, keeping the entire frame visible. */
.detection-panels {
  flex: 1 1 auto;
  min-height: 440px;
  grid-template-columns: minmax(0, .83fr) minmax(0, 1.17fr);
}
.detection-panels .input-panel,
.detection-panels .preview-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.detection-panels .input-grid {
  flex: 1 1 auto;
  min-height: 275px;
  display: grid;
  grid-template-columns: 1fr;
  grid-template-rows: repeat(2, minmax(0, 1fr));
}
.detection-panels .input-card {
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.detection-panels .input-placeholder {
  height: auto;
  min-height: 74px;
  flex: 1 1 auto;
}
.detection-panels .result-viewport {
  height: auto;
  min-height: 280px;
  flex: 1 1 0;
}
.detection-panels .replay-controls,
.detection-panels .result-note { flex-shrink: 0; }
@media (max-width: 1100px) {
  .metrics-panels,.detection-panels { grid-template-columns: 1fr; flex: 0 0 auto; }
  .metrics-panels .panel { min-height: 250px; }
  .detection-panels .input-grid { grid-template-columns: repeat(2,minmax(0,1fr)); grid-template-rows: 1fr; min-height: 175px; }
  .detection-panels .result-viewport { min-height: 42vh; }
}
@media (max-width: 600px) {
  .d3d-page { min-height: 100dvh; }
  .summary-grid { grid-auto-rows: minmax(112px,auto); }
  .detection-panels .input-grid { grid-template-columns: 1fr; grid-template-rows: repeat(2,minmax(155px,auto)); }
  .detection-panels .result-viewport { min-height: 270px; }
}


/* RGB + BEV synchronized dual-view playback */
.detection-panels { grid-template-columns: minmax(0, .42fr) minmax(0, 1.58fr); }
.dual-replay-title { color: #c3edff; font-size: 13px; }
.dual-viewport { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); gap: 10px; flex: 1 1 auto; min-height: 300px; }
.dual-view { display: flex; flex-direction: column; min-width: 0; min-height: 0; border: 1px solid #244662; border-radius: 6px; background: #071525; overflow: hidden; }
.dual-view-title { padding: 9px 12px; color: #98dafa; background: #102b43; font-size: 12px; font-weight: 600; }
.dual-view-image { flex: 1 1 auto; display: flex; align-items: center; justify-content: center; min-width: 0; min-height: 0; overflow: hidden; }
.dual-view-image img { display: block; width: 100%; height: 100%; object-fit: contain; }
.replay-controls button { white-space: nowrap; }
@media(max-width: 1100px) {
  .detection-panels { grid-template-columns: 1fr; }
  .dual-viewport { min-height: 380px; }
}
@media(max-width: 700px) {
  .dual-viewport { grid-template-columns: 1fr; min-height: 600px; }
  .dual-view { min-height: 260px; }
}
</style>
