<template>
  <div class="dc-container">
    <div class="dc-header">
       <!-- Title removed as requested -->
       
       <div class="dc-tabs">
          <div class="tab-item" 
               :class="{active: activeTab === 'analysis'}"
               @click="activeTab = 'analysis'">
               <component :is="IconMap.TrendCharts" /> 数据分析
          </div>
          <div class="tab-item" 
               :class="{active: activeTab === 'devices'}"
               @click="activeTab = 'devices'">
               <component :is="IconMap.VideoCamera" /> 设备管理
          </div>
          <div class="tab-item" 
               :class="{active: activeTab === 'events'}"
               @click="activeTab = 'events'">
               <component :is="IconMap.Warning" /> 异常事件
          </div>
       </div>
    </div>

    <!-- Content Area -->
    <div class="dc-content">
       <transition name="fade" mode="out-in">
          <Analysis v-if="activeTab === 'analysis'" />
          <DeviceManager v-else-if="activeTab === 'devices'" />
          <DataManager v-else-if="activeTab === 'events'" />
       </transition>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { useRoute } from 'vue-router';
import * as Icons from '@element-plus/icons-vue';
import Analysis from './Analysis.vue';
import DeviceManager from './DeviceManager.vue';
import DataManager from './DataManager.vue';

const route = useRoute();
const IconMap = Icons as any;
const activeTab = ref('analysis');

onMounted(() => {
    if (route.query.tab && typeof route.query.tab === 'string') {
        const tab = route.query.tab;
        if (['analysis', 'devices', 'events'].includes(tab)) {
            activeTab.value = tab;
        }
    }
});
</script>

<style scoped>
.dc-container {
    height: 100%; display: flex; flex-direction: column; 
    padding: 20px 40px; box-sizing: border-box;
    background: transparent;
    color: #fff;
    overflow: hidden;
}

/* Header Layout */
.dc-header {
    display: flex; align-items: center; /* Left align tabs */
    margin-bottom: 20px; 
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    padding-bottom: 0;
    position: relative;
    height: 50px;
}

/* Cyberpunk Tabs - Minimalist & Compact */
.dc-tabs { 
    display: flex; gap: 40px; 
    height: 100%;
}

.tab-item {
    height: 100%;
    background: transparent;
    border: none;
    color: #94a3b8;
    font-size: 13px; font-weight: 600; letter-spacing: 1px;
    cursor: pointer;
    display: flex; align-items: center; gap: 8px;
    transition: all 0.3s ease;
    position: relative;
    opacity: 0.8;
    padding: 0 4px; /* Minimal padding */
}

/* Icons in tabs */
.tab-item :deep(svg) { width: 14px; height: 14px; transition: all 0.3s; }

.tab-item:hover {
    color: #fff;
    opacity: 1;
}
.tab-item:hover :deep(svg) { color: #00eaff; filter: drop-shadow(0 0 5px #00eaff); }

.tab-item.active {
    color: #00eaff;
    opacity: 1;
    font-weight: 700;
}
.tab-item.active :deep(svg) { color: #00eaff; transform: scale(1.1); }

/* Glowing Active Indicator (Bottom Line) */
.tab-item::after {
    content: ''; position: absolute; bottom: -1px; left: 0; width: 0%; height: 2px;
    background: #00eaff;
    box-shadow: 0 -2px 8px #00eaff;
    transition: width 0.3s ease;
}
.tab-item.active::after { width: 100%; }

.dc-content {
    flex: 1; min-height: 0;
    position: relative;
    /* Optional: glass bg for content area */
    /* background: rgba(0,0,0,0.2); border-radius: 4px; */
}

/* Transitions */
.fade-enter-active, .fade-leave-active { transition: opacity 0.2s ease; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
</style>
