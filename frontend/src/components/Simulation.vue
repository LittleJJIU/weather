<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Film, VideoCamera } from '@element-plus/icons-vue'
import SceneGeneration from './simulation/SceneGeneration.vue'
import EventReconstruction from './simulation/EventReconstruction.vue'
import './simulation/simulationTheme.css'

const route = useRoute()
const router = useRouter()
const mode = computed(() => route.query.mode === 'reconstruction' ? 'reconstruction' : 'generate')
function selectMode(selected: 'generate' | 'reconstruction') {
  void router.replace({ path: '/simulation', query: { ...route.query, mode: selected } })
}
</script>

<template>
  <div class="simulation-workspace">
    <nav class="factory-modes" role="tablist" aria-label="仿真工厂模式">
      <button role="tab" :aria-selected="mode === 'generate'" @click="selectMode('generate')"><Film aria-hidden="true" />场景生成</button>
      <button role="tab" :aria-selected="mode === 'reconstruction'" @click="selectMode('reconstruction')"><VideoCamera aria-hidden="true" />事件重建</button>
    </nav>
    <div class="factory-content">
      <KeepAlive><SceneGeneration v-if="mode === 'generate'" /></KeepAlive>
      <EventReconstruction v-if="mode === 'reconstruction'" />
    </div>
  </div>
</template>

<style scoped>
.simulation-workspace {
  color: var(--sf-text);
  background: var(--sf-page);
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.factory-modes {
  display: flex;
  align-items: stretch;
  gap: 28px;
  min-height: 44px;
  margin: 0 26px;
  border-bottom: 1px solid var(--sf-border);
  flex-shrink: 0;
}
.factory-modes button {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 11px 2px;
  color: var(--sf-muted);
  border: 0;
  border-radius: 0;
  background: transparent;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  transition: color .15s;
}
.factory-modes button svg {
  width: 15px;
  height: 15px;
}
.factory-modes button::after {
  content: '';
  position: absolute;
  bottom: -1px;
  left: 0;
  right: 0;
  height: 2px;
  background: transparent;
}
.factory-modes button[aria-selected="true"] {
  color: var(--sf-accent-soft);
  font-weight: 600;
}
.factory-modes button[aria-selected="true"]::after {
  background: var(--sf-accent);
}
.factory-modes button:hover {
  color: var(--sf-text);
}
.factory-modes button:focus-visible {
  outline: 2px solid var(--sf-accent-soft);
  outline-offset: 3px;
}
.factory-content {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
@media (max-width: 1100px) {
  .factory-modes { margin: 0 18px; }
}
@media (max-width: 560px) {
  .factory-modes { margin: 0 12px; gap: 24px; }
}
</style>
