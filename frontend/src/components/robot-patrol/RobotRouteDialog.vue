<template>
  <transition name="route-modal-fade">
    <div class="route-modal-mask" @click.self="$emit('close')">
      <section class="route-modal" role="dialog" aria-modal="true" aria-label="设置巡检路线">
        <header class="route-header">
          <div class="route-title">
            <span class="route-title-icon"><component :is="IconMap.Guide" /></span>
            <div>
              <h2>设置巡检路线</h2>
              <p>{{ robot.name }} · {{ robot.location || '巡检位置待配置' }}</p>
            </div>
          </div>
          <div class="route-header-actions">
            <span class="api-state" :class="{ connected: robotRouteApiEnabled }">
              <i></i>{{ robotRouteApiEnabled ? '路线接口已启用' : '本地草稿模式' }}
            </span>
            <button class="icon-button close-button" type="button" title="关闭" @click="$emit('close')">
              <component :is="IconMap.Close" />
            </button>
          </div>
        </header>

        <div class="route-body">
          <aside class="route-settings">
            <div class="section-label">路线参数</div>

            <label class="field-block">
              <span>路线名称</span>
              <input v-model.trim="route.name" maxlength="40" placeholder="例如：A 区日常巡检" />
            </label>

            <div class="field-block">
              <span>执行模式</span>
              <div class="segmented-control">
                <button type="button" :class="{ active: route.mode === 'once' }" @click="route.mode = 'once'">单次巡检</button>
                <button type="button" :class="{ active: route.mode === 'loop' }" @click="route.mode = 'loop'">循环巡检</button>
              </div>
            </div>

            <div class="field-block">
              <span>行进速度</span>
              <div class="speed-options">
                <button
                  v-for="speed in speedOptions"
                  :key="speed.value"
                  type="button"
                  :class="{ active: route.speed === speed.value }"
                  @click="route.speed = speed.value"
                >
                  <component :is="IconMap[speed.icon]" />
                  {{ speed.label }}
                </button>
              </div>
            </div>

            <div class="route-summary">
              <div><strong>{{ route.waypoints.length }}</strong><span>途经点</span></div>
              <div><strong>{{ totalDwell }}</strong><span>停留秒数</span></div>
              <div><strong>{{ estimatedDistance }}</strong><span>坐标距离</span></div>
            </div>

            <div class="contract-note">
              <component :is="IconMap.Connection" />
              <div>
                <strong>机器狗端接口预留</strong>
                <p>默认仅保存浏览器草稿。机器狗端实现路线契约并开启环境变量后，可直接保存和下发任务。</p>
              </div>
            </div>
          </aside>

          <main class="waypoint-editor">
            <div class="waypoint-toolbar">
              <div>
                <span class="section-label">巡检途经点</span>
                <small>机器狗将按照从上到下的顺序执行</small>
              </div>
              <button class="add-waypoint" type="button" @click="addWaypoint">
                <component :is="IconMap.Plus" /> 添加途经点
              </button>
            </div>

            <div v-if="routeLoading" class="route-state"><span class="loading-ring"></span>正在读取路线</div>
            <div v-else class="waypoint-list">
              <article v-for="(waypoint, index) in route.waypoints" :key="waypoint.id" class="waypoint-card">
                <div class="waypoint-sequence">
                  <span>{{ String(index + 1).padStart(2, '0') }}</span>
                  <i v-if="index < route.waypoints.length - 1"></i>
                </div>

                <div class="waypoint-fields">
                  <div class="waypoint-row main-row">
                    <label>
                      <span>途经点名称</span>
                      <input v-model.trim="waypoint.name" maxlength="30" placeholder="输入位置名称" />
                    </label>
                    <label>
                      <span>巡检动作</span>
                      <select v-model="waypoint.action">
                        <option v-for="action in actionOptions" :key="action.value" :value="action.value">{{ action.label }}</option>
                      </select>
                    </label>
                    <label class="dwell-field">
                      <span>停留（秒）</span>
                      <input v-model.number="waypoint.dwellSeconds" type="number" min="0" max="3600" />
                    </label>
                  </div>
                  <div class="waypoint-row coordinate-row">
                    <label>
                      <span>X 坐标</span>
                      <input v-model.number="waypoint.x" type="number" step="0.1" placeholder="可选" />
                    </label>
                    <label>
                      <span>Y 坐标</span>
                      <input v-model.number="waypoint.y" type="number" step="0.1" placeholder="可选" />
                    </label>
                    <label class="note-field">
                      <span>备注</span>
                      <input v-model.trim="waypoint.note" maxlength="80" placeholder="例如：重点检查墙角裂缝" />
                    </label>
                  </div>
                </div>

                <div class="waypoint-actions">
                  <button type="button" title="上移" :disabled="index === 0" @click="moveWaypoint(index, -1)">
                    <component :is="IconMap.ArrowUp" />
                  </button>
                  <button type="button" title="下移" :disabled="index === route.waypoints.length - 1" @click="moveWaypoint(index, 1)">
                    <component :is="IconMap.ArrowDown" />
                  </button>
                  <button type="button" class="delete-button" title="删除" :disabled="route.waypoints.length <= 1" @click="removeWaypoint(index)">
                    <component :is="IconMap.Delete" />
                  </button>
                </div>
              </article>
            </div>
          </main>
        </div>

        <footer class="route-footer">
          <p v-if="validationError" class="validation-error"><component :is="IconMap.Warning" /> {{ validationError }}</p>
          <p v-else class="save-hint">最近修改：{{ route.updatedAt ? formatUpdatedAt(route.updatedAt) : '尚未保存' }}</p>
          <button class="footer-button secondary" type="button" @click="$emit('close')">取消</button>
          <button class="footer-button save" type="button" :disabled="saving || routeLoading" @click="saveRoute(false)">
            <component :is="IconMap.DocumentChecked" />{{ saving ? '保存中…' : '保存路线' }}
          </button>
          <button
            class="footer-button dispatch"
            type="button"
            :disabled="saving || routeLoading || !robotRouteApiEnabled || robot.status !== 'online'"
            :title="dispatchDisabledReason"
            @click="saveRoute(true)"
          >
            <component :is="IconMap.VideoPlay" /> 下发并开始巡检
          </button>
        </footer>
      </section>
    </div>
  </transition>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import * as Icons from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  dispatchRobotPatrol,
  getRobotPatrolRoute,
  robotRouteApiEnabled,
  saveRobotPatrolRoute,
  type PatrolSpeed,
  type PatrolWaypoint,
  type PatrolWaypointAction,
  type RobotDevice,
  type RobotPatrolRoute,
} from '../../api/robotPatrol'

const props = defineProps<{ robot: RobotDevice }>()
const emit = defineEmits<{
  (event: 'close'): void
  (event: 'saved', route: RobotPatrolRoute): void
  (event: 'dispatched', route: RobotPatrolRoute): void
}>()

const IconMap = Icons as any
const routeLoading = ref(true)
const saving = ref(false)
const validationError = ref('')

const speedOptions: Array<{ value: PatrolSpeed; label: string; icon: string }> = [
  { value: 'slow', label: '低速', icon: 'DArrowLeft' },
  { value: 'normal', label: '标准', icon: 'Right' },
  { value: 'fast', label: '快速', icon: 'DArrowRight' },
]
const actionOptions: Array<{ value: PatrolWaypointAction; label: string }> = [
  { value: 'inspect', label: '常规巡检' },
  { value: 'photo', label: '定点拍照' },
  { value: 'crack-detect', label: '裂缝检测' },
  { value: 'wait', label: '原地等待' },
]

const createWaypoint = (index: number): PatrolWaypoint => ({
  id: `waypoint-${Date.now()}-${index}`,
  name: `巡检点 ${index + 1}`,
  action: 'crack-detect',
  dwellSeconds: 5,
  note: '',
})

const createDefaultRoute = (): RobotPatrolRoute => ({
  robotId: props.robot.id,
  name: `${props.robot.name} 日常巡检路线`,
  mode: 'once',
  speed: 'normal',
  waypoints: [createWaypoint(0), createWaypoint(1)],
})

const route = ref<RobotPatrolRoute>(createDefaultRoute())
const storageKey = computed(() => `robot-patrol-route:${props.robot.id}`)
const totalDwell = computed(() => route.value.waypoints.reduce((sum, item) => sum + Math.max(0, Number(item.dwellSeconds) || 0), 0))
const estimatedDistance = computed(() => {
  let total = 0
  for (let index = 1; index < route.value.waypoints.length; index += 1) {
    const previous = route.value.waypoints[index - 1]
    const current = route.value.waypoints[index]
    if ([previous.x, previous.y, current.x, current.y].every(value => typeof value === 'number')) {
      total += Math.hypot((current.x as number) - (previous.x as number), (current.y as number) - (previous.y as number))
    }
  }
  return total > 0 ? total.toFixed(1) : '—'
})
const dispatchDisabledReason = computed(() => {
  if (!robotRouteApiEnabled) return '机器狗端路线接口尚未启用'
  if (props.robot.status !== 'online') return '机器狗离线，无法下发路线'
  return '保存路线并立即下发巡检任务'
})

const normalizeRoute = (value: RobotPatrolRoute): RobotPatrolRoute => ({
  ...createDefaultRoute(),
  ...value,
  robotId: props.robot.id,
  waypoints: Array.isArray(value.waypoints) && value.waypoints.length
    ? value.waypoints.map((item, index) => ({ ...createWaypoint(index), ...item }))
    : createDefaultRoute().waypoints,
})

const loadRoute = async () => {
  routeLoading.value = true
  try {
    if (robotRouteApiEnabled) {
      const remoteRoute = await getRobotPatrolRoute(props.robot.id)
      if (remoteRoute) route.value = normalizeRoute(remoteRoute)
    } else {
      const localDraft = localStorage.getItem(storageKey.value)
      if (localDraft) route.value = normalizeRoute(JSON.parse(localDraft) as RobotPatrolRoute)
    }
  } catch (error) {
    console.error('[RobotRouteDialog] Failed to load route:', error)
    ElMessage.warning('路线读取失败，已加载默认路线')
  } finally {
    routeLoading.value = false
  }
}

const addWaypoint = () => {
  route.value.waypoints.push(createWaypoint(route.value.waypoints.length))
}

const removeWaypoint = (index: number) => {
  if (route.value.waypoints.length <= 1) return
  route.value.waypoints.splice(index, 1)
}

const moveWaypoint = (index: number, offset: -1 | 1) => {
  const target = index + offset
  if (target < 0 || target >= route.value.waypoints.length) return
  const [waypoint] = route.value.waypoints.splice(index, 1)
  route.value.waypoints.splice(target, 0, waypoint)
}

const validate = () => {
  if (!route.value.name) return '请填写路线名称'
  if (route.value.waypoints.length < 2) return '巡检路线至少需要两个途经点'
  if (route.value.waypoints.some(item => !item.name)) return '请填写所有途经点名称'
  if (route.value.waypoints.some(item => Number(item.dwellSeconds) < 0)) return '停留时间不能小于 0'
  return ''
}

const saveRoute = async (dispatchAfterSave: boolean) => {
  validationError.value = validate()
  if (validationError.value) return

  saving.value = true
  const payload: RobotPatrolRoute = {
    ...route.value,
    waypoints: route.value.waypoints.map(item => ({ ...item })),
    updatedAt: new Date().toISOString(),
  }

  try {
    if (robotRouteApiEnabled) {
      route.value = normalizeRoute(await saveRobotPatrolRoute(props.robot.id, payload))
      if (dispatchAfterSave) {
        const result = await dispatchRobotPatrol(props.robot.id, route.value)
        if (!result.accepted) throw new Error(result.message || '机器狗拒绝了巡检任务')
        emit('dispatched', route.value)
        ElMessage.success(`路线已下发${result.taskId ? `，任务 #${result.taskId}` : ''}`)
      } else {
        ElMessage.success('巡检路线已保存')
      }
    } else {
      route.value = normalizeRoute(payload)
      localStorage.setItem(storageKey.value, JSON.stringify(route.value))
      ElMessage.success('路线草稿已保存在当前浏览器')
    }
    emit('saved', route.value)
    emit('close')
  } catch (error) {
    console.error('[RobotRouteDialog] Failed to save or dispatch route:', error)
    ElMessage.error(error instanceof Error ? error.message : '巡检路线保存失败')
  } finally {
    saving.value = false
  }
}

const formatUpdatedAt = (value: string) => {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

onMounted(loadRoute)
</script>

<style scoped>
.route-modal-mask {
  position: fixed; inset: 0; z-index: 2100; padding: 24px;
  display: flex; align-items: center; justify-content: center;
  background: rgba(1,8,22,.8); backdrop-filter: blur(9px);
}
.route-modal {
  width: 1180px; max-width: 96vw; max-height: 92vh; overflow: hidden;
  display: flex; flex-direction: column; color: #dceefa;
  border: 1px solid rgba(0,234,255,.24); border-radius: 14px;
  background: linear-gradient(145deg,#0b1c34,#06101e);
  box-shadow: 0 0 70px rgba(0,0,0,.78),0 0 30px rgba(0,180,255,.08);
}
.route-header {
  min-height: 68px; padding: 0 22px; flex-shrink: 0;
  display: flex; align-items: center; justify-content: space-between;
  border-bottom: 1px solid rgba(0,234,255,.15);
  background: linear-gradient(90deg,rgba(0,160,255,.13),transparent 55%);
}
.route-title,.route-header-actions { display: flex; align-items: center; gap: 12px; }
.route-title-icon { width: 36px; height: 36px; display: grid; place-items: center; color: #00eaff; border: 1px solid rgba(0,234,255,.3); border-radius: 8px; background: rgba(0,234,255,.08); }
.route-title-icon svg { width: 19px; }
.route-title h2 { margin: 0; color: #f1fbff; font-size: 18px; letter-spacing: 1px; }
.route-title p { margin: 4px 0 0; color: #5685a0; font-size: 11px; }
.api-state { display: flex; align-items: center; gap: 6px; color: #faad14; font-size: 10px; }
.api-state i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; box-shadow: 0 0 6px currentColor; }
.api-state.connected { color: #22c55e; }
.icon-button { width: 30px; height: 30px; display: grid; place-items: center; color: #64859a; cursor: pointer; border: 1px solid rgba(255,255,255,.1); border-radius: 6px; background: rgba(255,255,255,.03); }
.icon-button:hover { color: #fff; border-color: rgba(0,234,255,.5); }.icon-button svg { width: 15px; }
.close-button:hover { color: #ff6b6b; border-color: #ff4d4f; }
.route-body { flex: 1; min-height: 0; display: flex; }
.route-settings { width: 285px; flex-shrink: 0; padding: 18px; overflow-y: auto; border-right: 1px solid rgba(255,255,255,.07); background: rgba(0,15,35,.38); }
.section-label { color: #80dff4; font-size: 11px; font-weight: 700; letter-spacing: 1px; }
.field-block { display: block; margin-top: 17px; }
.field-block > span,.waypoint-row label > span { display: block; margin-bottom: 6px; color: #4f7892; font-size: 10px; font-weight: 600; }
input,select {
  width: 100%; height: 34px; padding: 0 9px; box-sizing: border-box;
  color: #dff8ff; outline: none; border: 1px solid rgba(0,180,255,.2); border-radius: 5px;
  background: rgba(0,28,65,.72); font: 12px 'Microsoft YaHei',sans-serif;
}
input:focus,select:focus { border-color: rgba(0,234,255,.7); box-shadow: 0 0 0 2px rgba(0,234,255,.08); }
select option { color: #dff8ff; background: #0b2546; }
.segmented-control,.speed-options { display: flex; gap: 5px; }
.segmented-control button,.speed-options button {
  flex: 1; height: 32px; display: flex; align-items: center; justify-content: center; gap: 5px;
  color: #628ba2; cursor: pointer; border: 1px solid rgba(0,180,255,.15); border-radius: 4px; background: rgba(0,35,75,.45); font-size: 10px;
}
.segmented-control button.active,.speed-options button.active { color: #e8feff; border-color: rgba(0,234,255,.5); background: rgba(0,180,255,.18); }
.speed-options svg { width: 12px; }
.route-summary { margin-top: 20px; padding: 12px 6px; display: grid; grid-template-columns: repeat(3,1fr); border: 1px solid rgba(0,180,255,.12); border-radius: 7px; background: rgba(0,35,75,.35); }
.route-summary div { display: flex; flex-direction: column; align-items: center; gap: 4px; border-right: 1px solid rgba(255,255,255,.06); }.route-summary div:last-child { border: 0; }
.route-summary strong { color: #00eaff; font: 700 16px Consolas,monospace; }.route-summary span { color: #456d85; font-size: 9px; }
.contract-note { margin-top: 16px; padding: 11px; display: flex; gap: 9px; color: #4e829d; border: 1px solid rgba(250,173,20,.14); border-radius: 6px; background: rgba(250,173,20,.04); }
.contract-note > svg { width: 17px; flex-shrink: 0; color: #faad14; }.contract-note strong { color: #cda94f; font-size: 10px; }.contract-note p { margin: 5px 0 0; font-size: 9px; line-height: 1.6; }
.waypoint-editor { flex: 1; min-width: 0; min-height: 0; padding: 18px 20px; display: flex; flex-direction: column; }
.waypoint-toolbar { margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between; }.waypoint-toolbar small { display: block; margin-top: 4px; color: #3f657c; font-size: 9px; }
.add-waypoint { padding: 7px 11px; display: flex; align-items: center; gap: 5px; color: #00eaff; cursor: pointer; border: 1px solid rgba(0,234,255,.3); border-radius: 5px; background: rgba(0,234,255,.07); font-size: 10px; }.add-waypoint:hover { background: rgba(0,234,255,.14); }.add-waypoint svg { width: 12px; }
.waypoint-list { flex: 1; min-height: 0; overflow-y: auto; padding-right: 5px; }
.waypoint-card { position: relative; min-height: 108px; margin-bottom: 8px; padding: 11px 42px 11px 54px; display: flex; align-items: center; border: 1px solid rgba(0,150,255,.15); border-radius: 7px; background: rgba(0,31,67,.48); }
.waypoint-card:hover { border-color: rgba(0,234,255,.3); background: rgba(0,42,82,.55); }
.waypoint-sequence { position: absolute; top: 0; bottom: 0; left: 0; width: 45px; display: flex; align-items: center; justify-content: center; }
.waypoint-sequence span { z-index: 1; width: 25px; height: 25px; display: grid; place-items: center; color: #00eaff; border: 1px solid rgba(0,234,255,.45); border-radius: 50%; background: #092343; font: 700 9px Consolas,monospace; }
.waypoint-sequence i { position: absolute; top: 66px; bottom: -26px; left: 22px; width: 1px; background: linear-gradient(#00eaff,rgba(0,234,255,.1)); }
.waypoint-fields { width: 100%; }.waypoint-row { display: grid; gap: 8px; }.main-row { grid-template-columns: 1.2fr 1fr 90px; }.coordinate-row { grid-template-columns: 90px 90px 1fr; margin-top: 8px; }
.waypoint-row label > span { margin-bottom: 4px; }.waypoint-row input,.waypoint-row select { height: 30px; font-size: 10px; }
.waypoint-actions { position: absolute; top: 10px; right: 8px; display: flex; flex-direction: column; gap: 4px; }
.waypoint-actions button { width: 25px; height: 25px; display: grid; place-items: center; color: #598199; cursor: pointer; border: 1px solid rgba(255,255,255,.07); border-radius: 4px; background: rgba(255,255,255,.025); }.waypoint-actions button:hover:not(:disabled) { color: #00eaff; border-color: rgba(0,234,255,.35); }.waypoint-actions button:disabled { opacity: .2; cursor: not-allowed; }.waypoint-actions .delete-button:hover:not(:disabled) { color: #ff6b6b; border-color: rgba(255,77,79,.4); }.waypoint-actions svg { width: 12px; }
.route-state { flex: 1; display: flex; align-items: center; justify-content: center; gap: 8px; color: #5e8ca6; font-size: 11px; }
.loading-ring { width: 14px; height: 14px; border: 2px solid rgba(0,234,255,.2); border-top-color: #00eaff; border-radius: 50%; animation: spin .8s linear infinite; }
.route-footer { min-height: 66px; padding: 0 20px; flex-shrink: 0; display: flex; align-items: center; justify-content: flex-end; gap: 9px; border-top: 1px solid rgba(255,255,255,.07); background: rgba(0,9,22,.4); }
.route-footer p { margin: 0 auto 0 0; font-size: 10px; }.save-hint { color: #45677d; }.validation-error { display: flex; align-items: center; gap: 5px; color: #ff8a8a; }.validation-error svg { width: 13px; }
.footer-button { min-width: 92px; height: 34px; padding: 0 13px; display: flex; align-items: center; justify-content: center; gap: 6px; cursor: pointer; border-radius: 5px; font-size: 11px; font-weight: 600; }.footer-button svg { width: 13px; }
.footer-button.secondary { color: #7797aa; border: 1px solid rgba(255,255,255,.1); background: rgba(255,255,255,.03); }.footer-button.save { color: #00eaff; border: 1px solid rgba(0,234,255,.32); background: rgba(0,234,255,.08); }.footer-button.dispatch { color: #071827; border: 1px solid #00eaff; background: linear-gradient(90deg,#00eaff,#4ab6ff); }.footer-button:hover:not(:disabled) { filter: brightness(1.15); box-shadow: 0 0 12px rgba(0,234,255,.14); }.footer-button:disabled { opacity: .35; cursor: not-allowed; }
::-webkit-scrollbar { width: 4px; } ::-webkit-scrollbar-thumb { border-radius: 2px; background: rgba(0,234,255,.2); } ::-webkit-scrollbar-track { background: transparent; }
.route-modal-fade-enter-active,.route-modal-fade-leave-active { transition: opacity .2s ease; }.route-modal-fade-enter-from,.route-modal-fade-leave-to { opacity: 0; }
@keyframes spin { to { transform: rotate(360deg); } }

@media (max-width: 900px) {
  .route-modal-mask { padding: 10px; }.route-body { flex-direction: column; overflow-y: auto; }.route-settings { width: 100%; border-right: 0; border-bottom: 1px solid rgba(255,255,255,.07); }.waypoint-editor { min-height: 420px; }.route-footer { flex-wrap: wrap; padding: 10px; }.route-footer p { width: 100%; }
}
</style>
