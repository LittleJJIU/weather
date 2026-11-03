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
              <div class="sw-desc">检测超速、逆行、违规变道、违规停车四类违规；拥堵作为独立交通状态预警</div>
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
                <div class="sw-info">
                  <div class="sw-label">违规变道检测</div>
                  <div class="sw-desc">需要摄像头车道边界配置后启用</div>
                </div>
                <el-switch v-model="anomaly.detect_lane_change" active-color="#f59e0b" inactive-color="#333" disabled />
              </div>
              <div class="switch-row compact">
                <div class="sw-info"><div class="sw-label">违停检测</div></div>
                <el-switch v-model="anomaly.detect_parking" active-color="#f59e0b" inactive-color="#333" :disabled="!anomaly.enabled" @change="onAnomalyToggle" />
              </div>
              <div class="switch-row compact">
                <div class="sw-info"><div class="sw-label">拥堵状态预警（非违规）</div></div>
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
                <div class="fg-label">车道画面占用率 (%)</div>
                <div class="fg-hint">车辆框覆盖车道区域的比例，按各车道分别计算；需同时满足低速与持续时间</div>
                <el-input-number
                  v-model="anomaly.congestion_occupancy_percent"
                  :min="5" :max="95" :step="5"
                  :disabled="!anomaly.enabled || !anomaly.detect_congestion"
                  class="sci-fi-number full-width"
                />
              </div>
              <div class="form-group">
                <div class="fg-label">告警冷却时间 (秒)</div>
                <div class="fg-hint">同一目标同类事件的最小间隔，可设至 86400 秒（24小时）；持续同一事件仅记录一次</div>
                <el-input-number
                  v-model="anomaly.trigger_cooldown"
                  :min="1" :max="86400" :step="1"
                  :disabled="!anomaly.enabled"
                  class="sci-fi-number full-width"
                />
              </div>
            </div>
            <div class="form-row">
              <div class="form-group">
                <div class="fg-label">低速车辆比例 (%)</div>
                <div class="fg-hint">有效轨迹中低速车辆所占比例，短暂出现的新目标不直接视作静止</div>
                <el-input-number v-model="anomaly.congestion_slow_ratio_percent" :min="10" :max="100" :step="5"
                  :disabled="!anomaly.enabled || !anomaly.detect_congestion" class="sci-fi-number full-width" />
              </div>
              <div class="form-group">
                <div class="fg-label">低速相对位移阈值 (框高/秒)</div>
                <div class="fg-hint">每秒位移相对目标框高度的比例；数值越大，越多车辆被视为低速，不代表 km/h</div>
                <el-input-number v-model="anomaly.congestion_motion_threshold" :min="0.01" :max="2" :step="0.05" :precision="2"
                  :disabled="!anomaly.enabled || !anomaly.detect_congestion" class="sci-fi-number full-width" />
              </div>
            </div>
            <div class="form-row">
              <div class="form-group">
                <div class="fg-label">普通路段拥堵持续时间 (秒)</div>
                <div class="fg-hint">连续满足占用率和低速条件后才告警，短暂车多不立即判拥堵</div>
                <el-input-number v-model="anomaly.congestion_confirm_seconds" :min="1" :max="3600" :step="5"
                  :disabled="!anomaly.enabled || !anomaly.detect_congestion" class="sci-fi-number full-width" />
              </div>
              <div class="form-group">
                <div class="fg-label">信号灯路口排队持续时间 (秒)</div>
                <div class="fg-hint">应长于正常红灯排队时长；在摄像头规则编辑器选择监控场景</div>
                <el-input-number v-model="anomaly.congestion_intersection_seconds" :min="1" :max="3600" :step="10"
                  :disabled="!anomaly.enabled || !anomaly.detect_congestion" class="sci-fi-number full-width" />
              </div>
            </div>
            <div class="form-row">
              <div class="form-group">
                <div class="fg-label">拥堵恢复确认时间 (秒)</div>
                <div class="fg-hint">连续恢复后才解除拥堵状态，避免检测结果波动导致频繁切换</div>
                <el-input-number v-model="anomaly.congestion_clear_seconds" :min="1" :max="300" :step="5"
                  :disabled="!anomaly.enabled || !anomaly.detect_congestion" class="sci-fi-number full-width" />
              </div>
            </div>
          </div>

          <!-- Event evidence video -->
          <div class="threshold-section" :class="{ disabled: !anomaly.enabled }">
            <div class="ts-header">事件证据录像</div>
            <div class="fg-hint">拥堵预警保存无检测框的画面片段；车辆违规证据保留违规目标标注。</div>
            <div class="form-row">
              <div class="form-group">
                <div class="fg-label">事件发生前录像 (秒)</div>
                <div class="fg-hint">使用内存环形缓冲保留事件触发前的画面</div>
                <el-input-number
                  v-model="anomaly.event_clip_pre_seconds"
                  :min="0" :max="30" :step="1"
                  :disabled="!anomaly.enabled"
                  class="sci-fi-number full-width"
                />
              </div>
              <div class="form-group">
                <div class="fg-label">事件发生后录像 (秒)</div>
                <div class="fg-hint">事件触发后继续保存的画面时长</div>
                <el-input-number
                  v-model="anomaly.event_clip_post_seconds"
                  :min="1" :max="120" :step="1"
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

        <!-- ================ 2D 检测设置 ================ -->
        <div v-if="currentTab === 'detection'" class="s-section fade-in">
          <div class="section-title">2D 检测类别与显示</div>

          <div class="detection-toolbar">
            <div class="form-group scope-picker">
              <div class="fg-label">配置作用范围</div>
              <el-select v-model="detectionScope" class="sci-fi-select" placeholder="选择配置范围">
                <el-option label="全局默认配置" value="global" />
                <el-option
                  v-for="device in detectionDevices"
                  :key="device.id"
                  :label="`摄像头：${device.name}`"
                  :value="String(device.id)"
                />
              </el-select>
            </div>
            <div v-if="detectionScope !== 'global'" class="override-switch">
              <div>
                <div class="sw-label">摄像头独立配置</div>
                <div class="sw-desc">关闭时自动继承全局设置</div>
              </div>
              <el-switch v-model="deviceOverrideEnabled" />
            </div>
          </div>

          <div class="detection-concepts">
            <div><strong>画面显示</strong><span>仅控制检测框渲染，不影响统计。</span></div>
            <div><strong>参与统计</strong><span>参与车流、速度、拥堵和异常规则。</span></div>
            <div><strong>模型推理</strong><span>限制YOLO输出类别，减少无关候选与后处理。</span></div>
          </div>

          <div class="preset-actions">
            <el-button size="small" @click="applyDetectionPreset('traffic')" :disabled="detectionControlsDisabled">仅显示交通参与者</el-button>
            <el-button size="small" @click="applyDetectionPreset('all')" :disabled="detectionControlsDisabled">显示全部类别</el-button>
            <el-button size="small" @click="applyDetectionPreset('infer_all')" :disabled="detectionControlsDisabled">全部参与推理</el-button>
          </div>

          <div class="render-options" :class="{ disabled: detectionControlsDisabled }">
            <el-checkbox v-model="currentDetectionProfile.show_labels" :disabled="detectionControlsDisabled">显示类别标签</el-checkbox>
            <el-checkbox v-model="currentDetectionProfile.show_confidence" :disabled="detectionControlsDisabled">显示置信度</el-checkbox>
            <el-checkbox v-model="currentDetectionProfile.show_track_id" :disabled="detectionControlsDisabled">显示轨迹 ID</el-checkbox>
          </div>

          <div class="class-settings" :class="{ disabled: detectionControlsDisabled }">
            <div class="class-row class-head">
              <span>模型类别</span><span>画面显示</span><span>参与统计</span><span>模型推理</span><span>最低置信度</span><span>框颜色</span>
            </div>
            <div v-for="item in detectionCatalog" :key="item.id" class="class-row">
              <div class="class-name"><small>#{{ item.id }}</small>{{ item.display_name }}</div>
              <el-checkbox
                :model-value="currentDetectionProfile.visible_classes.includes(item.name)"
                :disabled="detectionControlsDisabled"
                @change="toggleDetectionClass('visible_classes', item.name, $event)"
              />
              <el-checkbox
                :model-value="currentDetectionProfile.analytics_classes.includes(item.name)"
                :disabled="detectionControlsDisabled"
                @change="toggleDetectionClass('analytics_classes', item.name, $event)"
              />
              <el-checkbox
                :model-value="currentDetectionProfile.inference_classes.includes(item.name)"
                :disabled="detectionControlsDisabled"
                @change="toggleDetectionClass('inference_classes', item.name, $event)"
              />
              <el-input-number
                v-model="currentDetectionProfile.class_thresholds[item.name]"
                :min="0" :max="1" :step="0.05" :precision="2"
                :disabled="detectionControlsDisabled || !currentDetectionProfile.inference_classes.includes(item.name)"
                size="small"
              />
              <input
                v-model="currentDetectionProfile.class_colors[item.name]"
                type="color"
                class="class-color"
                :disabled="detectionControlsDisabled"
                :aria-label="`${item.display_name} 检测框颜色`"
              />
            </div>
          </div>
        </div>

        <div v-if="currentTab === 'scheduling'" class="s-section fade-in">
          <div class="section-title">多摄像头自动调度</div>
          <div class="switch-row">
            <div class="sw-info">
              <div class="sw-label">自动估算处理能力</div>
              <div class="sw-desc">根据实际检测耗时分配每秒处理帧数，无需填写显存或总 FPS。预览和录像继续独立运行。</div>
            </div>
            <el-switch v-model="scheduling.automatic" :disabled="!schedulingLoaded" />
          </div>
          <div class="form-row">
            <div class="form-group">
              <el-checkbox v-model="schedulingLimitEnabled" :disabled="!scheduling.automatic || !schedulingLoaded">限制总检测 FPS</el-checkbox>
              <div class="fg-hint">所有二维摄像头合计的处理上限；不是显存大小。</div>
              <el-input-number v-model="scheduling.total_fps_limit" :min="0.25" :max="120" :step="1"
                :disabled="!schedulingLoaded || (scheduling.automatic && !schedulingLimitEnabled)" class="sci-fi-number full-width" />
            </div>
            <div class="form-group">
              <div class="fg-label">结果有效时长 (秒)</div>
              <div class="fg-hint">过期结果不用于统计与告警。</div>
              <el-input-number v-model="scheduling.max_frame_age_seconds" :min="0.5" :max="10" :step="0.5"
                :disabled="!schedulingLoaded" class="sci-fi-number full-width" />
            </div>
          </div>
          <div class="form-row">
            <div class="form-group">
              <div class="fg-label">默认基准检测 FPS</div>
              <el-input-number v-model="scheduling.min_fps" :min="0.25" :max="30" :step="0.25" :disabled="!schedulingLoaded" class="sci-fi-number full-width" />
            </div>
            <div class="form-group">
              <div class="fg-label">默认单路检测上限</div>
              <el-checkbox v-model="schedulingSourceRate" :disabled="!schedulingLoaded">自动跟随视频帧率</el-checkbox>
              <el-input-number v-if="!schedulingSourceRate" v-model="scheduling.target_fps" :min="0.25" :max="60" :step="0.25" :disabled="!schedulingLoaded" class="sci-fi-number full-width" />
              <div v-else class="fg-hint">按视频帧率和实际可用处理能力分配。</div>
            </div>
          </div>
          <div class="fg-hint">基准频率是分配目标。算力不足时会标记降级，计数、逆行等任务的采样频率仍需结合现场视频校准。</div>
          <div class="threshold-section">
            <div class="ts-header">摄像头独立策略</div>
            <el-select v-model="schedulingDeviceId" placeholder="选择摄像头" class="sci-fi-select">
              <el-option v-for="device in detectionDevices" :key="device.id" :value="String(device.id)" :label="device.name" />
            </el-select>
            <el-checkbox v-model="schedulingOverrideEnabled" :disabled="!schedulingDeviceId || !schedulingLoaded">独立配置（关闭时继承默认值）</el-checkbox>
            <div class="form-row">
              <div class="form-group"><div class="fg-label">基准 FPS</div>
                <el-input-number v-model="schedulingCamera.min_fps" :min="0.25" :max="30" :step="0.25" :disabled="!schedulingOverrideEnabled" class="sci-fi-number full-width" /></div>
              <div class="form-group"><div class="fg-label">检测上限 FPS</div>
                <el-checkbox v-model="schedulingCameraSourceRate" :disabled="!schedulingOverrideEnabled">跟随视频帧率</el-checkbox>
                <el-input-number v-if="!schedulingCameraSourceRate" :key="String(schedulingOverrideEnabled)" v-model="schedulingCamera.target_fps" :min="0.25" :max="60" :step="0.25" :disabled="!schedulingOverrideEnabled" class="sci-fi-number full-width" />
                <div v-else class="fg-hint">使用来源帧率作为检测上限。</div></div>
              <div class="form-group"><div class="fg-label">剩余能力分配权重</div>
                <el-input-number v-model="schedulingCamera.weight" :min="1" :max="5" :disabled="!schedulingOverrideEnabled" class="sci-fi-number full-width" /></div>
            </div>
          </div>
          <div v-if="schedulingError" class="scheduling-error">{{ schedulingError }}</div>
          <div v-if="schedulerStatus" class="threshold-section">
            <div class="ts-header">调度运行状态（每 2 秒刷新）</div>
            <div class="scheduling-summary">
              <span>有效摄像头 {{ schedulerStatus.active_cameras }}</span>
              <span>当前预算 {{ schedulerStatus.effective_total_fps }} FPS</span>
              <span>已分配 {{ schedulerStatus.allocated_total_fps }} FPS</span>
              <span v-if="schedulerStatus.resources?.device">推理设备 {{ schedulerStatus.resources.device }}</span>
              <span>{{ schedulerStatus.capacity_ready ? '已获得耗时样本' : '正在采集耗时样本' }}</span>
              <span v-if="schedulerStatus.retry_after_seconds">服务退避 {{ schedulerStatus.retry_after_seconds }} 秒</span>
            </div>
            <div v-if="schedulerStatus.resources?.available" class="fg-hint">
              <span v-for="gpu in schedulerStatus.resources.gpus" :key="gpu.index">
                GPU {{ gpu.index }}：利用率 {{ gpu.utilization_percent }}%，可用显存 {{ Math.round(gpu.free_mb) }} MB；
              </span>
            </div>
            <div v-else class="fg-hint">驱动指标暂不可用，仍可依据检测耗时自动调度。</div>
            <div class="scheduling-table-wrap">
              <table class="scheduling-table">
                <thead><tr><th>摄像头</th><th>状态</th><th>分配 FPS</th><th>预览 FPS</th><th>检测 FPS</th><th>延迟 ms</th><th>失败 / 过期</th></tr></thead>
                <tbody><tr v-for="camera in schedulerStatus.cameras" :key="camera.camera_id">
                  <td>{{ camera.name }}</td>
                  <td>{{ camera.degraded ? '采样降级' : !camera.active ? '未参与' : schedulingStatusText[camera.status] || camera.status }}</td>
                  <td>{{ camera.target_fps }}</td><td>{{ camera.preview_fps ?? '—' }}</td><td>{{ camera.actual_fps }}</td><td>{{ camera.latency_ms }}</td>
                  <td>{{ camera.errors }} / {{ camera.expired_frames }}</td>
                </tr></tbody>
              </table>
            </div>
            <div class="fg-hint">预览为后端生成帧率，检测为成功且未过期的结果帧率，按最近 10 秒统计，启动初期逐步累积。浏览器或网络较慢时仅发送较新的画面。</div>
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
import { computed, ref, reactive, onMounted, onUnmounted, watch } from 'vue';
import request from '../utils/request';
import { ElMessage } from 'element-plus';

/* ─── Tab Navigation ─── */
const currentTab = ref('general');
const tabs = [
  { id: 'general',  label: '通用设置',   icon: 'el-icon-setting' },
  { id: 'anomaly',  label: '异常检测',   icon: 'el-icon-warning-outline' },
  { id: 'detection', label: '2D 检测',    icon: 'el-icon-view' },
  { id: 'scheduling', label: '摄像头调度', icon: 'el-icon-video-camera' },
  { id: 'display',  label: '显示与图形', icon: 'el-icon-monitor' },
  { id: 'network',  label: '网络状态',   icon: 'el-icon-connection' },
  { id: 'account',  label: '账户管理',   icon: 'el-icon-user' },
];

interface CameraSchedulingPolicy { min_fps: number; target_fps: number | undefined; weight: number }
interface SchedulingPolicy extends CameraSchedulingPolicy {
  policy_version: number;
  automatic: boolean;
  total_fps_limit: number | undefined;
  max_frame_age_seconds: number;
  cameras: Record<string, CameraSchedulingPolicy>;
}
const defaultScheduling = (): SchedulingPolicy => ({
  policy_version: 2, automatic: true, total_fps_limit: undefined, min_fps: 2, target_fps: undefined, weight: 1,
  max_frame_age_seconds: 2, cameras: {},
});
const scheduling = reactive<SchedulingPolicy>(defaultScheduling());
const schedulingLoaded = ref(false);
const schedulingLimitEnabled = ref(false);
const schedulerStatus = ref<any>(null);
const schedulingConfigError = ref('');
const schedulingStatusError = ref('');
const schedulingError = computed(() => schedulingConfigError.value || schedulingStatusError.value);
const schedulingDeviceId = ref('');
const schedulingStatusText: Record<string, string> = {
  ok: '正常', running: '检测中', waiting: '等待', error: '失败', timeout: '超时',
  unavailable: '服务不可用', stale: '数据过期', disabled: '未启用',
};
const schedulingOverrideEnabled = computed({
  get: () => Boolean(schedulingDeviceId.value && scheduling.cameras[schedulingDeviceId.value]),
  set: (enabled: boolean) => {
    if (!schedulingDeviceId.value) return;
    if (enabled) scheduling.cameras[schedulingDeviceId.value] = {
      min_fps: scheduling.min_fps, target_fps: scheduling.target_fps, weight: 1,
    };
    else delete scheduling.cameras[schedulingDeviceId.value];
  },
});
const schedulingCamera = computed(() => scheduling.cameras[schedulingDeviceId.value] || scheduling);
const schedulingSourceRate = computed({
  get: () => scheduling.target_fps == null,
  set: (enabled: boolean) => { scheduling.target_fps = enabled ? undefined : Math.max(8, scheduling.min_fps); },
});
const schedulingCameraSourceRate = computed({
  get: () => schedulingCamera.value.target_fps == null,
  set: (enabled: boolean) => {
    if (schedulingOverrideEnabled.value) schedulingCamera.value.target_fps = enabled ? undefined : Math.max(8, schedulingCamera.value.min_fps);
  },
});
watch(() => scheduling.automatic, automatic => {
  if (!automatic) {
    schedulingLimitEnabled.value = true;
    scheduling.total_fps_limit ??= 12;
  }
});
watch(schedulingLimitEnabled, enabled => {
  if (enabled && scheduling.total_fps_limit == null) scheduling.total_fps_limit = 12;
});
let schedulingTimer: ReturnType<typeof setInterval> | undefined;
let schedulingDisposed = false;
let schedulingStatusLoading = false;
function stopSchedulingPolling() {
  if (schedulingTimer) { clearInterval(schedulingTimer); schedulingTimer = undefined; }
}
function schedulingFailure(error: any, target: '配置' | '状态') {
  const status = error?.response?.status;
  if (status === 401 || status === 403 || error?.code === 'ERR_CANCELED') {
    stopSchedulingPolling();
    schedulingLoaded.value = false;
    schedulerStatus.value = null;
  }
  if (status === 401 || error?.code === 'ERR_CANCELED') return '登录已失效，请重新登录后查看摄像头调度。';
  if (status === 403) return '摄像头调度需要管理员权限，请使用管理员账号。';
  return `无法读取调度${target}，请检查后端连接。`;
}
async function refreshSchedulingStatus() {
  if (schedulingStatusLoading || schedulingDisposed) return;
  schedulingStatusLoading = true;
  try {
    const response = await request.get<any, any>('/api/v1/settings/scheduling/status');
    if (!schedulingDisposed) { schedulerStatus.value = response; schedulingStatusError.value = ''; }
  } catch (error: any) {
    if (!schedulingDisposed) schedulingStatusError.value = schedulingFailure(error, '状态');
  } finally { schedulingStatusLoading = false; }
}
async function loadScheduling() {
  try {
    const response = await request.get<any, any>('/api/v1/settings/scheduling');
    if (schedulingDisposed) return;
    Object.assign(scheduling, response, {
      total_fps_limit: response.total_fps_limit ?? undefined,
      target_fps: response.target_fps ?? undefined,
      cameras: Object.fromEntries(Object.entries(response.cameras || {}).map(([id, value]: [string, any]) =>
        [id, { ...value, target_fps: value.target_fps ?? undefined }])),
    });
    schedulingLimitEnabled.value = response.total_fps_limit != null;
    schedulingLoaded.value = true;
    schedulingConfigError.value = '';
  } catch (error: any) { if (!schedulingDisposed) schedulingConfigError.value = schedulingFailure(error, '配置'); }
}
async function saveScheduling() {
  if (!schedulingLoaded.value) { ElMessage.error('请先成功加载调度配置'); return false; }
  try {
    await request.put<any, any>('/api/v1/settings/scheduling', {
      ...scheduling,
      total_fps_limit: schedulingLimitEnabled.value ? scheduling.total_fps_limit ?? null : null,
    });
    await refreshSchedulingStatus();
    return true;
  } catch (error: any) {
    if (error?.response?.status === 401 || error?.response?.status === 403) {
      schedulingConfigError.value = schedulingFailure(error, '配置');
    }
    const detail = error?.response?.data?.detail;
    ElMessage.error(typeof detail === 'string' ? detail : '请检查基准频率、目标频率和总上限，配置未保存');
    return false;
  }
}
watch(currentTab, tab => {
  stopSchedulingPolling();
  if (tab === 'scheduling') {
    if (!schedulingLoaded.value) void loadScheduling();
    void refreshSchedulingStatus();
    schedulingTimer = setInterval(refreshSchedulingStatus, 2000);
  }
});
onUnmounted(() => {
  schedulingDisposed = true;
  stopSchedulingPolling();
});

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
const defaultAnomaly = {
  enabled: true,
  popup_notify: true,
  detect_speeding: true,
  detect_wrong_way: false,
  detect_lane_change: false,
  detect_parking: true,
  detect_congestion: true,
  speed_limit_kmh: 80,
  parking_limit: 30,
  congestion_occupancy_percent: 30,
  congestion_slow_ratio_percent: 70,
  congestion_motion_threshold: 0.15,
  congestion_confirm_seconds: 30,
  congestion_intersection_seconds: 180,
  congestion_clear_seconds: 10,
  trigger_cooldown: 5,
  event_clip_pre_seconds: 5,
  event_clip_post_seconds: 5,
};
const anomaly = reactive({ ...defaultAnomaly });
const anomalyLoaded = ref(false);

async function loadAnomalyConfig() {
  try {
    const res = await request.get<any, any>('/api/v1/settings/anomaly');
    Object.assign(anomaly, res);
    anomalyLoaded.value = true;
  } catch (e) {
    console.warn('[Settings] 加载异常检测配置失败', e);
  }
}

async function saveAnomalyConfig() {
  try {
    const res = await request.put<any, any>('/api/v1/settings/anomaly', { ...anomaly });
    Object.assign(anomaly, res);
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

/* ─── 2D Detection Config (model-driven, synced with backend) ─── */
interface DetectionClassMeta {
  id: number;
  name: string;
  display_name: string;
}

interface DetectionProfile {
  visible_classes: string[];
  analytics_classes: string[];
  inference_classes: string[];
  class_thresholds: Record<string, number>;
  class_colors: Record<string, string>;
  show_labels: boolean;
  show_confidence: boolean;
  show_track_id: boolean;
}

const emptyDetectionProfile = (): DetectionProfile => ({
  visible_classes: [], analytics_classes: [], inference_classes: [],
  class_thresholds: {}, class_colors: {},
  show_labels: true, show_confidence: true, show_track_id: false,
});
const cloneProfile = (profile: DetectionProfile): DetectionProfile =>
  JSON.parse(JSON.stringify(profile));

const detectionCatalog = ref<DetectionClassMeta[]>([]);
const defaultDetectionProfile = ref<DetectionProfile>(emptyDetectionProfile());
const globalDetectionProfile = ref<DetectionProfile>(emptyDetectionProfile());
const deviceOverrides = ref<Record<string, DetectionProfile>>({});
const detectionDevices = ref<any[]>([]);
const detectionScope = ref('global');
const detectionLoaded = ref(false);

const currentDetectionProfile = computed<DetectionProfile>(() => {
  if (detectionScope.value === 'global') return globalDetectionProfile.value;
  return deviceOverrides.value[detectionScope.value] || globalDetectionProfile.value;
});

const deviceOverrideEnabled = computed({
  get: () => detectionScope.value !== 'global' && Boolean(deviceOverrides.value[detectionScope.value]),
  set: (enabled: boolean) => {
    if (detectionScope.value === 'global') return;
    if (enabled) {
      deviceOverrides.value[detectionScope.value] = cloneProfile(globalDetectionProfile.value);
    } else {
      delete deviceOverrides.value[detectionScope.value];
    }
  },
});

const detectionControlsDisabled = computed(
  () => detectionScope.value !== 'global' && !deviceOverrideEnabled.value,
);

async function loadDetectionConfig() {
  try {
    const [settingsRes, devicesRes] = await Promise.all([
      request.get<any, any>('/api/v1/settings/detection'),
      request.get<any, any>('/api/v1/devices/'),
    ]);
    detectionCatalog.value = settingsRes.catalog || [];
    defaultDetectionProfile.value = cloneProfile(settingsRes.default_profile);
    globalDetectionProfile.value = cloneProfile(settingsRes.global_profile);
    deviceOverrides.value = Object.fromEntries(
      Object.entries(settingsRes.device_overrides || {}).map(
        ([key, value]) => [key, cloneProfile(value as DetectionProfile)],
      ),
    );
    detectionDevices.value = devicesRes || [];
    detectionLoaded.value = true;
  } catch (e) {
    console.error('[Settings] 加载2D检测配置失败', e);
    ElMessage.error('无法加载2D检测类别配置');
  }
}

async function saveDetectionConfig() {
  try {
    const res = await request.put<any, any>('/api/v1/settings/detection', {
      global_profile: globalDetectionProfile.value,
      device_overrides: deviceOverrides.value,
    });
    globalDetectionProfile.value = cloneProfile(res.global_profile);
    deviceOverrides.value = Object.fromEntries(
      Object.entries(res.device_overrides || {}).map(
        ([key, value]) => [key, cloneProfile(value as DetectionProfile)],
      ),
    );
    return true;
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '2D检测配置保存失败');
    return false;
  }
}

function toggleDetectionClass(
  field: 'visible_classes' | 'analytics_classes' | 'inference_classes',
  className: string,
  enabled: unknown,
) {
  const values = currentDetectionProfile.value[field];
  const index = values.indexOf(className);
  if (enabled && index === -1) values.push(className);
  if (!enabled && index !== -1) values.splice(index, 1);
}

function applyDetectionPreset(preset: 'traffic' | 'all' | 'infer_all') {
  const profile = currentDetectionProfile.value;
  if (preset === 'traffic') profile.visible_classes = [...profile.analytics_classes];
  if (preset === 'all') profile.visible_classes = detectionCatalog.value.map(item => item.name);
  if (preset === 'infer_all') profile.inference_classes = detectionCatalog.value.map(item => item.name);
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
    const res = await request.get<any, any>('/api/v1/health');
    const latency = Math.round(performance.now() - t0);
    netStatus.ok = true;
    netStatus.detail = `延迟: ${latency}ms`;
    if (res) {
      netStatus.inferenceUrl = res.inference_url || '—';
      netStatus.monodinoUrl = res.monodino_url || '—';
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
    const res = await request.get<any, any>('/api/v1/auth/me');
    accountInfo.username = res.username;
    accountInfo.role = res.role;
  } catch { /* not logged in */ }
}

async function changePassword() {
  if (!pwdForm.newPwd) return ElMessage.warning('请输入新密码');
  if (pwdForm.newPwd !== pwdForm.confirmPwd) return ElMessage.warning('两次输入的密码不一致');
  if (pwdForm.newPwd.length < 6) return ElMessage.warning('密码长度不能少于 6 位');

  try {
    await request.put<any, any>('/api/v1/auth/password', {
      old_password: pwdForm.oldPwd,
      new_password: pwdForm.newPwd,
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
    if (currentTab.value === 'scheduling') {
      if (await saveScheduling()) ElMessage.success('调度配置已保存，即时生效');
      return;
    }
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

    if (currentTab.value === 'detection' && detectionLoaded.value) {
      const ok = await saveDetectionConfig();
      if (!ok) { saving.value = false; return; }
    }

    ElMessage.success('配置已保存');
  } finally {
    saving.value = false;
  }
}

function resetConfig() {
  if (currentTab.value === 'scheduling') {
    if (!schedulingLoaded.value) return;
    Object.assign(scheduling, defaultScheduling());
    schedulingLimitEnabled.value = false;
    ElMessage.info('已恢复自动调度默认值，点击保存生效');
    return;
  }
  if (currentTab.value === 'detection') {
    if (detectionScope.value === 'global') {
      globalDetectionProfile.value = cloneProfile(defaultDetectionProfile.value);
    } else {
      delete deviceOverrides.value[detectionScope.value];
    }
    ElMessage.info('2D检测配置已重置（点击保存生效）');
    return;
  }
  if (currentTab.value === 'anomaly') {
    Object.assign(anomaly, defaultAnomaly);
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
  loadDetectionConfig();
  checkNetwork();
  loadAccountInfo();
});
</script>

<style scoped>
.scheduling-summary { display: flex; flex-wrap: wrap; gap: 12px 22px; color: #cbd5e1; margin-bottom: 14px; }
.scheduling-error { color: #fbbf24; margin: 16px 0; }
.scheduling-table-wrap { overflow-x: auto; }
.scheduling-table { width: 100%; border-collapse: collapse; color: #cbd5e1; margin: 12px 0; font-size: .85rem; }
.scheduling-table th, .scheduling-table td { padding: 10px; border-bottom: 1px solid #334155; text-align: left; white-space: nowrap; }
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

/* ── 2D Detection Settings ── */
.detection-toolbar {
  display: flex; align-items: flex-end; gap: 24px;
  padding: 20px; margin-bottom: 18px;
  background: rgba(255,255,255,0.02);
  border: 1px solid var(--meta-border); border-radius: 12px;
}
.scope-picker { flex: 1; margin-bottom: 0; }
.sci-fi-select { width: 100%; }
.override-switch {
  min-width: 250px; display: flex; align-items: center;
  justify-content: space-between; gap: 20px; padding-bottom: 2px;
}
.detection-concepts {
  display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px;
  margin-bottom: 16px;
}
.detection-concepts > div {
  padding: 14px; border-radius: 10px;
  background: rgba(14,165,233,0.05); border: 1px solid rgba(14,165,233,0.16);
}
.detection-concepts strong { display: block; color: #e2e8f0; margin-bottom: 5px; }
.detection-concepts span { color: #64748b; font-size: 0.78rem; line-height: 1.45; }
.preset-actions { display: flex; gap: 8px; margin-bottom: 14px; }
.render-options {
  display: flex; gap: 28px; padding: 14px 18px; margin-bottom: 12px;
  background: rgba(255,255,255,0.02); border: 1px solid var(--meta-border);
  border-radius: 10px;
}
.class-settings {
  border: 1px solid var(--meta-border); border-radius: 12px; overflow: hidden;
}
.class-settings.disabled, .render-options.disabled { opacity: 0.55; }
.class-row {
  display: grid; grid-template-columns: minmax(150px, 1.5fr) repeat(3, 92px) 150px 70px;
  align-items: center; gap: 10px; min-height: 54px; padding: 8px 16px;
  border-bottom: 1px solid rgba(255,255,255,0.055);
}
.class-row:last-child { border-bottom: none; }
.class-row.class-head {
  min-height: 42px; color: #64748b; font-size: 0.76rem; font-weight: 700;
  background: rgba(15,23,42,0.7); text-transform: uppercase;
}
.class-name { color: #e2e8f0; font-weight: 600; }
.class-name small { display: inline-block; min-width: 28px; color: #475569; font-weight: 400; }
.class-color {
  width: 38px; height: 30px; padding: 2px; border-radius: 6px;
  border: 1px solid var(--meta-border); background: #0f172a; cursor: pointer;
}
:deep(.sci-fi-select .el-select__wrapper) {
  background: rgba(15,23,42,0.7); box-shadow: 0 0 0 1px var(--meta-border);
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
