<template>
  <div class="sim-factory-container">
    <div class="sf-layout">
       <!-- LEFT: Configuration Panel -->
       <div class="sf-config glass-panel">
          <div class="panel-header">
             <i class="el-icon-setting"></i> 场景参数配置
          </div>
          
          <div class="sf-scroll-content">
            <div class="config-group">
                <div class="cg-title">基础参数</div>
                <div class="form-row">
                    <label>地图类型</label>
                    <select v-model="config.map">
                        <option value="S">直线道路</option>
                        <option value="C">弯道场景</option>
                        <option value="X">十字路口</option>
                        <option value="O">环岛</option>
                        <option value="STSCSTSCS">综合混合</option>
                    </select>
                </div>
                <div class="form-row">
                    <label>随机种子: {{ config.seed }}</label>
                    <input type="range" min="0" max="99" step="1" v-model.number="config.seed" />
                    <div class="form-hint">影响道路布局随机性</div>
                </div>
            </div>

            <div class="config-group">
                <div class="cg-title">光照 / 环境</div>
                <div class="form-row">
                    <label>时间段</label>
                    <div class="time-presets">
                      <button
                        v-for="p in timePresets" :key="p.value"
                        class="time-btn"
                        :class="{ active: config.daytime === p.value }"
                        @click="config.daytime = p.value"
                      >{{ p.label }}</button>
                    </div>
                    <div class="form-hint">通过后期色调处理模拟不同时间段光照效果</div>
                </div>
            </div>

             <div class="config-group">
                <div class="cg-title">标注 / 数据集</div>
                <div class="form-row toggle-row">
                    <label>标注模式 <span class="hint-tag">bbox</span></label>
                    <label class="toggle-switch">
                        <input type="checkbox" v-model="config.annotate" />
                        <span class="toggle-track">
                            <span class="toggle-thumb"></span>
                        </span>
                    </label>
                </div>
                <div class="form-row toggle-row">
                    <label>导出标注 <span class="hint-tag">JSON</span></label>
                    <label class="toggle-switch">
                        <input type="checkbox" v-model="config.exportLabels" />
                        <span class="toggle-track">
                            <span class="toggle-thumb"></span>
                        </span>
                    </label>
                </div>
                <div class="ann-hint">
                    标注模式将在视频中绘制每辆车的边界框和速度；导出标注生成逐帧 YOLO/COCO 格式 JSON 文件。
                </div>
            </div>

            <div class="config-group">
                <div class="cg-title">交通流配置</div>
                <div class="form-row">
                    <label>车流密度: {{ config.density }}</label>
                    <input type="range" step="0.1" min="0" max="0.8" v-model.number="config.density" />
                </div>
                <div class="form-row">
                    <label>视频时长: {{ config.duration }}s</label>
                    <input type="range" step="5" min="10" max="60" v-model.number="config.duration" />
                </div>
                <div class="form-row toggle-row">
                    <label>对向来车</label>
                    <label class="toggle-switch">
                        <input type="checkbox" v-model="config.inverseTraffic" />
                        <span class="toggle-track"><span class="toggle-thumb"></span></span>
                    </label>
                </div>
                <div class="form-row">
                    <label>事故/路障概率: {{ (config.accidentProb * 100).toFixed(0) }}%</label>
                    <input type="range" step="0.05" min="0" max="0.8" v-model.number="config.accidentProb" />
                </div>
            </div>
          </div>

          <div class="action-area">
             <button class="btn-primary" @click="startGeneration" :disabled="isGenerating">
                <i class="el-icon-video-play" v-if="!isGenerating"></i>
                <i class="el-icon-loading" v-else></i>
                {{ isGenerating ? '正在生成中...' : '生成并播放' }}
             </button>
             
             <!-- [MOD] Enhanced Stop/Abort Button -->
             <button class="btn-danger" @click="handleStop" :class="{ abort: isGenerating }">
                <i :class="isGenerating ? 'el-icon-close' : 'el-icon-video-pause'"></i> 
                {{ isGenerating ? '终止生成' : '停止播放' }}
             </button>
          </div>
       </div>

       <!-- CENTER: Preview & Corner Case -->
       <div class="sf-preview glass-panel minimalist">
          <!-- [MOD] Header Removed for immersion -->
          <div class="viewport">
             <div v-if="!isRunning && !currentVideoUrl" class="placeholder">
                <i class="el-icon-film" style="font-size: 48px; opacity: 0.3;"></i>
                <span>等待场景启动...</span>
             </div>
             
             <!-- [NEW] Progress Console -->
             <div v-if="isGenerating" class="gen-console">
                 <div class="spinner"></div>
                 <div class="gc-text">
                     <div>正在构建仿真环境...</div>
                     <div class="gc-sub">{{ consoleLog }}</div>
                 </div>
             </div>

             <!-- [FIX] Replaced Image Stream with Video Player -->
             <video v-else-if="currentVideoUrl" :src="currentVideoUrl" class="live-feed" controls autoplay loop muted></video>

             <!-- Labels download bar -->
             <div v-if="currentLabelsUrl" class="labels-bar">
               <span class="labels-badge">ANNOTATED</span>
               <span class="labels-info">{{ currentFrameCount }} 帧标注</span>
               <a :href="currentLabelsUrl" download class="labels-dl-btn">↓ 下载标注 JSON</a>
             </div>
             
             <!-- Corner Case Triggers (Floating Overlay) REMOVED as per user request -->
             <!-- 
             <div class="view-switch" v-if="currentVideoUrl && !isGenerating">
                 <button class="vs-btn" @click="toggleView">
                    <i class="el-icon-camera"></i> {{ currentView === 'main' ? '切换俯视' : '切换主视' }}
                 </button>
             </div> 
             -->
             <!-- 
             <div class="cc-overlay" v-if="currentVideoUrl && !isGenerating">
                <div class="cc-title">高危场景触发</div>
                <div class="cc-buttons">
                   <button class="cc-btn" @click="triggerCrash">❌ 制造碰撞</button>
                   <button class="cc-btn warning" @click="triggerCutIn">⚠️ 强行变道</button>
                   <button class="cc-btn info" @click="triggerStop">🛑 前车骤停</button>
                </div>
             </div> 
             -->
          </div>
       </div>

       <!-- RIGHT: History Panel -->
       <div class="sf-history glass-panel">
          <div class="panel-header" style="display:flex;align-items:center;gap:6px;padding:12px 14px;">
             <i class="el-icon-time"></i> 历史记录
             <span class="hist-count" v-if="historyList.length">{{ historyList.length }} 条</span>
             <button class="hist-btn-sm danger" v-if="selected.size > 0" @click="bulkDelete" title="批量删除">
               删除 ({{ selected.size }})
             </button>
             <button class="hist-btn-sm" @click="fetchHistory" title="刷新">↻</button>
          </div>

          <!-- 搜索/筛选栏 -->
          <div class="hist-filter">
            <select v-model="filterMap" class="hist-select">
              <option value="">全部类型</option>
              <option value="S">直线</option>
              <option value="C">弯道</option>
              <option value="X">路口</option>
              <option value="O">环岛</option>
              <option value="STSCSTSCS">混合</option>
            </select>
            <select v-model="filterStatus" class="hist-select">
              <option value="">全部状态</option>
              <option value="completed">已完成</option>
              <option value="success">成功</option>
            </select>
          </div>

           <div class="history-list">
              <div v-if="filteredHistory.length === 0" class="empty-hist">暂无记录</div>
              <div
                v-for="item in filteredHistory" :key="item.id"
                class="hist-card"
                :class="{ selected: selected.has(item.id), playing: currentPlayId === item.id }"
              >
                  <!-- 选择框 -->
                  <div class="hc-check" @click.stop="toggleSelect(item.id)">
                    <span class="hc-checkbox" :class="{ checked: selected.has(item.id) }">
                      <span v-if="selected.has(item.id)">✓</span>
                    </span>
                  </div>
                  <!-- Thumbnail -->
                  <div class="hc-thumb" @click="playHistory(item)">
                      <img :src="thumbSrc(item)" @error="handleImgError" />
                      <div class="hc-duration">{{ item.duration }}s</div>
                      <div class="hc-play-overlay"><i class="el-icon-video-play"></i></div>
                  </div>
                  <!-- Info -->
                  <div class="hc-info" @click="playHistory(item)">
                      <div class="hc-type">
                        {{ mapTypeToLabel(item.mapType) }}
                        <span v-if="item.labelsUrl" class="ann-badge" title="含标注文件">ANN</span>
                      </div>
                      <div class="hc-meta">密度 {{ item.density }} · {{ formatSize(item.sizeBytes) }}</div>
                      <div class="hc-time">{{ formatTime(item.createdAt) }}</div>
                  </div>
                  <!-- Actions -->
                  <div class="hc-actions">
                    <button class="hc-btn" title="下载视频" @click.stop="downloadRecord(item)">↓</button>
                    <a v-if="item.labelsUrl" class="hc-btn ann-dl" :href="item.labelsUrl" download title="下载标注 JSON">⊞</a>
                    <button class="hc-btn" title="编辑" @click.stop="openEdit(item)">✎</button>
                    <button class="hc-btn danger" title="删除" @click.stop="deleteRecord(item)">✕</button>
                  </div>
              </div>
           </div>
       </div>

       <!-- 编辑弹窗 -->
       <teleport to="body">
         <transition name="modal-fade">
           <div v-if="editDialog.visible" class="sim-modal-mask simulation-dialog-theme" @click.self="editDialog.visible = false">
             <div class="sim-modal-box">
               <div class="sim-modal-header">
                 <span>编辑仿真记录</span>
                 <button class="sim-modal-close" @click="editDialog.visible = false">✕</button>
               </div>
               <div class="sim-modal-body">
                 <div class="sim-form-row">
                   <label>地图类型</label>
                   <select v-model="editDialog.form.mapType" class="sim-input">
                     <option value="S">直线道路</option>
                     <option value="C">弯道场景</option>
                     <option value="X">十字路口</option>
                     <option value="O">环岛</option>
                     <option value="STSCSTSCS">综合混合</option>
                   </select>
                 </div>
                 <div class="sim-form-row">
                   <label>车流密度</label>
                   <input type="number" step="0.1" min="0" max="1" v-model.number="editDialog.form.density" class="sim-input" />
                 </div>
                 <div class="sim-form-row">
                   <label>视频时长 (s)</label>
                   <input type="number" step="5" min="5" max="120" v-model.number="editDialog.form.duration" class="sim-input" />
                 </div>
               </div>
               <div class="sim-modal-footer">
                 <button class="sim-btn-cancel" @click="editDialog.visible = false">取消</button>
                 <button class="sim-btn-confirm" @click="submitEdit" :disabled="editDialog.saving">
                   {{ editDialog.saving ? '保存中...' : '保存' }}
                 </button>
               </div>
             </div>
           </div>
         </transition>
       </teleport>
    </div>
  </div>
</template>


<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import axios from 'axios';

const isGenerating = ref(false);
const isRunning = ref(false);
const currentView = ref('main');
const videoSources = ref({ main: '', top: '' });
const consoleLog = ref('Initializing...');
const config = ref({
   map: 'STSCSTSCS',
   seed: 0,
   density: 0.2,
   duration: 20,
   mode: 'factory',
   daytime: '12:00',
   renderPipeline: false,
   inverseTraffic: false,
   accidentProb: 0,
   annotate: false,
   exportLabels: false,
});

const timePresets = [
  { label: '清晨', value: '06:00' },
  { label: '正午', value: '12:00' },
  { label: '黄昏', value: '18:00' },
  { label: '夜晚', value: '22:00' },
];

const currentVideoUrl = ref('');
const currentPlayId = ref('');
const currentLabelsUrl = ref('');
const currentFrameCount = ref(0);
const historyList = ref<any[]>([]);

// ---- 筛选 ----
const filterMap = ref('');
const filterStatus = ref('');
const filteredHistory = computed(() => historyList.value.filter(item => {
  if (filterMap.value && item.mapType !== filterMap.value) return false;
  if (filterStatus.value && item.status !== filterStatus.value) return false;
  return true;
}));

// ---- 多选 ----
const selected = ref<Set<string>>(new Set());
const toggleSelect = (id: string) => {
  const s = new Set(selected.value);
  s.has(id) ? s.delete(id) : s.add(id);
  selected.value = s;
};

// ---- 编辑弹窗 ----
const editDialog = ref({
  visible: false,
  saving: false,
  targetId: '',
  form: { mapType: '', density: 0.2, duration: 20 }
});

const openEdit = (item: any) => {
  editDialog.value.targetId = item.id;
  editDialog.value.form = { mapType: item.mapType, density: item.density, duration: item.duration };
  editDialog.value.visible = true;
};

const submitEdit = async () => {
  editDialog.value.saving = true;
  try {
    await axios.patch(`/api/v1/simulation/${editDialog.value.targetId}`, editDialog.value.form);
    editDialog.value.visible = false;
    await fetchHistory();
  } catch (e) { console.error(e); }
  finally { editDialog.value.saving = false; }
};

// ---- 删除 ----
const deleteRecord = async (item: any) => {
  if (!confirm(`确认删除记录「${mapTypeToLabel(item.mapType)} · ${formatTime(item.createdAt)}」？\n视频文件也将一并删除。`)) return;
  try {
    await axios.delete(`/api/v1/simulation/${item.id}`);
    if (currentPlayId.value === item.id) { currentVideoUrl.value = ''; currentPlayId.value = ''; }
    await fetchHistory();
  } catch (e) { console.error(e); }
};

const bulkDelete = async () => {
  if (!confirm(`确认批量删除 ${selected.value.size} 条记录？此操作不可撤销。`)) return;
  try {
    await axios.delete('/api/v1/simulation/bulk/delete', { data: { ids: [...selected.value] } });
    selected.value = new Set();
    await fetchHistory();
  } catch (e) { console.error(e); }
};

// ---- 下载 ----
const downloadRecord = (item: any) => {
  const a = document.createElement('a');
  a.href = `/api/v1/simulation/${item.id}/download`;
  a.download = `sim_${item.mapType}_${item.id}.mp4`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
};

// ---- 生成 ----
const startGeneration = async () => {
   let progressTimer: ReturnType<typeof setInterval> | undefined;
   try {
      isGenerating.value = true;
      isRunning.value = true;
      currentVideoUrl.value = '';
      videoSources.value = { main: '', top: '' };
      consoleLog.value = "请求参数封装中...";

      progressTimer = setInterval(() => {
          const steps = [
              "加载 MetaDrive 引擎...",
              "初始化交通流 (IDM Policy)...",
              "渲染主视角与俯视图...",
              "合成视频流..."
          ];
          consoleLog.value = steps[Math.floor(Math.random() * steps.length)];
      }, 3000);

      const payload = {
         ...config.value,
         time: config.value.seed,              // backend still reads "time" as start_seed
         export_labels: config.value.exportLabels,
         render_pipeline: config.value.renderPipeline,
         inverse_traffic: config.value.inverseTraffic,
         accident_prob: config.value.accidentProb,
      };
      const res = await axios.post('/api/v1/simulation/generate', payload);
      clearInterval(progressTimer);

      if (res.data.status === 'success') {
          videoSources.value.main = res.data.video_url_main;
          videoSources.value.top = res.data.video_url_top || res.data.video_url_main;
          currentView.value = 'main';
          currentVideoUrl.value = videoSources.value.main;
          currentPlayId.value = res.data.meta?.id || '';
          currentLabelsUrl.value = res.data.labels_url || '';
          currentFrameCount.value = config.value.duration * 30;
          consoleLog.value = "生成完成";
          fetchHistory();
      }
   } catch (e: any) {
       console.error(e);
       isRunning.value = false;
       consoleLog.value = "生成失败: " + (e.response?.data?.detail || e.message);
       alert(consoleLog.value);
   } finally {
       if (progressTimer !== undefined) clearInterval(progressTimer);
       isGenerating.value = false;
   }
};

const toggleView = () => {
    currentView.value = currentView.value === 'main' ? 'top' : 'main';
    currentVideoUrl.value = currentView.value === 'main' ? videoSources.value.main : videoSources.value.top;
};

const handleStop = () => {
    if (isGenerating.value) {
        isGenerating.value = false;
        isRunning.value = false;
        consoleLog.value = "用户终止";
    } else {
        isRunning.value = false;
        currentVideoUrl.value = '';
        currentPlayId.value = '';
        currentLabelsUrl.value = '';
    }
};

// ---- 历史 ----
const fetchHistory = async () => {
    try {
        const res = await axios.get('/api/v1/simulation/history');
        historyList.value = res.data.files || [];
    } catch(e) { console.error("History Error:", e); }
};

const playHistory = (item: any) => {
    isRunning.value = true;
    currentVideoUrl.value = item.videoUrl;
    currentPlayId.value = item.id;
    isGenerating.value = false;
};

// ---- 工具函数 ----
const mapTypeToLabel = (type: string) => {
    const map: any = { 'S': '直线', 'C': '弯道', 'X': '路口', 'O': '环岛', 'STSCSTSCS': '混合' };
    return map[type] || type || '未知';
};

const formatTime = (ts: string) => {
    if (!ts) return '';
    const d = new Date(ts);
    return d.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
};

const formatSize = (bytes: number) => {
    if (!bytes) return '';
    if (bytes >= 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + ' MB';
    return (bytes / 1024).toFixed(0) + ' KB';
};

const thumbSrc = (item: any) => item.thumbUrl || '/static/img/placeholder_thumb.jpg';
const handleImgError = (e: Event) => { (e.target as HTMLImageElement).src = '/static/img/placeholder_thumb.jpg'; };

// Mock
const triggerCrash = () => {};
const triggerCutIn = () => {};
const triggerStop = () => {};

onMounted(fetchHistory);
</script>

<style scoped>
/* --- UPDATED CYBERPUNK STYLES --- */
.sim-factory-container {
    height: 100%; width: 100%;
    padding: 20px; box-sizing: border-box;
    color: var(--sf-text); display: flex; flex-direction: column;
}

/* Three Column Layout - Optimized */
.sf-layout {
    display: flex; height: 100%; gap: 24px;
}

/* Left Panel */
.sf-config {
    flex: 0 0 260px;
    display: flex; flex-direction: column;
}
/* Right History Panel - wider for readability */
.sf-history {
    flex: 0 0 340px;
    display: flex; flex-direction: column;
}

/* Center Panel - Main Stage */
.sf-preview {
    flex: 1; /* Dynamic width */
    display: flex; flex-direction: column;
    border: 1px solid var(--sf-border);
    background: var(--sf-panel);
}
.sf-preview.minimalist {
    padding: 0; overflow: hidden;
}

/* Glass Panel Style */
.glass-panel {
   background: var(--sf-panel);
   border: 1px solid var(--sf-border);
   border-radius: 8px;
   padding: 24px;
   display: flex; flex-direction: column;
   backdrop-filter: blur(10px);
   box-shadow: 0 0 25px rgba(0, 80, 200, 0.2);
}

.config-group { margin-bottom: 28px; }
.cg-title { font-size: 12px; color: var(--sf-accent-soft); margin-bottom: 12px; text-transform: uppercase; letter-spacing: 1.5px; font-weight: 600; }
.form-row { margin-bottom: 16px; display: flex; flex-direction: column; gap: 8px; }
label { font-size: 13px; color: var(--sf-muted); }

select, input { 
   background: var(--sf-input);
   border: 1px solid var(--sf-border);
   color: var(--sf-text); padding: 10px; border-radius: 4px;
   font-family: 'Inter', sans-serif;
   outline: none; transition: border-color 0.3s;
}
select:focus, input:focus { border-color: var(--sf-accent); }

/* ---- Config panel internals ---- */
.panel-header {
  font-size: 12px; font-weight: 700; color: var(--sf-accent-soft);
  text-transform: uppercase; letter-spacing: 1.5px;
  padding: 0 0 16px; border-bottom: 1px solid var(--sf-active);
  margin-bottom: 16px; flex-shrink: 0;
}
.sf-scroll-content { flex: 1; overflow-y: auto; padding-right: 2px; }
.action-area { margin-top: auto; padding-top: 16px; flex-shrink: 0; }

/* Console */
.gen-console { display: flex; flex-direction: column; align-items: center; gap: 20px; }
.spinner { width: 40px; height: 40px; border: 3px solid rgba(56, 189, 248, 0.3); border-top-color: var(--sf-accent); border-radius: 50%; animation: spin 1s infinite linear; }
.gc-text { text-align: center; color: var(--sf-accent); font-weight: 700; font-size: 14px; }
.gc-sub { font-size: 12px; color: var(--sf-muted); margin-top: 4px; font-weight: 400; }
@keyframes spin { to { transform: rotate(360deg); } }

/* View Switch */
.view-switch {
    position: absolute; top: 20px; right: 20px; z-index: 10;
}
.vs-btn {
   background: var(--sf-panel-solid); border: 1px solid var(--sf-border);
    color: var(--sf-text); padding: 6px 12px; border-radius: 4px; cursor: pointer;
    font-size: 12px; display: flex; align-items: center; gap: 6px;
    backdrop-filter: blur(4px); transition: all 0.2s;
}
.vs-btn:hover { background: rgba(56, 189, 248, 0.2); border-color: var(--sf-accent); }


.btn-primary, .btn-danger {
   width: 100%; padding: 14px; border: none; border-radius: 4px; font-weight: bold; cursor: pointer; margin-bottom: 12px;
   display: flex; align-items: center; justify-content: center; gap: 8px;
   text-transform: uppercase; letter-spacing: 1px; font-size: 13px;
   transition: all 0.3s;
}
.btn-primary { 
    background: var(--sf-primary);
    border: 1px solid var(--sf-border); color: var(--sf-text);
}
.btn-primary:hover { background: var(--sf-border); box-shadow: 0 0 15px var(--sf-active); }

.btn-danger { 
    background: linear-gradient(90deg, rgba(255, 77, 79, 0.1), rgba(255, 77, 79, 0.2)); 
    border: 1px solid rgba(255, 77, 79, 0.3); color: var(--sf-danger);
}
.btn-danger:hover { background: rgba(255, 77, 79, 0.3); box-shadow: 0 0 15px rgba(255, 77, 79, 0.2); }

.viewport { flex: 1; background: var(--sf-stage); position: relative; border-radius: 4px; overflow: hidden; display: flex; align-items: center; justify-content: center; border: 1px solid var(--sf-border); }
.live-feed { width: 100%; height: 100%; object-fit: contain; }
.placeholder { display: flex; flex-direction: column; align-items: center; gap: 15px; color: var(--sf-muted); }

.cc-overlay {
   position: absolute; bottom: 30px; left: 50%; transform: translateX(-50%);
   background: var(--sf-panel-solid); padding: 16px 24px; border-radius: 50px;
   border: 1px solid var(--sf-border); width: auto;
   display: flex; flex-direction: column; align-items: center; gap: 10px;
   backdrop-filter: blur(10px);
}
.cc-title { font-size: 11px; color: var(--sf-muted); letter-spacing: 1px; text-transform: uppercase; margin: 0; }
.cc-buttons { display: flex; gap: 12px; }
.cc-btn {
   padding: 8px 20px; border: 1px solid var(--sf-border); background: var(--sf-input); color: var(--sf-muted); border-radius: 20px;
   cursor: pointer; transition: all 0.2s; font-size: 12px;
}
.cc-btn:hover { background: var(--sf-text); color: #000; }
.cc-btn.warning:hover { background: #faad14; color: #000; border-color: #faad14; }
.cc-btn.info:hover { background: var(--sf-accent); color: #000; border-color: var(--sf-accent); }

/* History */
.history-list { padding: 16px; overflow-y: auto; flex: 1; }
.empty-hist { text-align: center; color: var(--sf-muted); font-size: 12px; margin-top: 20px; }
.hist-card { 
    display: flex; gap: 10px; margin-bottom: 12px; padding: 8px; border-radius: 6px; 
    background: rgba(255,255,255,0.02); border: 1px solid transparent; cursor: pointer; position: relative;
    transition: all 0.2s;
}
.hist-card:hover { background: var(--sf-hover); border-color: rgba(56, 189, 248, 0.3); }
.hc-thumb { width: 80px; height: 50px; background: #000; border-radius: 4px; overflow: hidden; position: relative; flex-shrink: 0; }
.hc-thumb img { width: 100%; height: 100%; object-fit: cover; }
.hc-duration { position: absolute; bottom: 2px; right: 2px; background: rgba(0,0,0,0.8); color: var(--sf-text); font-size: 10px; padding: 1px 4px; border-radius: 2px; }
.hc-info { flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 4px; }
.hc-type { font-size: 13px; font-weight: 700; color: var(--sf-text); }
.hc-time { font-size: 11px; color: var(--sf-muted); }
.hc-play-overlay { 
    position: absolute; top:0; left:0; width:100%; height:100%; display: flex; align-items: center; justify-content: center; 
    background: rgba(0,0,0,0.3); opacity: 0; transition: opacity 0.2s; font-size: 24px; color: var(--sf-text);
}
.hist-card:hover .hc-play-overlay { opacity: 1; }

.config-group { margin-bottom: 28px; }
.cg-title { font-size: 12px; color: var(--sf-accent-soft); margin-bottom: 12px; text-transform: uppercase; letter-spacing: 1.5px; font-weight: 600; }

/* ---- History Panel Extras ---- */
.hist-count {
  margin-left: auto; font-size: 11px; color: var(--sf-muted); font-weight: 600;
}
.hist-btn-sm {
  padding: 3px 10px; border-radius: 4px; font-size: 11px; font-weight: 700;
  border: 1px solid var(--sf-border); background: transparent;
  color: var(--sf-accent); cursor: pointer; transition: all 0.15s;
}
.hist-btn-sm:hover { background: var(--sf-hover); }
.hist-btn-sm.danger { border-color: rgba(255,77,79,0.35); color: var(--sf-danger); }
.hist-btn-sm.danger:hover { background: rgba(255,77,79,0.1); }

.hist-filter {
  display: flex; gap: 6px; padding: 8px 12px 4px;
  border-bottom: 1px solid var(--sf-active);
}
.hist-select {
  flex: 1; background: var(--sf-header); border: 1px solid var(--sf-border);
  color: var(--sf-muted); padding: 5px 8px; border-radius: 4px; font-size: 11px;
  outline: none; cursor: pointer;
}
.hist-select:focus { border-color: rgba(0,234,255,0.4); color: var(--sf-text); }

.hist-card {
  display: flex; align-items: center; gap: 8px;
  margin-bottom: 8px; padding: 8px 8px; border-radius: 6px;
  background: var(--sf-header); border: 1px solid var(--sf-border);
  cursor: default; position: relative; transition: all 0.18s;
}
.hist-card:hover { background: var(--sf-hover); border-color: var(--sf-active); }
.hist-card.selected { background: var(--sf-active); border-color: var(--sf-border); }
.hist-card.playing { border-color: var(--sf-accent); background: var(--sf-hover); }

.hc-check { flex-shrink: 0; padding: 4px; }
.hc-checkbox {
  width: 16px; height: 16px; border-radius: 3px;
  border: 1px solid var(--sf-border); display: flex; align-items: center; justify-content: center;
  font-size: 11px; color: var(--sf-text); cursor: pointer; transition: all 0.15s;
  background: transparent;
}
.hc-checkbox.checked { background: var(--sf-accent); border-color: var(--sf-accent); color: #000; }
.hc-checkbox:hover { border-color: var(--sf-accent); }

.hc-thumb {
  width: 88px; height: 56px; background: #001428; border-radius: 4px;
  overflow: hidden; position: relative; flex-shrink: 0; cursor: pointer;
}
.hc-thumb img { width: 100%; height: 100%; object-fit: cover; transition: opacity 0.2s; }
.hc-thumb:hover img { opacity: 0.7; }
.hc-duration {
  position: absolute; bottom: 2px; right: 3px;
  background: rgba(0,0,0,0.85); color: var(--sf-text); font-size: 9px;
  padding: 1px 4px; border-radius: 2px;
}
.hc-play-overlay {
  position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
  background: rgba(0,0,0,0.4); opacity: 0; transition: opacity 0.18s;
  font-size: 20px; color: var(--sf-accent);
}
.hc-thumb:hover .hc-play-overlay { opacity: 1; }

.hc-info { flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 3px; min-width: 0; cursor: pointer; }
.hc-type { font-size: 13px; font-weight: 700; color: var(--sf-text); display: flex; align-items: center; gap: 5px; }
.hc-meta { font-size: 10px; color: var(--sf-muted); }
.hc-time { font-size: 10px; color: var(--sf-dim); }

.hc-actions { display: flex; flex-direction: column; gap: 3px; flex-shrink: 0; }
.hc-btn {
  width: 24px; height: 24px; border-radius: 4px; font-size: 13px; font-weight: 700;
  border: 1px solid var(--sf-border); background: var(--sf-input);
  color: var(--sf-muted); cursor: pointer; display: flex; align-items: center; justify-content: center;
  transition: all 0.15s;
}
.ann-badge {
  font-size: 8px; font-weight: 800; letter-spacing: 0.5px;
  background: var(--sf-active); color: var(--sf-accent);
  padding: 1px 4px; border-radius: 3px; border: 1px solid rgba(0,234,255,0.4);
  line-height: 1.4;
}
.ann-dl {
  text-decoration: none;
  color: var(--sf-accent) !important;
  border-color: var(--sf-border) !important;
}
.ann-dl:hover { border-color: var(--sf-accent) !important; background: var(--sf-hover) !important; }
.hc-btn.danger:hover { border-color: var(--sf-danger); color: var(--sf-danger); background: rgba(255,77,79,0.08); }

/* ---- 编辑弹窗 ---- */
.sim-modal-mask {
  position: fixed; inset: 0; z-index: 3000;
  background: rgba(0,6,16,0.75); backdrop-filter: blur(8px);
  display: flex; align-items: center; justify-content: center;
}
.sim-modal-box {
  width: 380px; border-radius: 10px; overflow: hidden;
  background: linear-gradient(150deg, var(--sf-panel-solid), var(--sf-panel-solid));
  border: 1px solid var(--sf-border);
  box-shadow: 0 0 40px rgba(0,0,0,0.7);
}
.sim-modal-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 16px 20px; background: linear-gradient(90deg, var(--sf-hover), transparent);
  border-bottom: 1px solid var(--sf-active);
  font-size: 15px; font-weight: 700; color: var(--sf-text);
}
.sim-modal-close {
  background: transparent; border: none; color: var(--sf-dim);
  font-size: 15px; cursor: pointer; line-height: 1; transition: color 0.2s;
}
.sim-modal-close:hover { color: var(--sf-danger); }
.sim-modal-body { padding: 20px; display: flex; flex-direction: column; gap: 14px; }
.sim-form-row { display: flex; flex-direction: column; gap: 6px; }
.sim-form-row label { font-size: 11px; font-weight: 700; color: var(--sf-dim); letter-spacing: 0.5px; text-transform: uppercase; }
.sim-input {
  background: var(--sf-input); border: 1px solid var(--sf-border);
  color: var(--sf-text); padding: 9px 12px; border-radius: 6px;
  font-size: 13px; outline: none; transition: border-color 0.2s; width: 100%; box-sizing: border-box;
}
.sim-input:focus { border-color: rgba(0,234,255,0.5); }
.sim-modal-footer {
  display: flex; justify-content: flex-end; gap: 10px;
  padding: 14px 20px; border-top: 1px solid rgba(255,255,255,0.07);
}
.sim-btn-cancel {
  padding: 8px 18px; border-radius: 6px; font-size: 13px; font-weight: 600;
  background: var(--sf-input); color: var(--sf-dim); border: 1px solid var(--sf-border);
  cursor: pointer; transition: all 0.2s;
}
.sim-btn-cancel:hover { color: var(--sf-muted); }
.sim-btn-confirm {
  padding: 8px 22px; border-radius: 6px; font-size: 13px; font-weight: 700;
  background: var(--sf-primary); color: var(--sf-text);
  border: none; cursor: pointer; transition: opacity 0.2s;
}
.sim-btn-confirm:hover { opacity: 0.88; }
.sim-btn-confirm:disabled { opacity: 0.4; cursor: not-allowed; }
.modal-fade-enter-active, .modal-fade-leave-active { transition: opacity 0.2s; }
.modal-fade-enter-from, .modal-fade-leave-to { opacity: 0; }

/* ---- Form helpers ---- */
.form-hint {
  font-size: 10px; color: var(--sf-dim); margin-top: 2px;
}
/* Time-of-day presets */
.time-presets {
  display: flex; gap: 4px; flex-wrap: wrap;
}
.time-btn {
  flex: 1; padding: 5px 4px; border-radius: 4px; font-size: 11px; font-weight: 600;
  border: 1px solid var(--sf-border); background: var(--sf-header);
  color: var(--sf-muted); cursor: pointer; transition: all 0.15s; min-width: 0;
}
.time-btn:hover { border-color: rgba(0,234,255,0.4); color: var(--sf-muted); }
.time-btn.active { border-color: var(--sf-accent); color: var(--sf-accent); background: var(--sf-hover); }

/* ---- Annotation config group ---- */
.toggle-row {
  flex-direction: row !important;
  align-items: center;
  justify-content: space-between;
  gap: 0 !important;
}
.hint-tag {
  display: inline-block; margin-left: 5px;
  background: var(--sf-active); color: var(--sf-accent);
  font-size: 9px; font-weight: 700; letter-spacing: 0.5px;
  padding: 1px 5px; border-radius: 3px; vertical-align: middle;
  text-transform: uppercase;
}
/* Custom toggle switch */
.toggle-switch { position: relative; cursor: pointer; user-select: none; }
.toggle-switch input { position: absolute; opacity: 0; width: 0; height: 0; }
.toggle-track {
  display: block; width: 34px; height: 18px; border-radius: 9px;
  background: var(--sf-border); border: 1px solid var(--sf-border);
  position: relative; transition: background 0.2s, border-color 0.2s;
}
.toggle-switch input:checked + .toggle-track {
  background: var(--sf-border); border-color: var(--sf-accent);
}
.toggle-thumb {
  position: absolute; top: 2px; left: 2px;
  width: 12px; height: 12px; border-radius: 50%;
  background: var(--sf-accent); color: #001428; border-color: var(--sf-accent);
}
.toggle-switch input:checked + .toggle-track .toggle-thumb {
  transform: translateX(16px); background: var(--sf-accent);
}
.ann-hint {
  font-size: 10px; color: var(--sf-dim); line-height: 1.5;
  margin-top: 6px; padding: 6px 8px;
  background: rgba(255,255,255,0.02); border-left: 2px solid var(--sf-border);
  border-radius: 0 4px 4px 0;
}

/* ---- Labels download bar (in preview area) ---- */
.labels-bar {
  position: absolute; bottom: 12px; left: 50%; transform: translateX(-50%);
  display: flex; align-items: center; gap: 10px;
  background: var(--sf-panel-solid); border: 1px solid var(--sf-border);
  padding: 6px 14px; border-radius: 20px; backdrop-filter: blur(6px);
  white-space: nowrap;
}
.labels-badge {
  font-size: 9px; font-weight: 800; letter-spacing: 1px;
  background: var(--sf-accent); color: #000; padding: 2px 6px; border-radius: 3px;
}
.labels-info { font-size: 11px; color: var(--sf-muted); }
.labels-dl-btn {
  font-size: 11px; font-weight: 700; color: var(--sf-accent);
  background: var(--sf-hover); border: 1px solid var(--sf-border);
  padding: 3px 10px; border-radius: 12px; text-decoration: none;
  transition: background 0.15s;
}
.labels-dl-btn:hover { background: var(--sf-active); }
</style>
