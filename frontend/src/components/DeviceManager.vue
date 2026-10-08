<template>
  <div class="dm-wrap">
    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="toolbar-left">
        <el-input v-model="search" placeholder="搜索名称 / IP / 位置..." clearable class="search-input">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="filterType" placeholder="全部类型" clearable class="filter-select">
          <el-option label="Camera" value="Camera" />
          <el-option label="Radar" value="Radar" />
          <el-option label="Lidar" value="Lidar" />
        </el-select>
        <el-select v-model="filterStatus" placeholder="全部状态" clearable class="filter-select">
          <el-option label="在线" value="online" />
          <el-option label="离线" value="offline" />
          <el-option label="维护中" value="maintenance" />
        </el-select>
      </div>
      <div class="toolbar-right">
        <span class="count-label">共 {{ filtered.length }} 台设备</span>
        <button class="btn-add" @click="openAdd">
          <el-icon><Plus /></el-icon> 添加设备
        </button>
      </div>
    </div>

    <!-- 表格 -->
    <div class="table-wrap">
      <div class="t-head">
        <span class="col-id">ID</span>
        <span class="col-name">名称</span>
        <span class="col-type">类型</span>
        <span class="col-ip">IP 地址</span>
        <span class="col-loc">位置</span>
        <span class="col-status">状态</span>
        <span class="col-ai">AI 调度</span>
        <span class="col-model">检测模型</span>
        <span class="col-action">操作</span>
      </div>
      <div v-if="loading" class="empty-state">
        <el-icon class="spin"><Loading /></el-icon> 加载中...
      </div>
      <div v-else-if="filtered.length === 0" class="empty-state">暂无设备数据</div>
      <transition-group name="row" tag="div">
        <div class="t-row" v-for="dev in filtered" :key="dev.id">
          <span class="col-id mono muted">{{ dev.id }}</span>
          <span class="col-name bold">{{ dev.name }}</span>
          <span class="col-type">
            <span class="type-badge" :class="dev.type.toLowerCase()">{{ dev.type }}</span>
          </span>
          <span class="col-ip mono">{{ dev.ip_address }}</span>
          <span class="col-loc muted">{{ dev.location || '—' }}</span>
          <span class="col-status">
            <span class="status-dot" :class="dev.status" />
            <span class="status-text" :class="dev.status">{{ statusLabel(dev.status) }}</span>
          </span>
          <span class="col-ai">
            <el-switch
              v-model="dev.ai_enabled"
              :active-value="true"
              :inactive-value="false"
              size="small"
              @change="toggleAiEnabled(dev)"
            />
            <span class="ai-label" :class="dev.ai_enabled ? 'on' : 'off'">
              {{ dev.ai_enabled ? '已启用' : '已关闭' }}
            </span>
          </span>
          <span class="col-model">
            <el-select
              v-model="dev.model_type"
              size="small"
              class="model-select"
              @change="toggleModelType(dev)"
            >
              <el-option label="2D 检测" value="2d" />
              <el-option label="3D 检测" value="3d" />
            </el-select>
          </span>
          <span class="col-action">
            <button
              v-if="dev.type === 'Camera'"
              class="btn-icon rule"
              title="编辑分析区域"
              @click="openRuleEditor(dev)"
            ><el-icon><Aim /></el-icon></button>
            <button class="btn-icon" title="编辑" @click="openEdit(dev)"><el-icon><Edit /></el-icon></button>
            <button class="btn-icon danger" title="删除" @click="confirmDelete(dev)"><el-icon><Delete /></el-icon></button>
          </span>
        </div>
      </transition-group>
    </div>

    <!-- 添加 / 编辑弹窗 -->
    <teleport to="body">
      <transition name="modal">
        <div v-if="dialogVisible" class="modal-mask" @click.self="closeDialog">
          <div class="modal-box">
            <!-- 顶部装饰线 -->
            <div class="modal-glow-bar" />

            <div class="modal-header">
              <div class="modal-title">
                <el-icon class="title-icon"><component :is="editTarget ? Edit : Plus" /></el-icon>
                {{ editTarget ? '编辑设备' : '添加设备' }}
              </div>
              <button class="modal-close" :disabled="uploadingVideo" @click="closeDialog">
                <el-icon><Close /></el-icon>
              </button>
            </div>

            <div class="modal-body">
              <el-form :model="form" :rules="rules" ref="formRef" label-position="top" class="device-form">
                <div class="form-grid">
                  <el-form-item label="设备名称" prop="name" class="span-2">
                    <el-input v-model="form.name" placeholder="例：前门摄像头 01">
                      <template #prefix><el-icon><VideoCamera /></el-icon></template>
                    </el-input>
                  </el-form-item>
                  <el-form-item label="设备类型" prop="type">
                    <el-select v-model="form.type" style="width:100%">
                      <el-option label="📷  Camera" value="Camera" />
                      <el-option label="📡  Radar" value="Radar" />
                      <el-option label="🔭  Lidar" value="Lidar" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="运行状态" prop="status">
                    <el-select v-model="form.status" style="width:100%">
                      <el-option label="🟢  在线" value="online" />
                      <el-option label="🔴  离线" value="offline" />
                      <el-option label="🟡  维护中" value="maintenance" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="IP 地址" prop="ip_address">
                    <el-input v-model="form.ip_address" placeholder="192.168.1.100">
                      <template #prefix><el-icon><Connection /></el-icon></template>
                    </el-input>
                  </el-form-item>
                  <el-form-item label="安装位置" prop="location">
                    <el-input v-model="form.location" placeholder="例：A 区 - 1 号门">
                      <template #prefix><el-icon><Location /></el-icon></template>
                    </el-input>
                  </el-form-item>
                  <el-form-item label="AI 调度">
                    <div class="ai-switch-row">
                      <el-switch v-model="form.ai_enabled" :active-value="true" :inactive-value="false" />
                      <span class="ai-switch-label" :class="form.ai_enabled ? 'on' : 'off'">
                        {{ form.ai_enabled ? '参与 AI 调度（视频流将接入检测引擎）' : '不参与 AI 调度（仅作监控用途）' }}
                      </span>
                    </div>
                  </el-form-item>
                  <el-form-item label="检测模型">
                    <el-select v-model="form.model_type" style="width:100%">
                      <el-option label="2D 夜间检测" value="2d" />
                      <el-option label="3D MonoDINO 检测" value="3d" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="视频源" class="span-2">
                    <div class="video-source-wrap">
                      <div class="vs-tabs">
                        <button
                          v-for="t in ['本地文件', 'RTSP 流', '仿真引擎']" :key="t"
                          class="vs-tab" :class="{ active: videoSourceTab === t }"
                          type="button" :disabled="uploadingVideo" @click="setVideoTab(t)">{{ t }}</button>
                      </div>
                      <div v-if="videoSourceTab === '本地文件'" class="vs-body">
                        <input
                          ref="localVideoInput"
                          class="local-video-input"
                          type="file"
                          accept="video/mp4,video/quicktime,video/x-msvideo,video/x-matroska,video/webm,.mp4,.mov,.avi,.mkv,.webm"
                          @change="handleLocalVideoSelected"
                        />
                        <div class="local-upload-row">
                          <button
                            class="btn-local-upload"
                            type="button"
                            :disabled="uploadingVideo"
                            @click="openLocalVideoPicker">
                            {{ uploadingVideo ? '正在上传...' : '选择本机视频' }}
                          </button>
                          <span class="local-file-name" :title="selectedLocalVideoName">
                            {{ selectedLocalVideoName || '尚未选择文件' }}
                          </span>
                        </div>
                        <el-progress
                          v-if="uploadingVideo"
                          :percentage="uploadProgress"
                          :stroke-width="6"
                          :show-text="true"
                        />
                        <el-select
                          v-model="form.video_path"
                          placeholder="或选择已上传/内置视频"
                          clearable filterable style="width:100%"
                          @change="syncSelectedVideoName"
                          :loading="loadingVideos">
                          <el-option
                            v-for="v in availableVideos" :key="v.path"
                            :label="v.display_name" :value="v.path">
                            <span class="vopt-name">{{ v.display_name }}</span>
                            <span class="vopt-filename">{{ v.source === 'uploaded' ? '已上传' : '内置' }} · {{ v.filename }}</span>
                          </el-option>
                        </el-select>
                        <p class="vs-hint">本机视频会先上传到主后端，再循环播放并接入检测流程</p>
                      </div>
                      <div v-else-if="videoSourceTab === 'RTSP 流'" class="vs-body">
                        <el-input
                          v-model="form.video_path"
                          placeholder="rtsp://192.168.1.100:554/stream">
                          <template #prefix><el-icon><Link /></el-icon></template>
                        </el-input>
                        <p class="vs-hint">填写摄像头 RTSP 地址，或用 FFmpeg 将本地视频推流后填入</p>
                      </div>
                      <div v-else class="vs-body">
                        <div class="vs-sim-badge">
                          <el-icon><Monitor /></el-icon>
                          <span>接入 MetaDrive 仿真引擎输出画面</span>
                        </div>
                        <p class="vs-hint">需先在「仿真推演」页启动仿真任务</p>
                      </div>
                      <div v-if="form.type === 'Camera'" class="analytics-region-row">
                        <div>
                          <strong>分析区域</strong>
                          <span v-if="form.video_path">保存设备后可立即绘制车道区域和方向</span>
                          <span v-else>请先选择视频源，再配置参与统计与违规判断的区域</span>
                        </div>
                        <button
                          type="button"
                          class="btn-region-editor"
                          :disabled="!form.video_path || saving || uploadingVideo"
                          @click="submitForm(true)"
                        >
                          <el-icon><Aim /></el-icon>
                          保存并编辑区域
                        </button>
                      </div>
                      <p v-if="form.type === 'Camera'" class="region-warning">
                        未配置有效车道区域时，该摄像头仅显示检测结果，不参与违规、流量、停车和拥堵统计。
                      </p>
                    </div>
                  </el-form-item>
                </div>
              </el-form>
            </div>

            <div class="modal-footer">
              <button class="btn-cancel" :disabled="uploadingVideo" @click="closeDialog">取消</button>
              <button class="btn-confirm" :class="{ loading: saving }" :disabled="saving || uploadingVideo" @click="submitForm(false)">
                <el-icon v-if="saving" class="spin"><Loading /></el-icon>
                <el-icon v-else><Check /></el-icon>
                {{ saving ? '保存中...' : (editTarget ? '保存修改' : '确认添加') }}
              </button>
            </div>
          </div>
        </div>
      </transition>
    </teleport>

    <CameraRuleEditor v-model="ruleEditorVisible" :device="ruleEditorDevice" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import axios from 'axios';
import { ElMessage, ElMessageBox } from 'element-plus';
import { Search, Plus, Edit, Delete, Loading, Close, Check, VideoCamera, Connection, Location, Link, Monitor, Aim } from '@element-plus/icons-vue';
import CameraRuleEditor from './CameraRuleEditor.vue';

interface Device {
  id: string; name: string; type: string;
  ip_address: string; location: string; status: string;
  video_path?: string; ai_enabled: boolean;
  model_type: string;
}

interface VideoOption {
  filename: string; path: string; display_name: string;
  url?: string; source?: 'builtin' | 'uploaded';
}

const devices = ref<Device[]>([]);
const loading = ref(false);
const search = ref('');
const filterType = ref('');
const filterStatus = ref('');
const ruleEditorVisible = ref(false);
const ruleEditorDevice = ref<Device | null>(null);

const statusLabel = (s: string) => ({ online: '在线', offline: '离线', maintenance: '维护中' }[s] || s);

const filtered = computed(() => devices.value.filter(d => {
  const q = search.value.toLowerCase();
  return (!q || d.name.toLowerCase().includes(q) || d.ip_address.includes(q) || (d.location || '').toLowerCase().includes(q))
    && (!filterType.value || d.type === filterType.value)
    && (!filterStatus.value || d.status === filterStatus.value);
}));

const loadDevices = async () => {
  loading.value = true;
  try { const res = await axios.get('/api/v1/devices/'); devices.value = res.data; }
  catch { ElMessage.error('加载设备失败'); }
  finally { loading.value = false; }
};

const dialogVisible = ref(false);
const saving = ref(false);
const editTarget = ref<Device | null>(null);
const formRef = ref();
const form = ref({ name: '', type: 'Camera', ip_address: '', location: '', status: 'online', ai_enabled: true, video_path: '', model_type: '2d' });

// 视频源选项卡
const videoSourceTab = ref('本地文件');
const availableVideos = ref<VideoOption[]>([]);
const loadingVideos = ref(false);
const localVideoInput = ref<HTMLInputElement | null>(null);
const uploadingVideo = ref(false);
const uploadProgress = ref(0);
const selectedLocalVideoName = ref('');

const setVideoTab = (tab: string) => {
  if (uploadingVideo.value) return;
  if (videoSourceTab.value === tab) return;
  videoSourceTab.value = tab;
  selectedLocalVideoName.value = '';
  if (tab === '仿真引擎') {
    form.value.video_path = 'simulation';
  } else if (tab === 'RTSP 流') {
    if (!/^rtmps?:\/\//i.test(form.value.video_path)) form.value.video_path = '';
  } else if (
    form.value.video_path === 'simulation'
    || /^rtmps?:\/\//i.test(form.value.video_path)
  ) {
    form.value.video_path = '';
  }
};

const closeDialog = () => {
  if (uploadingVideo.value) {
    ElMessage.warning('视频仍在上传，请稍候');
    return;
  }
  dialogVisible.value = false;
};

const syncSelectedVideoName = () => {
  const selected = availableVideos.value.find(v => v.path === form.value.video_path);
  selectedLocalVideoName.value = selected?.display_name || '';
};

const loadAvailableVideos = async () => {
  loadingVideos.value = true;
  try {
    const res = await axios.get('/api/v1/devices/available-videos');
    availableVideos.value = res.data;
    syncSelectedVideoName();
  } catch { /* ignore */ }
  finally { loadingVideos.value = false; }
};

const openLocalVideoPicker = () => {
  if (!uploadingVideo.value) localVideoInput.value?.click();
};

const handleLocalVideoSelected = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;

  const extension = file.name.includes('.')
    ? `.${file.name.split('.').pop()?.toLowerCase()}`
    : '';
  if (!['.mp4', '.mov', '.avi', '.mkv', '.webm'].includes(extension)) {
    ElMessage.error('仅支持 MP4、MOV、AVI、MKV 或 WebM 视频');
    input.value = '';
    return;
  }

  const body = new FormData();
  body.append('file', file);
  uploadingVideo.value = true;
  uploadProgress.value = 0;
  selectedLocalVideoName.value = file.name;
  try {
    const res = await axios.post('/api/v1/devices/upload-video', body, {
      onUploadProgress: (progressEvent) => {
        if (progressEvent.total) {
          uploadProgress.value = Math.min(
            99,
            Math.round((progressEvent.loaded * 100) / progressEvent.total),
          );
        }
      },
    });
    const uploaded: VideoOption = {
      filename: res.data.filename,
      path: res.data.path,
      display_name: res.data.display_name,
      url: res.data.url,
      source: 'uploaded',
    };
    if (!availableVideos.value.some(item => item.path === uploaded.path)) {
      availableVideos.value.push(uploaded);
    }
    form.value.video_path = uploaded.path;
    selectedLocalVideoName.value = res.data.original_name || file.name;
    uploadProgress.value = 100;
    ElMessage.success('本机视频上传成功');
  } catch (error: any) {
    form.value.video_path = '';
    selectedLocalVideoName.value = '';
    const detail = error?.response?.data?.detail;
    ElMessage.error(typeof detail === 'string' ? detail : '视频上传失败');
  } finally {
    uploadingVideo.value = false;
    input.value = '';
  }
};

const rules = {
  name: [{ required: true, message: '请输入设备名称', trigger: 'blur' }],
  type: [{ required: true, message: '请选择设备类型', trigger: 'change' }],
  ip_address: [{ required: true, message: '请输入 IP 地址', trigger: 'blur' }],
};

const openAdd = () => {
  editTarget.value = null;
  form.value = { name: '', type: 'Camera', ip_address: '', location: '', status: 'online', ai_enabled: true, video_path: '', model_type: '2d' };
  videoSourceTab.value = '本地文件';
  selectedLocalVideoName.value = '';
  uploadProgress.value = 0;
  loadAvailableVideos();
  dialogVisible.value = true;
};
const openEdit = (dev: Device) => {
  editTarget.value = dev;
  const vp = dev.video_path || '';
  form.value = { name: dev.name, type: dev.type, ip_address: dev.ip_address, location: dev.location, status: dev.status, ai_enabled: dev.ai_enabled !== false, video_path: vp, model_type: dev.model_type || '2d' };
  if (vp === 'simulation') videoSourceTab.value = '仿真引擎';
  else if (vp.startsWith('rtsp://') || vp.startsWith('rtmp://')) videoSourceTab.value = 'RTSP 流';
  else videoSourceTab.value = '本地文件';
  selectedLocalVideoName.value = videoSourceTab.value === '本地文件'
    ? (vp.split(/[/\\]/).pop() || '')
    : '';
  uploadProgress.value = 0;
  loadAvailableVideos();
  dialogVisible.value = true;
};

const openRuleEditor = (dev: Device) => {
  ruleEditorDevice.value = dev;
  ruleEditorVisible.value = true;
};

const submitForm = async (editRulesAfterSave = false) => {
  try {
    await formRef.value.validate();
  } catch {
    return;
  }

  saving.value = true;
  try {
    const response = editTarget.value
      ? await axios.put(`/api/v1/devices/${editTarget.value.id}`, form.value)
      : await axios.post('/api/v1/devices/', form.value);
    const savedDevice = response.data as Device;
    ElMessage.success(editTarget.value ? '设备已更新' : '设备已添加');
    dialogVisible.value = false;
    await loadDevices();
    if (editRulesAfterSave && savedDevice.type === 'Camera') {
      const refreshedDevice = devices.value.find(item => item.id === savedDevice.id) || savedDevice;
      openRuleEditor(refreshedDevice);
    }
  } catch {
    ElMessage.error('操作失败');
  } finally {
    saving.value = false;
  }
};

const toggleAiEnabled = async (dev: Device) => {
  try {
    await axios.put(`/api/v1/devices/${dev.id}`, {
      name: dev.name, type: dev.type, ip_address: dev.ip_address,
      location: dev.location, status: dev.status,
      video_path: dev.video_path, ai_enabled: dev.ai_enabled,
      model_type: dev.model_type,
    });
  } catch {
    dev.ai_enabled = !dev.ai_enabled;
    ElMessage.error('更新失败');
  }
};

const toggleModelType = async (dev: Device) => {
  try {
    await axios.put(`/api/v1/devices/${dev.id}`, {
      name: dev.name, type: dev.type, ip_address: dev.ip_address,
      location: dev.location, status: dev.status,
      video_path: dev.video_path, ai_enabled: dev.ai_enabled,
      model_type: dev.model_type,
    });
    ElMessage.success(`已切换为 ${dev.model_type === '3d' ? '3D' : '2D'} 检测`);
  } catch {
    dev.model_type = dev.model_type === '3d' ? '2d' : '3d';
    ElMessage.error('切换失败');
  }
};

const confirmDelete = async (dev: Device) => {
  try {
    await ElMessageBox.confirm(`确认删除设备「${dev.name}」？`, '删除确认', {
      confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning',
    });
    await axios.delete(`/api/v1/devices/${dev.id}`);
    ElMessage.success('设备已删除');
    await loadDevices();
  } catch (e: any) { if (e !== 'cancel') ElMessage.error('删除失败'); }
};

onMounted(loadDevices);
</script>

<style scoped>
.dm-wrap { height: 100%; display: flex; flex-direction: column; padding: 20px; gap: 16px; }

/* 工具栏 */
.toolbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.toolbar-left { display: flex; gap: 10px; align-items: center; flex: 1; }
.toolbar-right { display: flex; align-items: center; gap: 14px; }
.search-input { width: 260px; }
.filter-select { width: 130px; }
.count-label { font-size: 13px; color: #64748b; white-space: nowrap; }
.btn-add {
  display: flex; align-items: center; gap: 6px;
  background: linear-gradient(135deg, #00eaff, #0080ff);
  color: #000; border: none; padding: 8px 18px; border-radius: 6px;
  font-weight: 700; font-size: 13px; cursor: pointer;
  transition: opacity 0.2s; white-space: nowrap;
}
.btn-add:hover { opacity: 0.85; }

/* 表格 */
.table-wrap {
  flex: 1; overflow-y: auto; min-height: 0;
  background: rgba(0, 55, 120, 0.65);
  border: 1px solid rgba(0, 220, 255, 0.15); border-radius: 8px;
}
.t-head, .t-row {
  display: grid;
  grid-template-columns: 1.2fr 1.5fr 0.9fr 1.3fr 1.5fr 0.9fr 1fr 1fr 1.05fr;
  padding: 10px 16px; align-items: center; gap: 8px;
}
.t-head {
  background: rgba(0,0,0,0.35); color: #64748b;
  font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.8px;
  border-bottom: 1px solid rgba(255,255,255,0.06);
  position: sticky; top: 0; z-index: 1;
}
.t-row { border-bottom: 1px solid rgba(255,255,255,0.04); font-size: 13px; color: #cbd5e1; transition: background 0.15s; }
.t-row:hover { background: rgba(255,255,255,0.04); }
.t-row:last-child { border-bottom: none; }
.mono { font-family: monospace; font-size: 12px; }
.muted { color: #64748b; }
.bold { font-weight: 600; color: #f1f5f9; }
.type-badge { display: inline-block; padding: 2px 8px; border-radius: 3px; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; }
.type-badge.camera { background: rgba(0,234,255,0.12); color: #00eaff; }
.type-badge.radar  { background: rgba(168,85,247,0.15); color: #a855f7; }
.type-badge.lidar  { background: rgba(251,191,36,0.15); color: #fbbf24; }
.col-status { display: flex; align-items: center; gap: 6px; }
.status-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.status-dot.online { background: #22c55e; box-shadow: 0 0 6px #22c55e; }
.status-dot.offline { background: #ef4444; }
.status-dot.maintenance { background: #f59e0b; }
.status-text { font-size: 12px; font-weight: 600; }
.status-text.online { color: #22c55e; }
.status-text.offline { color: #ef4444; }
.status-text.maintenance { color: #f59e0b; }
.col-action { display: flex; gap: 6px; }

/* AI 调度列 */
.col-ai { display: flex; align-items: center; gap: 7px; }
.ai-label { font-size: 11px; font-weight: 600; }
.ai-label.on  { color: #00eaff; }
.ai-label.off { color: #475569; }

/* 检测模型列 */
.col-model { display: flex; align-items: center; }
.model-select { width: 100%; }
:deep(.model-select .el-input__wrapper) {
  background: rgba(255,255,255,0.04) !important;
  box-shadow: none !important;
  border: 1px solid rgba(255,255,255,0.1);
  border-radius: 4px;
  height: 26px;
}
:deep(.model-select .el-input__inner) { color: #cbd5e1; font-size: 12px; }

/* AI 调度表单行 */
.ai-switch-row { display: flex; align-items: center; gap: 12px; padding: 4px 0; }
.ai-switch-label { font-size: 13px; }
.ai-switch-label.on  { color: #00eaff; }
.ai-switch-label.off { color: #64748b; }

/* 视频源选择器 */
.video-source-wrap { width: 100%; }
.vs-tabs { display: flex; gap: 4px; margin-bottom: 10px; }
.vs-tab {
  padding: 5px 14px; border-radius: 4px; font-size: 12px; font-weight: 600;
  border: 1px solid rgba(255,255,255,0.1); background: transparent;
  color: #64748b; cursor: pointer; transition: all 0.15s;
}
.vs-tab.active { background: rgba(0,234,255,0.12); border-color: rgba(0,234,255,0.4); color: #00eaff; }
.vs-tab:hover:not(.active) { border-color: rgba(255,255,255,0.2); color: #94a3b8; }
.vs-tab:disabled { cursor: not-allowed; opacity: 0.5; }
.vs-body { display: flex; flex-direction: column; gap: 6px; }
.local-video-input { display: none; }
.local-upload-row { display: flex; align-items: center; gap: 10px; min-width: 0; }
.btn-local-upload {
  flex: 0 0 auto; padding: 7px 14px; border-radius: 5px;
  border: 1px solid rgba(0,234,255,0.4); background: rgba(0,234,255,0.1);
  color: #00eaff; font-size: 12px; font-weight: 600; cursor: pointer;
}
.btn-local-upload:hover:not(:disabled) { background: rgba(0,234,255,0.18); }
.btn-local-upload:disabled { cursor: not-allowed; opacity: 0.55; }
.local-file-name {
  min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  color: #94a3b8; font-size: 12px;
}
.vs-hint { margin: 0; font-size: 11px; color: #475569; line-height: 1.5; }
.vopt-name { font-weight: 600; color: #e2e8f0; margin-right: 8px; }
.vopt-filename { font-size: 11px; color: #64748b; font-family: monospace; }
.vs-sim-badge {
  display: flex; align-items: center; gap: 10px;
  padding: 10px 14px; border-radius: 6px;
  background: rgba(168,85,247,0.1); border: 1px solid rgba(168,85,247,0.25);
  color: #a855f7; font-size: 13px; font-weight: 600;
}
.analytics-region-row {
  margin-top: 10px; padding: 10px 12px;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  border: 1px solid rgba(0,234,255,0.22); border-radius: 6px;
  background: rgba(0,234,255,0.06);
}
.analytics-region-row > div { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.analytics-region-row strong { color: #c9f7ff; font-size: 12px; }
.analytics-region-row span { color: #64748b; font-size: 11px; line-height: 1.4; }
.btn-region-editor {
  flex: 0 0 auto; display: flex; align-items: center; gap: 5px;
  padding: 7px 10px; border-radius: 5px;
  border: 1px solid rgba(0,234,255,0.4); background: rgba(0,234,255,0.1);
  color: #00eaff; font-size: 11px; font-weight: 700; cursor: pointer;
}
.btn-region-editor:hover:not(:disabled) { background: rgba(0,234,255,0.18); }
.btn-region-editor:disabled { opacity: 0.4; cursor: not-allowed; }
.region-warning { margin: 7px 0 0; color: #f59e0b; font-size: 11px; line-height: 1.5; }

/* Element Plus switch 颜色覆盖 */
:deep(.el-switch.is-checked .el-switch__core) { background: #00eaff; border-color: #00eaff; }
:deep(.el-switch__core) { background: rgba(255,255,255,0.15); border-color: rgba(255,255,255,0.2); }
.btn-icon {
  background: transparent; border: 1px solid rgba(255,255,255,0.1);
  color: #94a3b8; width: 28px; height: 28px; border-radius: 4px;
  cursor: pointer; display: flex; align-items: center; justify-content: center; transition: all 0.2s;
}
.btn-icon:hover { border-color: #00eaff; color: #00eaff; }
.btn-icon.rule { color: #67e8f9; border-color: rgba(103,232,249,0.25); }
.btn-icon.rule:hover { background: rgba(0,234,255,0.1); }
.btn-icon.danger:hover { border-color: #ef4444; color: #ef4444; }
.empty-state { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 60px; color: #475569; font-size: 14px; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.row-enter-active, .row-leave-active { transition: all 0.2s ease; }
.row-enter-from, .row-leave-to { opacity: 0; transform: translateX(-10px); }

/* ===== 弹窗 ===== */
.modal-mask {
  position: fixed; inset: 0; z-index: 2000;
  background: rgba(0, 30, 80, 0.85);
  backdrop-filter: blur(6px);
  display: flex; align-items: center; justify-content: center;
}
.modal-box {
  width: 520px; border-radius: 12px; overflow: hidden;
  background: linear-gradient(160deg, #0d1f3c 0%, #071428 100%);
  border: 1px solid rgba(0, 234, 255, 0.2);
  box-shadow: 0 0 60px rgba(0, 234, 255, 0.08), 0 24px 48px rgba(0,0,0,0.6);
  position: relative;
}
.modal-glow-bar {
  height: 3px;
  background: linear-gradient(90deg, transparent, #00eaff 40%, #0080ff 70%, transparent);
}
.modal-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 20px 24px 16px;
  border-bottom: 1px solid rgba(255,255,255,0.07);
}
.modal-title {
  display: flex; align-items: center; gap: 10px;
  font-size: 16px; font-weight: 700; color: #e2e8f0; letter-spacing: 0.5px;
}
.title-icon { color: #00eaff; font-size: 18px; }
.modal-close {
  background: transparent; border: none; color: #64748b;
  cursor: pointer; width: 28px; height: 28px; border-radius: 6px;
  display: flex; align-items: center; justify-content: center;
  transition: all 0.2s; font-size: 16px;
}
.modal-close:hover { background: rgba(255,255,255,0.08); color: #fff; }

.modal-body { padding: 24px; }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
.span-2 { grid-column: span 2; }

/* Element Plus 表单覆盖 */
:deep(.device-form .el-form-item__label) {
  color: #94a3b8; font-size: 12px; font-weight: 600;
  text-transform: uppercase; letter-spacing: 0.6px; padding-bottom: 6px;
}
:deep(.device-form .el-input__wrapper) {
  background: rgba(255,255,255,0.04);
  box-shadow: none !important;
  border: 1px solid rgba(255,255,255,0.1);
  border-radius: 6px; transition: border-color 0.2s;
}
:deep(.device-form .el-input__wrapper:hover),
:deep(.device-form .el-input__wrapper.is-focus) {
  border-color: rgba(0, 234, 255, 0.5) !important;
}
:deep(.device-form .el-input__inner) { color: #f1f5f9; font-size: 13px; }
:deep(.device-form .el-input__prefix) { color: #64748b; }
:deep(.device-form .el-select .el-input__wrapper) {
  background: rgba(255,255,255,0.04);
  box-shadow: none !important;
  border: 1px solid rgba(255,255,255,0.1); border-radius: 6px;
}
:deep(.device-form .el-form-item) { margin-bottom: 18px; }

.modal-footer {
  display: flex; justify-content: flex-end; align-items: center; gap: 10px;
  padding: 16px 24px 20px;
  border-top: 1px solid rgba(255,255,255,0.07);
}
.btn-cancel {
  padding: 9px 20px; border-radius: 6px; font-size: 13px; font-weight: 600;
  background: rgba(255,255,255,0.06); color: #94a3b8; border: 1px solid rgba(255,255,255,0.1);
  cursor: pointer; transition: all 0.2s;
}
.btn-cancel:hover { background: rgba(255,255,255,0.1); color: #cbd5e1; }
.btn-confirm {
  display: flex; align-items: center; gap: 7px;
  padding: 9px 22px; border-radius: 6px; font-size: 13px; font-weight: 700;
  background: linear-gradient(135deg, #00eaff, #0080ff);
  color: #000; border: none; cursor: pointer; transition: opacity 0.2s;
}
.btn-confirm:hover { opacity: 0.88; }
.btn-confirm:disabled { opacity: 0.45; cursor: not-allowed; }

/* 弹窗动画 */
.modal-enter-active { animation: modal-in 0.22s ease; }
.modal-leave-active { animation: modal-in 0.18s ease reverse; }
@keyframes modal-in {
  from { opacity: 0; transform: scale(0.95) translateY(10px); }
  to   { opacity: 1; transform: scale(1) translateY(0); }
}
</style>
