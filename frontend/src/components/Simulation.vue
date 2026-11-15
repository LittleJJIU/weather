<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SceneGeneration from './simulation/SceneGeneration.vue'
import EventReconstruction from './simulation/EventReconstruction.vue'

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
      <button role="tab" :aria-selected="mode === 'generate'" @click="selectMode('generate')">场景生成</button>
      <button role="tab" :aria-selected="mode === 'reconstruction'" @click="selectMode('reconstruction')">真实事件重建</button>
    </nav>
    <div class="factory-content">
      <KeepAlive><SceneGeneration v-if="mode === 'generate'" /></KeepAlive>
      <EventReconstruction v-if="mode === 'reconstruction'" />
    </div>
  </div>
</template>

<style scoped>
.simulation-workspace {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.factory-modes {
  display: flex;
  gap: 6px;
  padding: 12px 20px 0;
  flex-shrink: 0;
}
.factory-modes button {
  padding: 8px 18px;
  color: #8faccc;
  border: 1px solid #284d6c;
  border-radius: 6px 6px 0 0;
  background: #071c30;
  cursor: pointer;
}
.factory-modes button[aria-selected="true"] {
  color: #bceeff;
  border-color: #40aacd;
  background: #123b54;
}
.factory-content {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
</style>
