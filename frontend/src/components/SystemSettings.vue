<template>
  <div class="settings-container">
    <div class="page-header">
      <div class="ph-left">
        <i class="el-icon-setting"></i>
        <div class="ph-text">
          <h1>系统设置</h1>
          <small>系统配置与个性化</small>
        </div>
      </div>
      <div class="ph-line"></div>
    </div>

    <div class="settings-grid">
      <!-- Left: Navigation -->
      <div class="settings-nav glass-panel">
        <div
          v-for="tab in tabs"
          :key="tab.id"
          class="s-nav-item"
          :class="{ active: currentTab === tab.id }"
          @click="currentTab = tab.id"
        >
          <i :class="tab.icon"></i>
          <span>{{ tab.label }}</span>
          <div class="active-indicator"></div>
        </div>
      </div>

      <!-- Right: Content Area -->
      <div class="settings-content glass-panel">

        <!-- ================ 通用设置 ================ -->
        <div v-if="currentTab === 'general'" class="s-section fade-in">
          <div class="section-title">全局参数配置</div>

          <div class="form-group">
            <div class="fg-label">系统节点名称</div>
            <el-input v-model="config.sysName" class="sci-fi-input" />
          </div>

          <div class="form-group">
            <div class="fg-label">API 服务地址</div>
            <el-input v-model="config.apiEndpoint" class="sci-fi-input">
              <template #prepend>HTTPS://</template>
            </el-input>
          </div>

          <div class="form-row">
            <div class="form-group">
              <div class="fg-label">最大并发任务数</div>
              <el-input-number v-model="config.maxTasks" :min="1" :max="10" class="sci-fi-number" />
            </div>
            <div class="form-group">
              <div class="fg-label">自动保存间隔 (秒)</div>
              <el-input-number v-model="config.autoSave" :min="30" :max="300" :step="30" class="sci-fi-number" />
            </div>
          </div>
        </div>

        <!-- ================ 异常检测 ================ -->
        <div v-if="currentTab === 'anomaly'" class="s-section fade-in">
          <div class="section-title">异常事件检测配置</div>

          <!-- Master Switch -->
          <div class="switch-row" :class="{ 'glow-on': anomaly.enabled }">
            <div class="sw-info">
              <div class="sw-label">启用异常检测引擎</div>
              <div class="sw-desc">开启后系统将实时分析视频流，检测超速、逆行、违停、拥堵等异常事件</div>
            </div>
            <el-switch v-model="anomaly.enabled" active-color="#10b981" inactive-color="#333" @change="onAnomalyToggle" />
          </div>

          <!-- Popup Notify -->
          <div class="switch-row">
            <div class="sw-info">
              <div class="sw-label">事件弹窗提醒</div>
              <div class="sw-desc">检测到异常事件时在页面右上角弹出通知提醒</div>
            </div>
            <el-switch v-model="anomaly.popup_notify" active-color="#0ea5e9" inactive-color="#333" :disabled="!anomaly.enabled" @change="onAnomalyToggle" />
          </div>

          <!-- Detection Type Toggles -->
          <div class="threshold-section" :class="{ disabled: !anomaly.enabled }">
            <div class="ts-header">检测类型开关</div>
            <div class="type-toggles">
              <div class="switch-row compact">
                <div class="sw-info"><div class="sw-label">超速检测</div></div>
                <el-switch v-model="anomaly.detect_speeding" active-color="#ef4444" inactive-color="#333" :disabled="!anomaly.enabled" @change="onAnomalyToggle" />
              </div>
              <div class="switch-row compact">
                <div class="sw-info"><div class="sw-label">逆行检测</div></div>
                <el-switch v-model="anomaly.detect_wrong_way" active-color="#8b5cf6" inactive-color="#333" :disabled="!anomaly.enabled" @change="onAnomalyToggle" />
              </div>
              <div class="switch-row compact">
                <div class="sw-info"><div class="sw-label">违停检测</div></div>
                <el-switch v-model="anomaly.detect_parking" active-color="#f59e0b" inactive-color="#333" :disabled="!anomaly.enabled" @change="onAnomalyToggle" />
              </div>
              <div class="switch-row compact">
                <div class="sw-info"><div class="sw-label">拥堵预警</div></div>
                <el-switch v-model="anomaly.detect_congestion" active-color="#0ea5e9" inactive-color="#333" :disabled="!anomaly.enabled" @change="onAnomalyToggle" />
              </div>
            </div>
          </div>

          <!-- Thresholds -->
          <div class="threshold-section" :class="{ disabled: !anomaly.enabled }">
            <div class="ts-header">检测阈值配置</div>

            <div class="form-row">
              <div class="form-group">
                <div class="fg-label">超速阈值 (km/h)</div>
                <div class="fg-hint">车辆速度超过此值触发超速告警</div>
                <el-input-number
                  v-model="anomaly.speed_limit_kmh"
                  :min="20" :max="200" :step="10"
                  :disabled="!anomaly.enabled || !anomaly.detect_speeding"
                  class="sci-fi-number full-width"
                />
              </div>
              <div class="form-group">
                <div class="fg-label">违停判定时间 (秒)</div>
                <div class="fg-hint">车辆静止超过此时间触发违停告警</div>
                <el-input-number
                  v-model="anomaly.parking_limit"
                  :min="5" :max="300" :step="5"
                  :disabled="!anomaly.enabled || !anomaly.detect_parking"
                  class="sci-fi-number full-width"
                />
              </div>
            </div>

            <div class="form-row">
              <div class="form-group">
                <div class="fg-label">拥堵车辆阈值 (辆)</div>
                <div class="fg-hint">区域内车辆数超过此值且平均速度低时触发拥堵预警</div>
                <el-input-number
                  v-model="anomaly.congestion_threshold"
                  :min="3" :max="50" :step="1"
                  :disabled="!anomaly.enabled || !anomaly.detect_congestion"
                  class="sci-fi-number full-width"
                />
              </div>
              <div class="form-group">
                <div class="fg-label">告警冷却时间 (秒)</div>
                <div class="fg-hint">同一目标同类事件的最小间隔，避免重复告警</div>
                <el-input-number
                  v-model="anomaly.trigger_cooldown"
                  :min="1" :max="60" :step="1"
                  :disabled="!anomaly.enabled"
                  class="sci-fi-number full-width"
                />
              </div>
            </div>
          </div>

          <!-- Status Indicator -->
          <div class="anomaly-status" :class="anomaly.enabled ? 'active' : 'inactive'">
            <span class="as-dot"></span>
            <span class="as-text">{{ anomaly.enabled ? '异常检测引擎运行中' : '异常检测引擎已关闭' }}</span>
          </div>
        </div>

        <!-- ================ 显示与图形 ================ -->
        <div v-if="currentTab === 'display'" class="s-section fade-in">
          <div class="section-title">视觉效果配置</div>

          <div class="switch-row">
            <div class="sw-info">
              <div class="sw-label">高保真渲染模式</div>
              <div class="sw-desc">启用模拟视图的高级光照与阴影计算</div>
            </div>
            <el-switch v-model="config.hiFi" active-color="#0ea5e9" inactive-color="#333" />
          </div>

          <div class="switch-row">
            <div class="sw-info">
              <div class="sw-label">环境粒子特效</div>
              <div class="sw-desc">在背景显示悬浮几何粒子效果</div>
            </div>
            <el-switch v-model="config.particles" active-color="#0ea5e9" inactive-color="#333" />
          </div>

          <div class="form-group" style="margin-top: 24px;">
            <div class="fg-label">界面透明度</div>
            <el-slider v-model="config.opacity" :format-tooltip="(val: number) => val + '%'" class="sci-fi-slider" />
          </div>
        </div>

        <!-- ================ 网络状态 ================ -->
        <div v-if="currentTab === 'network'" class="s-section fade-in">
          <div class="section-title">网络连接诊断</div>

          <div class="status-card" :class="netStatus.ok ? '' : 'error'">
            <div class="sc-icon" :class="netStatus.ok ? 'success' : 'fail'">
              <i class="el-icon-connection"></i>
            </div>
            <div class="sc-info">
              <div class="sc-status" :style="{ color: netStatus.ok ? '#10b981' : '#ef4444' }">
                {{ netStatus.ok ? '后端已连接' : '后端不可达' }}
              </div>
              <div class="sc-detail">{{ netStatus.detail }}</div>
            </div>
            <div class="sc-action" @click="checkNetwork">刷新</div>
          </div>

          <div class="form-group">
            <div class="fg-label">WebSocket 地址</div>
            <el-input v-model="config.wsUrl" class="sci-fi-input" disabled />
          </div>

          <div class="form-group">
            <div class="fg-label">推理服务地址 (2D)</div>
            <el-input :model-value="netStatus.inferenceUrl" class="sci-fi-input" disabled />
          </div>
          <div class="form-group">
            <div class="fg-label">推理服务地址 (3D MonoDINO)</div>
            <el-input :model-value="netStatus.monodinoUrl" class="sci-fi-input" disabled />
          </div>
        </div>

        <!-- ================ 账户管理 ================ -->
        <div v-if="currentTab === 'account'" class="s-section fade-in">
          <div class="section-title">账户管理</div>

          <div class="account-card">
            <div class="ac-avatar">{{ accountInfo.username?.charAt(0)?.toUpperCase() || 'A' }}</div>
            <div class="ac-info">
              <div class="ac-name">{{ accountInfo.username || '未登录' }}</div>
              <div class="ac-role">{{ accountInfo.role === 'admin' ? '系统管理员' : accountInfo.role || '—' }}</div>
            </div>
          </div>

          <div class="section-sub-title">修改密码</div>
          <div class="form-group">
            <div class="fg-label">当前密码</div>
            <el-input v-model="pwdForm.oldPwd" type="password" show-password class="sci-fi-input" placeholder="输入当前密码" />
          </div>
          <div class="form-row">
            <div class="form-group">
              <div class="fg-label">新密码</div>
              <el-input v-model="pwdForm.newPwd" type="password" show-password class="sci-fi-input" placeholder="输入新密码" />
            </div>
            <div class="form-group">
              <div class="fg-label">确认新密码</div>
              <el-input v-model="pwdForm.confirmPwd" type="password" show-password class="sci-fi-input" placeholder="再次输入新密码" />
            </div>
          </div>
          <div class="action-btn save" style="display:inline-block; margin-top: 8px;" @click="changePassword">修改密码</div>
        </div>

        <!-- Bottom Actions (except account tab which has its own) -->
        <div class="settings-actions" v-if="currentTab !== 'account'">
          <div class="action-btn cancel" @click="resetConfig">重置配置</div>
          <div class="action-btn save" :class="{ loading: saving }" @click="saveConfig">
            {{ saving ? '保存中...' : '保存更改' }}
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue';
import axios from 'axios';
import { ElMessage } from 'element-plus';

/* ─── Tab Navigation ─── */
const currentTab = ref('general');
const tabs = [
  { id: 'general',  label: '通用设置',   icon: 'el-icon-setting' },
  { id: 'anomaly',  label: '异常检测',   icon: 'el-icon-warning-outline' },
  { id: 'display',  label: '显示与图形', icon: 'el-icon-monitor' },
  { id: 'network',  label: '网络状态',   icon: 'el-icon-connection' },
  { id: 'account',  label: '账户管理',   icon: 'el-icon-user' },
];

/* ─── General Config (localStorage) ─── */
const defaultConfig = {
  sysName: '全天候交通异常监测系统',
  apiEndpoint: 'api.metaweb.ai/v1',
  maxTasks: 4,
  autoSave: 60,
  hiFi: true,
  particles: true,
  opacity: 90,
  wsUrl: `ws://${location.hostname}:${location.port || '8080'}/ws/settings`,
};
const config = reactive({ ...defaultConfig });

/* ─── Anomaly Detection Config (synced with backend) ─── */
const anomaly = reactive({
  enabled: true,
  popup_notify: true,
  detect_speeding: true,
  detect_wrong_way: false,
  detect_parking: true,
  detect_congestion: true,
  speed_limit_kmh: 80,
  parking_limit: 30,
  congestion_threshold: 12,
  trigger_cooldown: 5,
});
const anomalyLoaded = ref(false);

async function loadAnomalyConfig() {
  try {
    const res = await axios.get('/api/v1/settings/anomaly');
    Object.assign(anomaly, res.data);
    anomalyLoaded.value = true;
  } catch (e) {
    console.warn('[Settings] 加载异常检测配置失败', e);
  }
}

async function saveAnomalyConfig() {
  try {
    const res = await axios.put('/api/v1/settings/anomaly', { ...anomaly });
    Object.assign(anomaly, res.data);
    return true;
  } catch (e: any) {
    console.error('[Settings] 保存异常检测配置失败', e);
    ElMessage.error(e?.response?.data?.detail || '异常检测配置保存失败');
    return false;
  }
}

async function onAnomalyToggle() {
  const ok = await saveAnomalyConfig();
  if (ok) {
    ElMessage.success(anomaly.enabled ? '异常检测已开启' : '异常检测已关闭');
  }
}

/* ─── Network Status ─── */
const netStatus = reactive({
  ok: false,
  detail: '检测中...',
  inferenceUrl: '—',
  monodinoUrl: '—',
});

async function checkNetwork() {
  netStatus.detail = '检测中...';
  try {
    const t0 = performance.now();
    const res = await axios.get('/api/v1/health');
    const latency = Math.round(performance.now() - t0);
    netStatus.ok = true;
    netStatus.detail = `延迟: ${latency}ms`;
    if (res.data) {
      netStatus.inferenceUrl = res.data.inference_url || '—';
      netStatus.monodinoUrl = res.data.monodino_url || '—';
    }
  } catch {
    netStatus.ok = false;
    netStatus.detail = '无法连接后端服务';
  }
}

/* ─── Account ─── */
const accountInfo = reactive({ username: '', role: '' });
const pwdForm = reactive({ oldPwd: '', newPwd: '', confirmPwd: '' });

async function loadAccountInfo() {
  try {
    const token = localStorage.getItem('token');
    if (!token) return;
    const res = await axios.get('/api/v1/auth/me', {
      headers: { Authorization: `Bearer ${token}` },
    });
    accountInfo.username = res.data.username;
    accountInfo.role = res.data.role;
  } catch { /* not logged in */ }
}

async function changePassword() {
  if (!pwdForm.newPwd) return ElMessage.warning('请输入新密码');
  if (pwdForm.newPwd !== pwdForm.confirmPwd) return ElMessage.warning('两次输入的密码不一致');
  if (pwdForm.newPwd.length < 6) return ElMessage.warning('密码长度不能少于 6 位');

  try {
    const token = localStorage.getItem('token');
    await axios.put('/api/v1/auth/password', {
      old_password: pwdForm.oldPwd,
      new_password: pwdForm.newPwd,
    }, {
      headers: { Authorization: `Bearer ${token}` },
    });
    ElMessage.success('密码修改成功');
    pwdForm.oldPwd = '';
    pwdForm.newPwd = '';
    pwdForm.confirmPwd = '';
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '密码修改失败');
  }
}

/* ─── Save / Reset ─── */
const saving = ref(false);

async function saveConfig() {
  saving.value = true;
  try {
    // Save local config
    localStorage.setItem('meta_sys_config', JSON.stringify(config));
    if (config.opacity < 100) {
      document.documentElement.style.setProperty('--app-opacity', (config.opacity / 100).toString());
    }

    // Save anomaly config to backend
    if (currentTab.value === 'anomaly' || anomalyLoaded.value) {
      const ok = await saveAnomalyConfig();
      if (!ok) { saving.value = false; return; }
    }

    ElMessage.success('配置已保存');
  } finally {
    saving.value = false;
  }
}

function resetConfig() {
  if (currentTab.value === 'anomaly') {
    Object.assign(anomaly, {
      enabled: true,
      popup_notify: true,
      detect_speeding: true,
      detect_wrong_way: false,
      detect_parking: true,
      detect_congestion: true,
      speed_limit_kmh: 80,
      parking_limit: 30,
      congestion_threshold: 12,
      trigger_cooldown: 5,
    });
    ElMessage.info('异常检测配置已重置为默认值（点击保存生效）');
    return;
  }
  Object.assign(config, defaultConfig);
  localStorage.removeItem('meta_sys_config');
  ElMessage.info('配置已重置为默认值');
}

/* ─── Init ─── */
onMounted(() => {
  const saved = localStorage.getItem('meta_sys_config');
  if (saved) {
    try { Object.assign(config, JSON.parse(saved)); } catch { /* ignore */ }
  }
  loadAnomalyConfig();
  checkNetwork();
  loadAccountInfo();
});
</script>

<style scoped>
.settings-container {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 0 24px 24px 24px;
}

.page-header {
  height: 80px;
  display: flex;
  align-items: center;
  gap: 20px;
}
.ph-left {
  display: flex;
  align-items: center;
  gap: 16px;
  color: var(--meta-primary);
}
.ph-left i { font-size: 32px; filter: drop-shadow(0 0 8px rgba(14, 165, 233, 0.4)); }
.ph-text h1 { font-size: 1.6rem; margin: 0; color: #fff; letter-spacing: 0.5px; font-weight: 700; }
.ph-text small { color: var(--meta-text-sub); font-size: 0.85rem; letter-spacing: 1px; }
.ph-line {
  flex: 1; height: 1px;
  background: linear-gradient(90deg, var(--meta-primary), transparent);
  opacity: 0.3;
}

.settings-grid {
  flex: 1;
  display: flex;
  gap: 32px;
  overflow: hidden;
}

/* ── Nav ── */
.settings-nav {
  width: 280px;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.s-nav-item {
  height: 52px;
  display: flex;
  align-items: center;
  padding: 0 20px;
  color: var(--meta-text-sub);
  cursor: pointer;
  border-radius: 12px;
  position: relative;
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
  background: transparent;
  border: 1px solid transparent;
}
.s-nav-item:hover { background: rgba(255,255,255,0.03); color: #fff; }
.s-nav-item.active {
  background: rgba(14, 165, 233, 0.1);
  color: #fff; font-weight: 600;
  border: 1px solid rgba(14, 165, 233, 0.3);
  box-shadow: 0 4px 12px rgba(0,0,0,0.1);
}
.s-nav-item i { margin-right: 14px; font-size: 1.1rem; }
.active-indicator {
  position: absolute; left: 0; top: 10px; bottom: 10px;
  width: 4px; border-radius: 0 4px 4px 0;
  background: var(--meta-primary);
  box-shadow: 0 0 8px rgba(14, 165, 233, 0.5);
  display: none;
}
.s-nav-item.active .active-indicator { display: block; }

/* ── Content ── */
.settings-content {
  flex: 1; padding: 40px;
  display: flex; flex-direction: column;
  position: relative; overflow-y: auto;
}
.section-title {
  font-size: 1.25rem; color: #f8fafc;
  border-bottom: 1px solid var(--meta-border);
  padding-bottom: 20px; margin-bottom: 32px;
  font-weight: 700; letter-spacing: 0.5px;
}
.section-sub-title {
  font-size: 1rem; color: #94a3b8;
  margin: 28px 0 16px; font-weight: 600;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(255,255,255,0.06);
}

.form-group { margin-bottom: 24px; }
.form-row { display: flex; gap: 24px; }
.form-row .form-group { flex: 1; }
.fg-label {
  color: var(--meta-text-sub);
  margin-bottom: 10px; font-size: 0.9rem; font-weight: 500;
}
.fg-hint {
  color: #475569; font-size: 0.78rem;
  margin-bottom: 10px; line-height: 1.4;
}

/* ── Switch Row ── */
.switch-row {
  display: flex; align-items: center; justify-content: space-between;
  padding: 24px; background: rgba(255,255,255,0.02);
  border-radius: 12px; margin-bottom: 16px;
  border: 1px solid var(--meta-border);
  transition: all 0.3s;
}
.switch-row.glow-on {
  border-color: rgba(16, 185, 129, 0.35);
  background: rgba(16, 185, 129, 0.06);
  box-shadow: 0 0 20px rgba(16, 185, 129, 0.08);
}
.sw-label { color: #f1f5f9; font-weight: 600; margin-bottom: 4px; }
.sw-desc { color: var(--meta-text-sub); font-size: 0.85rem; }

/* ── Anomaly Thresholds ── */
.threshold-section {
  margin-top: 24px; padding: 24px;
  background: rgba(255,255,255,0.02);
  border: 1px solid var(--meta-border);
  border-radius: 12px;
  transition: opacity 0.3s;
}
.threshold-section.disabled { opacity: 0.45; pointer-events: none; }
.type-toggles { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.switch-row.compact { padding: 14px 18px; margin-bottom: 0; }
.ts-header {
  font-size: 0.9rem; font-weight: 600;
  color: #94a3b8; margin-bottom: 20px;
  text-transform: uppercase; letter-spacing: 0.8px;
}

.anomaly-status {
  display: flex; align-items: center; gap: 10px;
  margin-top: 20px; padding: 12px 16px;
  border-radius: 8px; font-size: 0.85rem; font-weight: 600;
}
.anomaly-status.active {
  background: rgba(16, 185, 129, 0.1);
  border: 1px solid rgba(16, 185, 129, 0.25);
  color: #10b981;
}
.anomaly-status.inactive {
  background: rgba(100, 116, 139, 0.1);
  border: 1px solid rgba(100, 116, 139, 0.25);
  color: #64748b;
}
.as-dot {
  width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0;
}
.anomaly-status.active .as-dot {
  background: #10b981;
  box-shadow: 0 0 8px #10b981;
  animation: pulse-dot 2s infinite;
}
.anomaly-status.inactive .as-dot { background: #475569; }
@keyframes pulse-dot {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.4; }
}

/* ── Status Card (Network) ── */
.status-card {
  display: flex; align-items: center; gap: 20px;
  padding: 24px;
  background: rgba(16, 185, 129, 0.1);
  border: 1px solid rgba(16, 185, 129, 0.3);
  border-radius: 12px; margin-bottom: 32px;
}
.status-card.error {
  background: rgba(239, 68, 68, 0.1);
  border-color: rgba(239, 68, 68, 0.3);
}
.sc-icon {
  width: 52px; height: 52px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  font-size: 24px;
}
.sc-icon.success { background: #10b981; color: #fff; box-shadow: 0 4px 12px rgba(16,185,129,0.3); }
.sc-icon.fail { background: #ef4444; color: #fff; box-shadow: 0 4px 12px rgba(239,68,68,0.3); }
.sc-info { flex: 1; }
.sc-status { font-weight: 700; font-size: 1.2rem; letter-spacing: 0.5px; }
.sc-detail { color: var(--meta-text-sub); margin-top: 4px; font-feature-settings: "tnum"; }
.sc-action {
  padding: 8px 20px; border-radius: 8px;
  border: 1px solid rgba(255,255,255,0.15);
  color: #94a3b8; cursor: pointer; font-size: 0.85rem; font-weight: 600;
  transition: all 0.2s;
}
.sc-action:hover { border-color: var(--meta-primary); color: #fff; }

/* ── Account Card ── */
.account-card {
  display: flex; align-items: center; gap: 20px;
  padding: 24px; margin-bottom: 28px;
  background: rgba(255,255,255,0.02);
  border: 1px solid var(--meta-border);
  border-radius: 12px;
}
.ac-avatar {
  width: 56px; height: 56px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, #0ea5e9, #6366f1);
  color: #fff; font-size: 1.6rem; font-weight: 700;
  box-shadow: 0 4px 12px rgba(14,165,233,0.3);
}
.ac-name { color: #f1f5f9; font-size: 1.15rem; font-weight: 700; }
.ac-role { color: #64748b; font-size: 0.85rem; margin-top: 4px; }

/* ── Actions ── */
.settings-actions {
  margin-top: auto;
  display: flex; justify-content: flex-end;
  gap: 16px; padding-top: 32px;
  border-top: 1px solid var(--meta-border);
}
.action-btn {
  padding: 12px 32px; border-radius: 10px;
  cursor: pointer; font-weight: 600;
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
  letter-spacing: 0.5px;
}
.action-btn.cancel {
  border: 1px solid var(--meta-border);
  color: var(--meta-text-sub);
  background: rgba(255,255,255,0.02);
}
.action-btn.cancel:hover { border-color: rgba(255,255,255,0.3); color: #fff; background: rgba(255,255,255,0.05); }
.action-btn.save {
  background: var(--meta-primary); color: #fff;
  box-shadow: 0 4px 12px rgba(14, 165, 233, 0.25);
}
.action-btn.save:hover {
  background: #38bdf8;
  box-shadow: 0 6px 20px rgba(14, 165, 233, 0.4);
  transform: translateY(-1px);
}
.action-btn.save.loading { opacity: 0.6; pointer-events: none; }

/* ── Anim ── */
.fade-in { animation: fadeIn 0.4s cubic-bezier(0.2, 0.8, 0.2, 1); }
@keyframes fadeIn {
  from { opacity: 0; transform: translateY(10px); }
  to { opacity: 1; transform: translateY(0); }
}

/* ── Element overrides ── */
:deep(.sci-fi-input .el-input__wrapper) {
  background: rgba(15, 23, 42, 0.6);
  box-shadow: 0 0 0 1px var(--meta-border);
  color: #fff; border-radius: 8px; padding: 4px 12px;
}
:deep(.sci-fi-input .el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 1px var(--meta-primary);
  background: rgba(15, 23, 42, 0.8);
}
:deep(.sci-fi-input .el-input__inner) { color: #fff; height: 36px; }

:deep(.sci-fi-number .el-input-number__decrease),
:deep(.sci-fi-number .el-input-number__increase) {
  background: rgba(255,255,255,0.05);
  border-color: rgba(255,255,255,0.1);
  color: #fff; border-radius: 4px;
}
:deep(.sci-fi-number .el-input-number__decrease:hover),
:deep(.sci-fi-number .el-input-number__increase:hover) { color: var(--meta-primary); }
.full-width { width: 100%; }
:deep(.full-width.el-input-number) { width: 100%; }
</style>
