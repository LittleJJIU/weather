<template>
  <div class="dm-wrap">
    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="toolbar-left">
        <el-input v-model="search" placeholder="搜索标题 / 描述..." clearable class="search-input" @change="onFilterChange" @clear="onFilterChange">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="filterType" placeholder="全部类型" clearable class="filter-select" @change="onFilterChange">
          <el-option label="危险" value="danger" />
          <el-option label="警告" value="warning" />
          <el-option label="信息" value="info" />
        </el-select>
        <el-select v-model="filterStatus" placeholder="全部状态" clearable class="filter-select" @change="onFilterChange">
          <el-option label="待处理" value="pending" />
          <el-option label="已确认" value="confirmed" />
          <el-option label="已忽略" value="ignored" />
        </el-select>
      </div>
      <div class="toolbar-right">
        <span class="count-label">共 {{ totalEvents }} 条</span>
        <button class="btn-add" @click="openAdd">
          <el-icon><Plus /></el-icon> 新增事件
        </button>
      </div>
    </div>

    <!-- 批量操作浮动栏 -->
    <transition name="bulk-bar">
      <div class="bulk-bar" v-if="selected.size > 0">
        <div class="bulk-info">
          <el-icon><Check /></el-icon>
          已选 <strong>{{ selected.size }}</strong> 条
        </div>
        <div class="bulk-actions">
          <button class="bulk-btn confirm" :disabled="bulkLoading" @click="bulkAction('confirm')">
            <el-icon><Check /></el-icon> 批量确认
          </button>
          <button class="bulk-btn ignore" :disabled="bulkLoading" @click="bulkAction('ignore')">
            <el-icon><Hide /></el-icon> 批量忽略
          </button>
          <button class="bulk-btn del" :disabled="bulkLoading" @click="bulkAction('delete')">
            <el-icon><Delete /></el-icon> 批量删除
          </button>
          <button class="bulk-btn cancel" @click="selected.clear(); selected = new Set()">
            取消选择
          </button>
        </div>
      </div>
    </transition>

    <!-- 统计卡片 -->
    <div class="stat-row">
      <div class="stat-card danger">
        <div class="stat-val">{{ stats.danger_count }}</div>
        <div class="stat-label">危险事件</div>
      </div>
      <div class="stat-card warning">
        <div class="stat-val">{{ stats.warning_count }}</div>
        <div class="stat-label">警告事件</div>
      </div>
      <div class="stat-card pending">
        <div class="stat-val">{{ stats.pending_count ?? pendingCount }}</div>
        <div class="stat-label">待处理</div>
      </div>
      <div class="stat-card info">
        <div class="stat-val">{{ stats.today_count }}</div>
        <div class="stat-label">今日新增</div>
      </div>
      <div class="stat-card total">
        <div class="stat-val">{{ stats.total_events }}</div>
        <div class="stat-label">累计总数</div>
      </div>
    </div>

    <!-- 表格 -->
    <div class="table-wrap">
      <div class="t-head">
        <span class="col-check">
          <input type="checkbox" class="cb" :checked="allSelected" :indeterminate="someSelected" @change="toggleAll" />
        </span>
        <span class="col-id">ID</span>
        <span class="col-time">时间</span>
        <span class="col-type">类型</span>
        <span class="col-title">标题</span>
        <span class="col-device">设备</span>
        <span class="col-desc">描述</span>
        <span class="col-status">状态</span>
        <span class="col-action">操作</span>
      </div>
      <div v-if="loading" class="empty-state">
        <el-icon class="spin"><Loading /></el-icon> 加载中...
      </div>
      <div v-else-if="events.length === 0" class="empty-state">暂无事件记录</div>
      <transition-group name="row" tag="div">
        <div
          class="t-row"
          v-for="ev in events"
          :key="ev.id"
          :class="{ dimmed: ev.status === 'ignored', selected: selected.has(ev.id), active: detail?.id === ev.id }"
          @click="openDetail(ev)"
        >
          <span class="col-check" @click.stop>
            <input type="checkbox" class="cb" :checked="selected.has(ev.id)" @change="toggleSelect(ev.id)" />
          </span>
          <span class="col-id mono muted">E-{{ ev.id }}</span>
          <span class="col-time mono">{{ formatTime(ev.timestamp) }}</span>
          <span class="col-type">
            <span class="type-badge" :class="ev.type">{{ typeLabel(ev.type) }}</span>
          </span>
          <span class="col-title bold">{{ ev.title }}</span>
          <span class="col-device muted">{{ ev.device_id || '—' }}</span>
          <span class="col-desc muted ellipsis">{{ ev.description || '—' }}</span>
          <span class="col-status">
            <span class="status-badge" :class="ev.status || 'pending'">
              {{ statusLabel(ev.status) }}
            </span>
          </span>
          <span class="col-action" @click.stop>
            <template v-if="!ev.status || ev.status === 'pending'">
              <button class="btn-icon confirm" title="确认处理" @click.stop="handleAction(ev, 'confirm')">
                <el-icon><Check /></el-icon>
              </button>
              <button class="btn-icon ignore" title="标记忽略" @click.stop="handleAction(ev, 'ignore')">
                <el-icon><Close /></el-icon>
              </button>
            </template>
            <button v-else class="btn-icon reset" title="重置为待处理" @click.stop="handleAction(ev, 'reset')">
              <el-icon><RefreshLeft /></el-icon>
            </button>
            <button class="btn-icon del" title="删除" @click.stop="confirmDelete(ev)">
              <el-icon><Delete /></el-icon>
            </button>
          </span>
        </div>
      </transition-group>
    </div>

    <!-- 分页 -->
    <div class="pagination-bar" v-if="totalEvents > 0">
      <span class="pg-info">共 {{ totalEvents }} 条 / {{ totalPages }} 页</span>
      <div class="pg-controls">
        <button class="pg-btn" :disabled="currentPage <= 1" @click="goPage(currentPage - 1)">&lt;</button>
        <template v-for="p in pageNumbers" :key="p">
          <button v-if="p === '...'" class="pg-btn dots" disabled>...</button>
          <button v-else class="pg-btn" :class="{ active: p === currentPage }" @click="goPage(p as number)">{{ p }}</button>
        </template>
        <button class="pg-btn" :disabled="currentPage >= totalPages" @click="goPage(currentPage + 1)">&gt;</button>
        <el-select v-model="pageSize" class="pg-size" @change="goPage(1)">
          <el-option :value="20"  label="20 条/页" />
          <el-option :value="50"  label="50 条/页" />
          <el-option :value="100" label="100 条/页" />
        </el-select>
      </div>
    </div>

    <!-- 详情侧边抽屉 -->
    <teleport to="body">
      <transition name="drawer">
        <div v-if="detail" class="drawer-mask" @click.self="detail = null">
          <div class="drawer">
            <!-- 顶部色条 -->
            <div class="drawer-top-bar" :class="detail.type"></div>

            <!-- 标题栏 -->
            <div class="drawer-header">
              <div class="drawer-header-left">
                <span class="drawer-type-dot" :class="detail.type"></span>
                <div>
                  <div class="drawer-title">{{ detail.title }}</div>
                  <div class="drawer-sub">事件编号 #{{ detail.id }}</div>
                </div>
              </div>
              <button class="drawer-close" @click="detail = null">
                <el-icon><Close /></el-icon>
              </button>
            </div>

            <!-- 事件证据：新事件使用视频，旧记录兼容截图 -->
            <div class="drawer-snapshot">
              <video
                v-if="detail.video_path"
                :src="detail.video_path"
                class="drawer-snap-img"
                controls
                playsinline
                preload="metadata"
                @error="retryEventVideo"
                @loadedmetadata="markEventVideoReady"
              ></video>
              <img
                v-else-if="detail.snapshot_path"
                :src="detail.snapshot_path"
                class="drawer-snap-img"
                alt="事件截图"
              />
              <div v-else class="drawer-snap-empty">
                <el-icon style="font-size:32px; opacity:0.25;"><VideoCamera /></el-icon>
                <span>暂无事件视频</span>
              </div>
            </div>

            <!-- 信息列表 -->
            <div class="drawer-fields">
              <div class="drawer-field">
                <span class="df-label">触发时间</span>
                <span class="df-val">{{ formatTime(detail.timestamp) }}</span>
              </div>
              <div class="drawer-field">
                <span class="df-label">所属设备</span>
                <span class="df-val">{{ detail.device_id || '—' }}</span>
              </div>
              <div class="drawer-field">
                <span class="df-label">严重程度</span>
                <span class="df-val" :class="detail.type">
                  {{ { danger: '高危', warning: '中等', info: '低' }[detail.type] || '—' }}
                </span>
              </div>
              <div class="drawer-field">
                <span class="df-label">当前状态</span>
                <span class="status-badge" :class="detail.status || 'pending'">
                  {{ statusLabel(detail.status) }}
                </span>
              </div>
              <div class="drawer-field" v-if="detail.meta_data?.stats?.vehicle_count != null">
                <span class="df-label">场景车辆数</span>
                <span class="df-val accent">{{ detail.meta_data.stats.vehicle_count }}</span>
              </div>
              <div class="drawer-field" v-if="detail.meta_data?.stats?.avg_speed != null">
                <span class="df-label">平均车速</span>
                <span class="df-val">{{ detail.meta_data.stats.avg_speed }} km/h</span>
              </div>
            </div>

            <!-- 描述 -->
            <div class="drawer-desc" v-if="detail.description">
              <div class="drawer-desc-label">事件描述</div>
              <p class="drawer-desc-text">{{ detail.description }}</p>
            </div>

            <!-- 操作区 -->
            <div class="drawer-actions">
              <template v-if="!detail.status || detail.status === 'pending'">
                <button class="drawer-btn confirm" :disabled="detailLoading" @click="detailAction('confirm')">
                  <el-icon><Check /></el-icon> 确认处理
                </button>
                <button class="drawer-btn ignore" :disabled="detailLoading" @click="detailAction('ignore')">
                  <el-icon><Hide /></el-icon> 标记忽略
                </button>
              </template>
              <template v-else>
                <div class="drawer-processed" :class="detail.status">
                  {{ detail.status === 'confirmed' ? '✓ 已确认处理' : '✗ 已标记忽略' }}
                </div>
                <button class="drawer-btn reset" @click="detailAction('reset')">
                  <el-icon><RefreshLeft /></el-icon> 重置为待处理
                </button>
              </template>
            </div>
          </div>
        </div>
      </transition>
    </teleport>

    <!-- 新增事件弹窗 -->
    <teleport to="body">
      <transition name="modal">
        <div v-if="dialogVisible" class="modal-mask" @click.self="dialogVisible = false">
          <div class="modal-box">
            <div class="modal-glow-bar" />
            <div class="modal-header">
              <div class="modal-title">
                <el-icon class="title-icon"><Warning /></el-icon>
                新增异常事件
              </div>
              <button class="modal-close" @click="dialogVisible = false">
                <el-icon><Close /></el-icon>
              </button>
            </div>
            <div class="modal-body">
              <el-form :model="form" :rules="rules" ref="formRef" label-position="top" class="event-form">
                <div class="form-grid">
                  <el-form-item label="事件标题" prop="title" class="span-2">
                    <el-input v-model="form.title" placeholder="例：车辆违规变道">
                      <template #prefix><el-icon><Bell /></el-icon></template>
                    </el-input>
                  </el-form-item>
                  <el-form-item label="事件类型" prop="type">
                    <el-select v-model="form.type" style="width:100%">
                      <el-option label="🔴  危险" value="danger" />
                      <el-option label="🟡  警告" value="warning" />
                      <el-option label="🔵  信息" value="info" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="关联设备 ID" prop="device_id">
                    <el-input v-model="form.device_id" placeholder="例：cam-01">
                      <template #prefix><el-icon><VideoCamera /></el-icon></template>
                    </el-input>
                  </el-form-item>
                  <el-form-item label="事件描述" prop="description" class="span-2">
                    <el-input v-model="form.description" type="textarea" :rows="3" placeholder="详细描述事件情况..." />
                  </el-form-item>
                </div>
              </el-form>
            </div>
            <div class="modal-footer">
              <button class="btn-cancel" @click="dialogVisible = false">取消</button>
              <button class="btn-confirm" :disabled="saving" @click="submitForm">
                <el-icon v-if="saving" class="spin"><Loading /></el-icon>
                <el-icon v-else><Check /></el-icon>
                {{ saving ? '提交中...' : '确认提交' }}
              </button>
            </div>
          </div>
        </div>
      </transition>
    </teleport>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import axios from 'axios';
import { ElMessage, ElMessageBox } from 'element-plus';
import {
  Search, Plus, Delete, Loading, Close, Check, Warning,
  Bell, VideoCamera, RefreshLeft, Hide, Picture,
} from '@element-plus/icons-vue';

interface Event {
  id: number; timestamp: string; type: string;
  title: string; device_id: string; description: string;
  status?: string; meta_data?: any;
  snapshot_path?: string; video_path?: string;
}

const events = ref<Event[]>([]);
const eventVideoRetries = new WeakMap<HTMLVideoElement, number>();

// Event rows can arrive before post-event recording has finished. A bounded
// retry lets the same drawer recover from the temporary 404 automatically.
const retryEventVideo = (event: globalThis.Event) => {
  const video = event.currentTarget as HTMLVideoElement;
  const attempt = eventVideoRetries.get(video) ?? 0;
  if (attempt >= 40) return;
  eventVideoRetries.set(video, attempt + 1);
  window.setTimeout(() => {
    if (!video.isConnected) return;
    const source = video.dataset.eventVideoSource || video.getAttribute('src');
    if (!source) return;
    video.dataset.eventVideoSource = source;
    const retryUrl = new URL(source, window.location.href);
    retryUrl.searchParams.set('_clip_retry', String(Date.now()));
    video.src = retryUrl.toString();
    video.load();
  }, 3000);
};

const markEventVideoReady = (event: globalThis.Event) => {
  eventVideoRetries.delete(event.currentTarget as HTMLVideoElement);
};
const loading = ref(false);
const bulkLoading = ref(false);
const search = ref('');
const filterType = ref('');
const filterStatus = ref('');
const stats = ref({ danger_count: 0, warning_count: 0, today_count: 0, total_events: 0, pending_count: 0 });

// 分页
const currentPage = ref(1);
const pageSize = ref(20);
const totalEvents = ref(0);
const totalPages = computed(() => Math.max(1, Math.ceil(totalEvents.value / pageSize.value)));

const pageNumbers = computed(() => {
  const total = totalPages.value;
  const cur = currentPage.value;
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  const pages: (number | string)[] = [1];
  if (cur > 3) pages.push('...');
  for (let i = Math.max(2, cur - 1); i <= Math.min(total - 1, cur + 1); i++) pages.push(i);
  if (cur < total - 2) pages.push('...');
  if (total > 1) pages.push(total);
  return pages;
});

const goPage = (p: number) => {
  currentPage.value = Math.max(1, Math.min(p, totalPages.value));
  loadEvents();
};

// 勾选集合
let selected = ref<Set<number>>(new Set());

const pendingCount = computed(() => stats.value.pending_count ?? 0);
const allSelected = computed(() => events.value.length > 0 && events.value.every(e => selected.value.has(e.id)));
const someSelected = computed(() => events.value.some(e => selected.value.has(e.id)) && !allSelected.value);

const toggleSelect = (id: number) => {
  const s = new Set(selected.value);
  s.has(id) ? s.delete(id) : s.add(id);
  selected.value = s;
};

const toggleAll = () => {
  if (allSelected.value) {
    selected.value = new Set();
  } else {
    selected.value = new Set(events.value.map(e => e.id));
  }
};

const typeLabel   = (t: string) => ({ danger: '危险', warning: '警告', info: '信息' }[t] || t);
const statusLabel = (s?: string) => ({ confirmed: '已确认', ignored: '已忽略' }[s ?? ''] ?? '待处理');

const formatTime = (ts: string) => {
  if (!ts) return '—';
  const d = new Date(ts);
  return d.toLocaleDateString('zh-CN') + ' ' + d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
};

// 筛选变化时重回第1页
const onFilterChange = () => {
  currentPage.value = 1;
  loadEvents();
};

const loadEvents = async () => {
  loading.value = true;
  try {
    const params: any = { page: currentPage.value, page_size: pageSize.value };
    if (filterType.value) params.type = filterType.value;
    if (filterStatus.value) params.status = filterStatus.value;
    if (search.value) params.search = search.value;

    const [evRes, stRes] = await Promise.all([
      axios.get('/api/v1/events/', { params }),
      axios.get('/api/v1/events/stats'),
    ]);
    events.value = evRes.data.items;
    totalEvents.value = evRes.data.total;
    stats.value = stRes.data;
  } catch { ElMessage.error('加载事件失败'); }
  finally { loading.value = false; }
};

// 单条操作
const handleAction = async (ev: Event, action: 'confirm' | 'ignore' | 'reset') => {
  try {
    const res = await axios.patch(`/api/v1/events/${ev.id}/${action}`);
    ev.status = res.data.status;
    ElMessage.success({ confirm: '已确认', ignore: '已忽略', reset: '已重置' }[action]);
  } catch { ElMessage.error('操作失败'); }
};

// 批量操作
const bulkAction = async (action: 'confirm' | 'ignore' | 'delete') => {
  const ids = [...selected.value];
  if (!ids.length) return;

  const labelMap = { confirm: '确认', ignore: '忽略', delete: '删除' };
  try {
    await ElMessageBox.confirm(
      `确认对选中的 ${ids.length} 条事件执行「批量${labelMap[action]}」？`,
      '批量操作',
      { confirmButtonText: '确认', cancelButtonText: '取消', type: 'warning' }
    );
  } catch { return; }

  bulkLoading.value = true;
  try {
    await axios.post(`/api/v1/events/bulk/${action}`, { ids });
    if (action === 'delete') {
      events.value = events.value.filter(e => !ids.includes(e.id));
      stats.value.total_events -= ids.length;
    } else {
      const newStatus = action === 'confirm' ? 'confirmed' : 'ignored';
      events.value.forEach(e => { if (ids.includes(e.id)) e.status = newStatus; });
    }
    selected.value = new Set();
    ElMessage.success(`已批量${labelMap[action]} ${ids.length} 条`);
    await loadEvents();
  } catch { ElMessage.error('批量操作失败'); }
  finally { bulkLoading.value = false; }
};

const confirmDelete = async (ev: Event) => {
  try {
    await ElMessageBox.confirm(`确认删除事件「${ev.title}」？`, '删除确认', {
      confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning',
    });
    await axios.delete(`/api/v1/events/${ev.id}`);
    ElMessage.success('事件已删除');
    await loadEvents();
  } catch (e: any) { if (e !== 'cancel') ElMessage.error('删除失败'); }
};

// 详情抽屉
const detail = ref<Event | null>(null);
const detailLoading = ref(false);

const openDetail = (ev: Event) => {
  detail.value = detail.value?.id === ev.id ? null : { ...ev };
};

const detailAction = async (action: 'confirm' | 'ignore' | 'reset') => {
  if (!detail.value) return;
  detailLoading.value = true;
  try {
    const res = await axios.patch(`/api/v1/events/${detail.value.id}/${action}`);
    const updated = res.data;
    // 同步列表
    const ev = events.value.find(e => e.id === detail.value!.id);
    if (ev) ev.status = updated.status;
    detail.value = { ...detail.value, status: updated.status };
    stats.value.pending_count = pendingCount.value;
    ElMessage.success({ confirm: '已确认', ignore: '已忽略', reset: '已重置' }[action]);
  } catch { ElMessage.error('操作失败'); }
  finally { detailLoading.value = false; }
};
const dialogVisible = ref(false);
const saving = ref(false);
const formRef = ref();
const form = ref({ title: '', type: 'warning', device_id: '', description: '' });
const rules = {
  title: [{ required: true, message: '请输入事件标题', trigger: 'blur' }],
  type:  [{ required: true, message: '请选择事件类型', trigger: 'change' }],
};
const openAdd = () => {
  form.value = { title: '', type: 'warning', device_id: '', description: '' };
  dialogVisible.value = true;
};
const submitForm = async () => {
  await formRef.value.validate(async (valid: boolean) => {
    if (!valid) return;
    saving.value = true;
    try {
      await axios.post('/api/v1/events/', form.value);
      ElMessage.success('事件已提交');
      dialogVisible.value = false;
      await loadEvents();
    } catch { ElMessage.error('提交失败'); }
    finally { saving.value = false; }
  });
};

onMounted(loadEvents);
</script>

<style scoped>
.dm-wrap { height: 100%; display: flex; flex-direction: column; padding: 20px; gap: 12px; }

/* 工具栏 */
.toolbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.toolbar-left { display: flex; gap: 10px; align-items: center; flex: 1; }
.toolbar-right { display: flex; align-items: center; gap: 10px; }
.search-input { width: 220px; }
.filter-select { width: 110px; }
.count-label { font-size: 13px; color: #64748b; white-space: nowrap; }
.btn-add {
  display: flex; align-items: center; gap: 6px;
  border: none; padding: 8px 16px; border-radius: 6px;
  font-weight: 700; font-size: 13px; cursor: pointer;
  background: linear-gradient(135deg, #00eaff, #0080ff); color: #000;
  transition: opacity 0.2s; white-space: nowrap;
}
.btn-add:hover { opacity: 0.82; }

/* 批量操作浮动栏 */
.bulk-bar {
  display: flex; align-items: center; justify-content: space-between;
  padding: 10px 16px; border-radius: 8px;
  background: linear-gradient(90deg, rgba(0,234,255,0.08), rgba(0,128,255,0.06));
  border: 1px solid rgba(0,234,255,0.25);
}
.bulk-info {
  display: flex; align-items: center; gap: 8px;
  font-size: 13px; color: #00eaff; font-weight: 600;
}
.bulk-actions { display: flex; gap: 8px; }
.bulk-btn {
  display: flex; align-items: center; gap: 6px;
  padding: 7px 14px; border-radius: 6px;
  font-size: 12px; font-weight: 700; cursor: pointer;
  border: 1px solid; transition: all 0.2s;
}
.bulk-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.bulk-btn.confirm { background: rgba(82,196,26,0.1);  color: #52c41a; border-color: rgba(82,196,26,0.3); }
.bulk-btn.confirm:not(:disabled):hover { background: rgba(82,196,26,0.2); }
.bulk-btn.ignore  { background: rgba(250,173,20,0.1); color: #faad14; border-color: rgba(250,173,20,0.3); }
.bulk-btn.ignore:not(:disabled):hover  { background: rgba(250,173,20,0.2); }
.bulk-btn.del     { background: rgba(239,68,68,0.1);  color: #ef4444; border-color: rgba(239,68,68,0.3); }
.bulk-btn.del:not(:disabled):hover     { background: rgba(239,68,68,0.2); }
.bulk-btn.cancel  { background: rgba(255,255,255,0.04); color: #64748b; border-color: rgba(255,255,255,0.1); }
.bulk-btn.cancel:hover { color: #cbd5e1; border-color: rgba(255,255,255,0.2); }

/* 浮动栏动画 */
.bulk-bar-enter-active, .bulk-bar-leave-active { transition: all 0.25s ease; }
.bulk-bar-enter-from, .bulk-bar-leave-to { opacity: 0; transform: translateY(-6px); }

/* 统计卡片 */
.stat-row { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; }
.stat-card {
  border-radius: 8px; padding: 14px 18px;
  border: 1px solid rgba(255,255,255,0.07);
  background: rgba(0,55,120,0.55);
}
.stat-card.danger  { border-color: rgba(239,68,68,0.25); background: rgba(239,68,68,0.06); }
.stat-card.warning { border-color: rgba(245,158,11,0.25); background: rgba(245,158,11,0.06); }
.stat-card.pending { border-color: rgba(250,173,20,0.3);  background: rgba(250,173,20,0.06); }
.stat-card.info    { border-color: rgba(59,130,246,0.25); background: rgba(59,130,246,0.06); }
.stat-card.total   { border-color: rgba(0,234,255,0.2);   background: rgba(0,234,255,0.05); }
.stat-val { font-size: 28px; font-weight: 800; line-height: 1; }
.stat-card.danger  .stat-val { color: #ef4444; }
.stat-card.warning .stat-val { color: #f59e0b; }
.stat-card.pending .stat-val { color: #faad14; }
.stat-card.info    .stat-val { color: #3b82f6; }
.stat-card.total   .stat-val { color: #00eaff; }
.stat-label { font-size: 12px; color: #64748b; margin-top: 6px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; }

/* 表格 */
.table-wrap {
  flex: 1; overflow-y: auto; min-height: 0;
  background: rgba(0,55,120,0.65);
  border: 1px solid rgba(0,220,255,0.15); border-radius: 8px;
}
.t-head, .t-row {
  display: grid;
  grid-template-columns: 36px 0.6fr 1.4fr 0.7fr 1.6fr 0.9fr 1.8fr 0.8fr 1fr;
  padding: 10px 16px; align-items: center; gap: 8px;
}
.t-head {
  background: rgba(0,0,0,0.35); color: #64748b;
  font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.8px;
  border-bottom: 1px solid rgba(255,255,255,0.06);
  position: sticky; top: 0; z-index: 1;
}
.t-row {
  border-bottom: 1px solid rgba(255,255,255,0.04); font-size: 13px; color: #cbd5e1;
  transition: background 0.15s; cursor: pointer;
}
.t-row:hover    { background: rgba(255,255,255,0.04); }
.t-row.selected { background: rgba(0,234,255,0.06); border-bottom-color: rgba(0,234,255,0.1); }
.t-row:last-child { border-bottom: none; }
.t-row.dimmed { opacity: 0.45; }

/* 复选框 */
.col-check { display: flex; align-items: center; justify-content: center; }
.cb {
  width: 15px; height: 15px; cursor: pointer;
  accent-color: #00eaff;
}

.mono { font-family: monospace; font-size: 12px; }
.muted { color: #64748b; }
.bold { font-weight: 600; color: #f1f5f9; }
.ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.type-badge { display: inline-block; padding: 2px 8px; border-radius: 3px; font-size: 11px; font-weight: 700; }
.type-badge.danger  { background: rgba(239,68,68,0.15);  color: #ef4444; }
.type-badge.warning { background: rgba(245,158,11,0.15); color: #f59e0b; }
.type-badge.info    { background: rgba(59,130,246,0.15); color: #60a5fa; }

.status-badge {
  display: inline-block; padding: 2px 8px; border-radius: 3px;
  font-size: 11px; font-weight: 700; border: 1px solid;
}
.status-badge.pending   { background: rgba(250,173,20,0.12); color: #faad14; border-color: rgba(250,173,20,0.3); }
.status-badge.confirmed { background: rgba(82,196,26,0.12);  color: #52c41a; border-color: rgba(82,196,26,0.3); }
.status-badge.ignored   { background: rgba(100,116,139,0.12); color: #64748b; border-color: rgba(100,116,139,0.3); }

/* 操作按钮 */
.col-action { display: flex; gap: 5px; }
.btn-icon {
  background: transparent; border: 1px solid rgba(255,255,255,0.1);
  color: #94a3b8; width: 28px; height: 28px; border-radius: 4px;
  cursor: pointer; display: flex; align-items: center; justify-content: center;
  transition: all 0.2s; flex-shrink: 0;
}
.btn-icon.confirm:hover { border-color: #52c41a; color: #52c41a; background: rgba(82,196,26,0.08); }
.btn-icon.ignore:hover  { border-color: #f59e0b; color: #f59e0b; background: rgba(245,158,11,0.08); }
.btn-icon.reset:hover   { border-color: #00eaff; color: #00eaff; background: rgba(0,234,255,0.08); }
.btn-icon.del:hover     { border-color: #ef4444; color: #ef4444; background: rgba(239,68,68,0.08); }

.empty-state { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 60px; color: #475569; font-size: 14px; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.row-enter-active, .row-leave-active { transition: all 0.2s ease; }
.row-enter-from, .row-leave-to { opacity: 0; transform: translateX(-10px); }

/* 弹窗 */
.modal-mask {
  position: fixed; inset: 0; z-index: 2000;
  background: rgba(0,8,20,0.75); backdrop-filter: blur(6px);
  display: flex; align-items: center; justify-content: center;
}
.modal-box {
  width: 520px; border-radius: 12px; overflow: hidden;
  background: linear-gradient(160deg, #0d1f3c 0%, #071428 100%);
  border: 1px solid rgba(0,234,255,0.2);
  box-shadow: 0 0 60px rgba(0,234,255,0.08), 0 24px 48px rgba(0,0,0,0.6);
}
.modal-glow-bar { height: 3px; background: linear-gradient(90deg, transparent, #ff4d4f 30%, #f59e0b 60%, transparent); }
.modal-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 20px 24px 16px; border-bottom: 1px solid rgba(255,255,255,0.07);
}
.modal-title { display: flex; align-items: center; gap: 10px; font-size: 16px; font-weight: 700; color: #e2e8f0; }
.title-icon { color: #f59e0b; font-size: 18px; }
.modal-close {
  background: transparent; border: none; color: #64748b; cursor: pointer;
  width: 28px; height: 28px; border-radius: 6px;
  display: flex; align-items: center; justify-content: center; transition: all 0.2s;
}
.modal-close:hover { background: rgba(255,255,255,0.08); color: #fff; }
.modal-body { padding: 24px; }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
.span-2 { grid-column: span 2; }

:deep(.event-form .el-form-item__label) {
  color: #94a3b8; font-size: 12px; font-weight: 600;
  text-transform: uppercase; letter-spacing: 0.6px; padding-bottom: 6px;
}
:deep(.event-form .el-input__wrapper),
:deep(.event-form .el-textarea__inner) {
  background: rgba(255,255,255,0.04); box-shadow: none !important;
  border: 1px solid rgba(255,255,255,0.1); border-radius: 6px; transition: border-color 0.2s;
}
:deep(.event-form .el-input__wrapper:hover),
:deep(.event-form .el-input__wrapper.is-focus),
:deep(.event-form .el-textarea__inner:focus) {
  border-color: rgba(245,158,11,0.5) !important;
}
:deep(.event-form .el-input__inner),
:deep(.event-form .el-textarea__inner) { color: #f1f5f9; font-size: 13px; }
:deep(.event-form .el-input__prefix) { color: #64748b; }
:deep(.event-form .el-select .el-input__wrapper) {
  background: rgba(255,255,255,0.04); box-shadow: none !important;
  border: 1px solid rgba(255,255,255,0.1); border-radius: 6px;
}
:deep(.event-form .el-form-item) { margin-bottom: 18px; }

.modal-footer {
  display: flex; justify-content: flex-end; align-items: center; gap: 10px;
  padding: 16px 24px 20px; border-top: 1px solid rgba(255,255,255,0.07);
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
  background: linear-gradient(135deg, #f59e0b, #ef4444);
  color: #000; border: none; cursor: pointer; transition: opacity 0.2s;
}
.btn-confirm:hover { opacity: 0.88; }
.btn-confirm:disabled { opacity: 0.45; cursor: not-allowed; }

.modal-enter-active { animation: modal-in 0.22s ease; }
.modal-leave-active { animation: modal-in 0.18s ease reverse; }
@keyframes modal-in {
  from { opacity: 0; transform: scale(0.95) translateY(10px); }
  to   { opacity: 1; transform: scale(1) translateY(0); }
}

/* ========================
   详情侧边抽屉
   ======================== */
.drawer-mask {
  position: fixed; inset: 0; z-index: 1500;
  background: rgba(0,8,20,0.5); backdrop-filter: blur(3px);
  display: flex; justify-content: flex-end;
}
.drawer {
  width: 380px; height: 100%;
  background: linear-gradient(160deg, #0d1f3c 0%, #060f1a 100%);
  border-left: 1px solid rgba(0,234,255,0.15);
  box-shadow: -20px 0 60px rgba(0,0,0,0.5);
  display: flex; flex-direction: column;
  overflow-y: auto;
}
.drawer-top-bar { height: 3px; flex-shrink: 0; }
.drawer-top-bar.danger  { background: linear-gradient(90deg, #ff4d4f, #ff7875); }
.drawer-top-bar.warning { background: linear-gradient(90deg, #faad14, #ffc53d); }
.drawer-top-bar.info    { background: linear-gradient(90deg, #00eaff, #0080ff); }

.drawer-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 18px 20px 14px; border-bottom: 1px solid rgba(255,255,255,0.07);
  flex-shrink: 0;
}
.drawer-header-left { display: flex; align-items: center; gap: 12px; }
.drawer-type-dot {
  width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0;
}
.drawer-type-dot.danger  { background: #ff4d4f; box-shadow: 0 0 6px #ff4d4f; }
.drawer-type-dot.warning { background: #faad14; box-shadow: 0 0 6px #faad14; }
.drawer-type-dot.info    { background: #00eaff; box-shadow: 0 0 6px #00eaff; }
.drawer-title { font-size: 15px; font-weight: 700; color: #f1f5f9; }
.drawer-sub   { font-size: 11px; color: #475569; margin-top: 2px; }
.drawer-close {
  width: 30px; height: 30px; border-radius: 6px;
  background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08);
  color: #64748b; cursor: pointer; display: flex; align-items: center; justify-content: center;
  transition: all 0.2s; flex-shrink: 0;
}
.drawer-close:hover { background: rgba(255,77,79,0.1); border-color: #ff4d4f; color: #ff4d4f; }

.drawer-snapshot {
  flex-shrink: 0; background: #000;
  min-height: 180px; display: flex; align-items: center; justify-content: center;
  border-bottom: 1px solid rgba(255,255,255,0.07);
}
.drawer-snap-img { width: 100%; display: block; max-height: 240px; object-fit: cover; }
.drawer-snap-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; color: #334155; font-size: 12px; }

.drawer-fields {
  padding: 16px 20px; display: flex; flex-direction: column; gap: 10px;
  border-bottom: 1px solid rgba(255,255,255,0.07);
}
.drawer-field { display: flex; align-items: center; justify-content: space-between; }
.df-label { font-size: 12px; color: #475569; font-weight: 600; }
.df-val { font-size: 13px; color: #e2e8f0; font-weight: 500; }
.df-val.accent  { color: #00eaff; }
.df-val.danger  { color: #ef4444; }
.df-val.warning { color: #f59e0b; }

.drawer-desc {
  padding: 14px 20px; border-bottom: 1px solid rgba(255,255,255,0.07);
}
.drawer-desc-label { font-size: 11px; font-weight: 700; color: #475569; letter-spacing: 0.8px; margin-bottom: 8px; }
.drawer-desc-text  { font-size: 13px; color: #94a3b8; line-height: 1.7; margin: 0; }

.drawer-actions {
  padding: 16px 20px; margin-top: auto;
  display: flex; flex-direction: column; gap: 8px;
}
.drawer-btn {
  display: flex; align-items: center; justify-content: center; gap: 7px;
  padding: 10px; border-radius: 7px; font-size: 13px; font-weight: 700;
  cursor: pointer; border: 1px solid; transition: all 0.2s; width: 100%;
}
.drawer-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.drawer-btn.confirm { background: rgba(82,196,26,0.1);  color: #52c41a; border-color: rgba(82,196,26,0.3); }
.drawer-btn.confirm:not(:disabled):hover { background: rgba(82,196,26,0.2); }
.drawer-btn.ignore  { background: rgba(100,116,139,0.1); color: #94a3b8; border-color: rgba(100,116,139,0.2); }
.drawer-btn.ignore:not(:disabled):hover  { background: rgba(100,116,139,0.2); }
.drawer-btn.reset   { background: rgba(0,234,255,0.06); color: #00eaff; border-color: rgba(0,234,255,0.2); }
.drawer-btn.reset:hover { background: rgba(0,234,255,0.12); }
.drawer-processed {
  padding: 10px 14px; border-radius: 7px; font-size: 13px; font-weight: 600;
  text-align: center; border: 1px solid;
}
.drawer-processed.confirmed { background: rgba(82,196,26,0.08);  color: #52c41a; border-color: rgba(82,196,26,0.2); }
.drawer-processed.ignored   { background: rgba(100,116,139,0.08); color: #64748b; border-color: rgba(100,116,139,0.2); }

/* 抽屉动画 */
.drawer-enter-active, .drawer-leave-active { transition: all 0.28s ease; }
.drawer-enter-from .drawer, .drawer-leave-to .drawer { transform: translateX(100%); }
.drawer-enter-from, .drawer-leave-to { opacity: 0; }

/* 当前选中行高亮 */
.t-row.active { background: rgba(0,234,255,0.04) !important; border-left: 2px solid rgba(0,234,255,0.4); }

/* 分页 */
.pagination-bar {
  display: flex; align-items: center; justify-content: space-between;
  padding: 10px 4px 0;
}
.pg-info { font-size: 12px; color: #64748b; }
.pg-controls { display: flex; align-items: center; gap: 4px; }
.pg-btn {
  min-width: 32px; height: 30px; border-radius: 4px;
  background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.1);
  color: #94a3b8; font-size: 12px; font-weight: 600; cursor: pointer;
  display: flex; align-items: center; justify-content: center;
  transition: all 0.15s;
}
.pg-btn:hover:not(:disabled):not(.active) { border-color: #00eaff; color: #00eaff; }
.pg-btn.active { background: rgba(0,234,255,0.15); border-color: #00eaff; color: #00eaff; }
.pg-btn:disabled { opacity: 0.35; cursor: not-allowed; }
.pg-btn.dots { border: none; background: none; }
.pg-size { width: 110px; margin-left: 8px; }
:deep(.pg-size .el-input__wrapper) {
  background: rgba(255,255,255,0.04) !important; box-shadow: none !important;
  border: 1px solid rgba(255,255,255,0.1); border-radius: 4px; height: 30px;
}
:deep(.pg-size .el-input__inner) { color: #94a3b8; font-size: 12px; }
</style>
