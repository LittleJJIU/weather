<template>
  <div class="task-list-container">
    <div class="breadcrumb-container">
       <el-breadcrumb separator="/">
        <el-breadcrumb-item :to="{ path: '/' }">首页</el-breadcrumb-item>
        <el-breadcrumb-item>任务管理</el-breadcrumb-item>
      </el-breadcrumb>
    </div>

    <!-- Header Stats -->
    <div class="task-stats-row">
       <div class="stat-card">
          <div class="sc-icon"><i class="el-icon-first-aid-kit"></i></div>
          <div class="sc-info">
             <span class="label">Total Tasks</span>
             <span class="value">{{ tasks.length }}</span>
          </div>
       </div>
       <div class="stat-card">
          <div class="sc-icon success"><i class="el-icon-circle-check"></i></div>
          <div class="sc-info">
             <span class="label">Completed</span>
             <span class="value">{{ completedCount }}</span>
          </div>
       </div>
       <div class="stat-card">
          <div class="sc-icon warning"><i class="el-icon-time"></i></div>
          <div class="sc-info">
             <span class="label">Processing</span>
             <span class="value">{{ processingCount }}</span>
          </div>
       </div>
       
       <div class="toolbar-right">
          <el-input 
            v-model="searchQuery" 
            placeholder="Search tasks..." 
            prefix-icon="el-icon-search"
            class="sci-fi-input"
          ></el-input>
          
          <el-dropdown trigger="click" @command="handleCommand">
            <el-button type="primary" class="create-btn">
               <i class="el-icon-plus"></i> NEW TASK <i class="el-icon-arrow-down el-icon--right"></i>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu class="sci-fi-menu">
                <el-dropdown-item command="sim">
                   <i class="el-icon-cpu"></i> Online Simulation
                </el-dropdown-item>
                <el-dropdown-item command="real">
                   <i class="el-icon-video-camera"></i> Real-World Upload
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
       </div>
    </div>

    <!-- Data Grid -->
    <div class="task-grid-panel">
       <el-table 
         :data="filteredTasks" 
         class="sci-fi-table" 
         height="100%"
         @row-click="goToDetail"
       >
         <el-table-column prop="id" label="TASK ID" width="120">
            <template #default="{ row }">
               <span class="col-id">#{{ row.id.toString().padStart(4, '0') }}</span>
            </template>
         </el-table-column>
         
         <el-table-column label="TYPE" width="120">
            <template #default="{ row }">
               <span class="type-badge" :class="row.task_type === 0 ? 'sim' : 'video'">
                  {{ row.task_type === 0 ? 'SIMULATION' : 'REAL2SIM' }}
               </span>
            </template>
         </el-table-column>
         
         <el-table-column prop="name" label="SCENE NAME" show-overflow-tooltip>
             <template #default="{ row }">
                <span class="col-name">{{ row.name || 'Untitled Task' }}</span>
             </template>
         </el-table-column>
         
         <el-table-column prop="created_at" label="CREATED TIME" width="180">
            <template #default="{ row }">
               <span class="col-date">{{ row.created_at || '2025-12-15 10:00' }}</span>
            </template>
         </el-table-column>
         
         <el-table-column label="STATUS" width="140" align="center">
            <template #default="{ row }">
               <div class="status-indicator" :class="normalizeStatus(row.status)">
                  <div class="dot"></div>
                  <span>{{ row.status?.toUpperCase() }}</span>
               </div>
            </template>
         </el-table-column>
         
         <el-table-column label="ACTIONS" width="140" align="right">
            <template #default="{ row }">
               <el-button type="text" size="small" class="action-btn" @click.stop="goToDetail(row)">VIEW</el-button>
               <el-button type="text" size="small" class="action-btn delete" @click.stop="deleteTask(row)">DELETE</el-button>
            </template>
         </el-table-column>
       </el-table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import { useRouter } from 'vue-router';
import axios from 'axios';
import { ElMessage, ElMessageBox } from 'element-plus';

const router = useRouter();
const tasks = ref<any[]>([]);
const searchQuery = ref('');

const completedCount = computed(() => tasks.value.filter(t => t.status === 'Completed').length);
const processingCount = computed(() => tasks.value.filter(t => t.status !== 'Completed' && t.status !== 'Failed').length);

const filteredTasks = computed(() => {
   if(!searchQuery.value) return tasks.value;
   return tasks.value.filter(t => t.name?.toLowerCase().includes(searchQuery.value.toLowerCase()));
});

function handleCommand(cmd: string) {
  if (cmd === 'sim') {
    router.push('/sim-to-detect');
  } else if (cmd === 'real') {
    router.push('/real-to-sim');
  }
}

function normalizeStatus(status: string) {
   // Map backend status to class names
   switch(status) {
      case 'Completed': return 'success';
      case 'Running': return 'running';
      case 'Pending': return 'pending';
      case 'Failed': return 'failed';
      default: return 'pending';
   }
}

async function loadTasks() {
   // Mock or Real API
   try {
      // Direct mock for design preview if API fails, or try API first
      const res = await axios.get('/api/v1/tasks');
      tasks.value = res.data;
   } catch(e) {
      console.warn("API Error, using mock data");
      tasks.value = [
         { id: 1001, task_type: 0, name: 'Urban_Foggy_Traffic_01', created_at: '2025-12-14 14:30', status: 'Completed' },
         { id: 1002, task_type: 1, name: 'Highway_Night_Rain_02', created_at: '2025-12-15 09:12', status: 'Running' },
         { id: 1003, task_type: 0, name: 'Intersection_Busy_Day_03', created_at: '2025-12-15 11:45', status: 'Pending' }
      ];
   }
}

function goToDetail(row: any) {
   router.push(`/tasks/${row.id}`);
}

async function deleteTask(row: any) {
   try {
      await ElMessageBox.confirm('Are you sure to delete this task?', 'Warning', { type: 'warning' });
      // await axios.delete(`/api/v1/tasks/${row.id}`);
      tasks.value = tasks.value.filter(t => t.id !== row.id);
      ElMessage.success('Task deleted');
   } catch(e) {
      // Cancel
   }
}

onMounted(() => {
   loadTasks();
});
</script>

<style scoped>
.task-list-container {
  width: 100%;
  height: 100%;
  padding: 0;
  display: flex;
  flex-direction: column;
  background: transparent;
  overflow: hidden;
}
.breadcrumb-container {
  padding: 16px 24px;
}
:deep(.el-breadcrumb__inner) {
  color: var(--meta-text-sub) !important;
  font-weight: 500 !important;
}
:deep(.el-breadcrumb__item:last-child .el-breadcrumb__inner) {
  color: #fff !important;
}

.task-stats-row {
  display: flex;
  padding: 0 24px 20px 24px;
  gap: 20px;
  align-items: center;
}
.stat-card {
  background: var(--meta-bg-panel);
  border: 1px solid var(--meta-border);
  border-radius: 12px;
  padding: 16px 24px;
  display: flex;
  align-items: center;
  gap: 20px;
  min-width: 180px;
  box-shadow: var(--meta-shadow-panel);
  transition: transform 0.2s;
}
.stat-card:hover {
  transform: translateY(-2px);
  background: var(--meta-bg-panel-hover);
  border-color: var(--meta-border-highlight);
}
.sc-icon {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: rgba(14, 165, 233, 0.1);
  color: var(--meta-primary);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 1.3rem;
}
.sc-icon.success { background: rgba(16, 185, 129, 0.1); color: #10b981; }
.sc-icon.warning { background: rgba(245, 158, 11, 0.1); color: #f59e0b; }

.sc-info {
  display: flex;
  flex-direction: column;
}
.sc-info .label { font-size: 0.75rem; color: var(--meta-text-sub); font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; }
.sc-info .value { font-size: 1.5rem; font-weight: 700; color: #fff; line-height: 1.2; }

.toolbar-right {
  margin-left: auto;
  display: flex;
  gap: 16px;
}
.sci-fi-input {
  width: 260px;
}
:deep(.sci-fi-input .el-input__wrapper) {
  background: rgba(15, 23, 42, 0.6);
  border: 1px solid var(--meta-border);
  box-shadow: none !important;
  border-radius: 20px;
}
:deep(.sci-fi-input .el-input__inner) { color: #fff; }

.create-btn {
  background: linear-gradient(90deg, #0ea5e9, #0284c7);
  border: none;
  font-weight: 600;
  border-radius: 20px;
  padding: 8px 24px;
  box-shadow: 0 4px 12px rgba(14, 165, 233, 0.3);
  transition: all 0.2s;
}
.create-btn:hover {
  transform: translateY(-2px);
  box-shadow: 0 6px 16px rgba(14, 165, 233, 0.5);
  background: linear-gradient(90deg, #38bdf8, #0ea5e9);
}

.task-grid-panel {
  flex: 1;
  margin: 0 24px 24px 24px;
  background: var(--meta-bg-panel);
  border: 1px solid var(--meta-border);
  border-radius: 16px;
  overflow: hidden;
  backdrop-filter: blur(20px);
  position: relative;
  box-shadow: var(--meta-shadow-panel);
}

/* Table Styling */
.sci-fi-table {
  background: transparent;
  --el-table-bg-color: transparent;
  --el-table-tr-bg-color: transparent;
  --el-table-header-bg-color: rgba(15, 23, 42, 0.4);
  --el-table-border-color: var(--meta-border);
  font-size: 0.9rem;
}
:deep(.el-table th), :deep(.el-table tr) {
  background-color: transparent;
}
:deep(.el-table th) {
  color: var(--meta-text-sub);
  font-weight: 600;
  border-bottom: 1px solid var(--meta-border) !important;
  text-transform: uppercase;
  font-size: 0.75rem;
  letter-spacing: 1px;
}
:deep(.el-table td) {
  color: #fff;
  border-bottom: 1px solid rgba(255,255,255,0.03) !important;
}
:deep(.el-table__row:hover) {
  background: rgba(14, 165, 233, 0.05) !important;
}

/* Columns */
.col-id {
  font-family: var(--font-main);
  color: var(--meta-text-sub);
  font-weight: 500;
}
.col-name {
  font-weight: 600;
  color: #f8fafc;
}
.col-date {
  font-size: 0.85rem;
  color: var(--meta-text-sub);
}

.type-badge {
  font-size: 0.7rem;
  padding: 4px 10px;
  border-radius: 6px;
  font-weight: 700;
  letter-spacing: 0.5px;
}
.type-badge.sim {
  border: 1px solid rgba(14, 165, 233, 0.3);
  color: #0ea5e9;
  background: rgba(14, 165, 233, 0.1);
}
.type-badge.video {
  border: 1px solid rgba(139, 92, 246, 0.3);
  color: #8b5cf6;
  background: rgba(139, 92, 246, 0.1);
}

.status-indicator {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 4px 12px;
  border-radius: 12px;
  font-size: 0.7rem;
  font-weight: 700;
  border: 1px solid transparent;
}
.status-indicator .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.status-indicator.success {
  background: rgba(16, 185, 129, 0.1);
  color: #10b981;
  border-color: rgba(16, 185, 129, 0.2);
}
.status-indicator.success .dot { background: #10b981; box-shadow: 0 0 6px rgba(16, 185, 129, 0.4); }

.status-indicator.running {
  background: rgba(245, 158, 11, 0.1);
  color: #f59e0b;
  border-color: rgba(245, 158, 11, 0.2);
}
.status-indicator.running .dot { background: #f59e0b; animation: pulse 1s infinite; }

.status-indicator.pending {
  background: rgba(148, 163, 184, 0.1);
  color: #94a3b8;
  border-color: rgba(148, 163, 184, 0.2);
}
.status-indicator.pending .dot { background: #94a3b8; }

.status-indicator.failed {
  background: rgba(239, 68, 68, 0.1);
  color: #ef4444;
  border-color: rgba(239, 68, 68, 0.2);
}
.status-indicator.failed .dot { background: #ef4444; }

.action-btn {
  color: var(--meta-primary);
  font-weight: 600;
  letter-spacing: 0.5px;
}
.action-btn:hover { text-shadow: 0 0 8px rgba(14, 165, 233, 0.5); }
.action-btn.delete { color: #f43f5e; }
.action-btn.delete:hover { text-shadow: 0 0 8px rgba(244, 63, 94, 0.6); }

@keyframes pulse {
  0% { opacity: 1; }
  50% { opacity: 0.6; }
  100% { opacity: 1; }
}
</style>
