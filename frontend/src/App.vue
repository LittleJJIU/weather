<template>
  <div class="meta-app-bg">
    <!-- Top Tech Header Bar (Premium Wingman) -->
    <div class="meta-top-bar" v-if="!isLoginPage">
       <div class="scan-overlay"></div>
       <div class="scan-line"></div>

       <!-- LEFT WING: Date/Time + First 2 Navs -->
       <div class="nav-wing left">
          <!-- Functional Side Panel: Date & Time -->
          <div class="side-panel left-info">
             <div class="info-group date-group">
                <span class="info-label">DATE</span>
                <span class="info-value">{{ dateStr }}</span>
             </div>
             <div class="info-separator"></div>
             <div class="info-group">
                <span class="info-value time">{{ timeStr }}</span>
             </div>
          </div>

          <!-- Nav Items -->
          <div class="nav-group">
             <router-link v-for="item in leftNavs" :key="item.path" :to="item.path" class="top-nav-btn" :class="{active: isNavActive(item.path)}">
                <component :is="IconMap[item.icon]" class="nav-icon" />
                <span>{{ item.label }}</span>
                <div class="active-bar"></div>
             </router-link>
          </div>
       </div>

       <!-- CENTER: Title Only -->
       <div class="center-title-section">
          <!-- DataV Header Replica -->
          <div class="datav-wrapper">
              <div class="datav-bg"></div>
              <div class="datav-main-border"></div>
              
              <!-- Side Decorations -->
              <div class="datav-decor-lines left"></div>
              <div class="datav-decor-lines right"></div>
              
              <!-- Bottom Center Detail -->
              <div class="datav-center-accent">
                  <div class="accent-block"></div>
                  <div class="accent-light"></div>
              </div>
          </div>
          
          <div class="main-title">全天候交通异常监测系统</div>
       </div>

       <!-- RIGHT WING: Next 2 Navs + System Status -->
       <div class="nav-wing right">
          <!-- Nav Items -->
          <div class="nav-group">
             <router-link v-for="item in rightNavs" :key="item.path" :to="item.path" class="top-nav-btn" :class="{active: isNavActive(item.path)}">
                <component :is="IconMap[item.icon]" class="nav-icon" />
                <span>{{ item.label }}</span>
                <div class="active-bar"></div>
             </router-link>
          </div>

          <!-- Functional Side Panel: Status (Reduced for Symmetry) -->
          <div class="side-panel right-info">
             <!-- Settings Icon Button (Integrated) -->
             <router-link to="/settings" class="settings-btn" title="系统设置" aria-label="系统设置" :class="{active: route.path==='/settings'}">
                <component :is="IconMap.Setting" />
             </router-link>
             <button v-if="auth.isAuthenticated" class="settings-btn" title="退出登录" aria-label="退出登录" @click="handleLogout">
                <component :is="IconMap.SwitchButton" />
             </button>
          </div>
       </div>

    </div>

    <!-- Main Content Area (Full Width) -->
    <div class="meta-main-layout" :class="{ 'full-page': isLoginPage, 'agent-page': isAgentPage }">
       <main class="meta-main">
          <router-view v-slot="{ Component }">
             <transition name="fade" mode="out-in">
                <component :is="Component" />
             </transition>
          </router-view>
       </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus'

import { ref, onMounted, onUnmounted, computed } from 'vue';
import { useRoute } from 'vue-router';
import * as Icons from '@element-plus/icons-vue';
import { useAuthStore } from './store/auth';
const auth = useAuthStore()
const handleLogout = async () => {
  try { await auth.logout() } catch { ElMessage.error('退出未完成，请检查网络后重试。') }
};

const IconMap = Icons as any; 
const route = useRoute();

const isLoginPage = computed(() => route.path === '/login');
const isAgentPage = computed(() => route.path === '/agent' || route.path.startsWith('/agent/'));
const isNavActive = (path: string) => path === '/agent' ? isAgentPage.value : route.path === path;

const navs = [
  { path: '/', label: '智能监控', icon: 'DataAnalysis' },
  { path: '/monitor', label: '智能感知', icon: 'View' },
  { path: '/robot-patrol', label: '机器狗巡检', icon: 'VideoCamera' },
  { path: '/tunnel', label: '隧道防护', icon: 'Lock' },
  { path: '/simulation', label: '仿真工厂', icon: 'Cpu' },
  { path: '/data-center', label: '数据中心', icon: 'Platform' },
  { path: '/agent', label: '智能体', icon: 'ChatDotRound' },
];

const leftNavs = computed(() => navs.slice(0, 3));
const rightNavs = computed(() => navs.slice(3));

const now = new Date();
const timeStr = ref(now.toLocaleTimeString('zh-CN', { hour12: false }));
// YYYY.MM.DD format
const dateStr = ref(now.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).replace(/\//g, '.'));
let timer: any = null;

onMounted(() => {
   timer = setInterval(() => {
      const d = new Date();
      timeStr.value = d.toLocaleTimeString('zh-CN', { hour12: false });
      dateStr.value = d.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).replace(/\//g, '.');
   }, 1000);
});

onUnmounted(() => {
   if(timer) clearInterval(timer);
});
</script>

<style scoped>
/* --- GLOBAL LAYOUT --- */
.meta-app-bg {
  width: 100vw; height: 100vh;
  background: var(--meta-bg-dark);
  background-size: cover;
  background-position: center;
  display: flex; flex-direction: column;
  overflow: hidden;
  font-family: 'Rajdhani', 'Microsoft YaHei', sans-serif;
}

/* --- TOP HEADER (Harmonized Royal Blue) --- */
.meta-top-bar {
  height: 60px; flex-shrink: 0;
  /* Dark Indigo Base to match outer background */
  background: linear-gradient(90deg,
      rgba(0, 40, 120, 0.97) 0%,
      rgba(0, 70, 180, 0.95) 50%,
      rgba(0, 40, 120, 0.97) 100%
  );
  border-bottom: 1px solid rgba(130, 200, 255, 0.45);
  display: flex; align-items: center; justify-content: space-between;
  padding: 0 20px;
  position: relative;
  z-index: 100;
  backdrop-filter: blur(20px);
  box-shadow: 0 5px 30px rgba(0, 60, 180, 0.6);
}

/* Base Line: Electric Blue */
.meta-top-bar::before {
    content: ''; position: absolute; bottom: 0; left: 0; width: 100%; height: 1px;
    background: linear-gradient(90deg, 
        transparent 0%, 
        rgba(0, 100, 255, 0.5) 20%, 
        rgba(0, 100, 255, 0.5) 80%, 
        transparent 100%
    );
}

/* Wing Containers */
.nav-wing {
    flex: 1;
    display: flex; align-items: center; 
    position: relative;
    height: 100%;
    min-width: 0; /* Allow shrinking */
}
.nav-wing.left { 
    justify-content: flex-start; 
    gap: 15px; /* Reduced from 40px */
    padding-left: 10px;
}
.nav-wing.right { 
    justify-content: flex-end; 
    gap: 15px; /* Reduced from 40px */
    padding-right: 10px;
}

/* Nav Group Wrapper */
.nav-group {
    display: flex; align-items: center; gap: 5px; /* Reduced from 10px */
}


/* --- FUNCTIONAL SIDE PANELS (White Text on Blue) --- */
.side-panel {
    display: flex; align-items: center; gap: 10px; /* Reduced from 15px */
    font-family: 'Rajdhani', monospace;
    color: rgba(200, 240, 255, 0.9);
    padding: 5px 0;
    flex-shrink: 0; /* Ensure panel doesn't collapse excessively */
}

/* ... existing code ... */

/* --- CENTER TITLE STYLES (Attempt 3: The DataV Replica) --- */
.center-title-section { 
    flex: 0 0 auto;
    width: 650px; /* Increased to accommodate longer title */
    height: 60px;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    position: relative; 
    z-index: 10;
    margin: 0 5px; /* Reduced margin */
}

/* ... existing code ... */

/* --- NAV BUTTONS (Glass Azure Style) --- */
.top-nav-btn {
   height: 40px; /* Increased height for better proportions */
   min-width: 100px; /* Reduced from 120px */
   padding: 0 10px; /* Reduced from 15px */
   
   display: flex; align-items: center; justify-content: center; gap: 6px;
   text-decoration: none; 
   font-family: 'Rajdhani', "Microsoft YaHei", sans-serif; /* Add Chinese font backup */
   font-weight: 600; font-size: 16px; letter-spacing: 1px;
   
   /* Skew Transformation */
   transform: skewX(-20deg);
   
   /* Colors: Semi-transparent White/Blue */
   color: #e8f5ff;
   background: rgba(0, 60, 130, 0.55);
   border: 1px solid rgba(0, 200, 255, 0.45);
   
   transition: background-color 0.3s ease, color 0.3s ease, border-color 0.3s ease, box-shadow 0.3s ease;
   position: relative;
   margin: 0 5px; /* Reduced from 10px */
   flex-shrink: 0; /* Prevent shrinking */
}


/* --- FUNCTIONAL SIDE PANELS (White Text on Blue) --- */
.side-panel {
    display: flex; align-items: center; gap: 10px;
    font-family: 'Rajdhani', monospace;
    color: rgba(200, 240, 255, 0.9);
    padding: 5px 0;
    flex-shrink: 0; 
    min-width: 0;
    justify-content: flex-start;
}
.side-panel.left-info { width: 220px; }
.side-panel.right-info {
    width: auto;
    flex: 0 0 auto;
    gap: 8px;
    justify-content: flex-end; /* Align settings to the far right */
}

.info-group { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 600; }
.info-label { font-size: 10px; color: rgba(255, 255, 255, 0.5); letter-spacing: 1px; }
.info-value { color: #fff; letter-spacing: 1px; font-weight: 600; }
.info-value.time { font-size: 18px; color: #00ffff; font-weight: 700; text-shadow: 0 0 5px rgba(0, 255, 255, 0.5); }
.info-value.highlight { color: #feeb7d; }

.info-separator { width: 1px; height: 14px; background: rgba(0, 255, 255, 0.3); }

/* Status Dot */
.status-dot {
    width: 6px; height: 6px; background: #00ffaa;
    border-radius: 50%;
    box-shadow: 0 0 8px #00ffaa;
    animation: blink 2s infinite;
}
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0.5; } }


/* --- CENTER TITLE STYLES (Attempt 3: The DataV Replica) --- */
.center-title-section { 
    flex: 0 0 auto;
    width: 650px; /* Wider for new name */
    height: 60px;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    position: relative; 
    z-index: 10;
    margin: 0; /* Remove margin, handled by wings */
}

/* Cleanup */
.stepped-container, .stepped-bg, .stepped-frame, .stepped-decor, .center-light { display: none; }


/* Main Wrapper */
.datav-wrapper {
    position: absolute; top: 0; bottom: 0; left: 0; right: 0;
    pointer-events: none;
}

/* 1. Background Gradient (Fade out to sides) */
.datav-bg {
    position: absolute; top: 0; left: 0; right: 0; height: 100%;
    background: linear-gradient(90deg,
        transparent 0%,
        rgba(0, 70, 160, 0.85) 20%,
        rgba(0, 55, 130, 0.98) 50%,
        rgba(0, 70, 160, 0.85) 80%,
        transparent 100%
    );
    clip-path: polygon(0 0, 100% 0, 85% 100%, 15% 100%);
    backdrop-filter: blur(5px);
    z-index: 0;
}

/* 2. Main Border Frame (The "C" Shape) */
.datav-main-border {
    position: absolute; inset: 0;
    
    /* We simulate the \________/ shape with borders roughly */
    /* Bottom Line */
    border-bottom: 2px solid rgba(0, 80, 150, 0.5);
}
.datav-main-border::before {
    /* Left Angled Border */
    content: ''; position: absolute; bottom: 0; left: 15%; width: 2px; height: 40px;
    background: linear-gradient(to top, #00eaff, transparent);
    transform: skewX(-30deg); transform-origin: bottom left;
    box-shadow: 0 0 10px #00eaff;
}
.datav-main-border::after {
    /* Right Angled Border */
    content: ''; position: absolute; bottom: 0; right: 15%; width: 2px; height: 40px;
    background: linear-gradient(to top, #00eaff, transparent);
    transform: skewX(30deg); transform-origin: bottom right;
    box-shadow: 0 0 10px #00eaff;
}
/* Bottom Glowing Line connecting the angles */
.datav-wrapper::after {
    content: ''; position: absolute; bottom: 0; left: 15%; right: 15%; height: 2px;
    background: #0088ff;
    box-shadow: 0 0 15px #0088ff;
}


/* 3. Side Decor Lines (///) */
.datav-decor-lines {
    position: absolute; bottom: 10px; width: 60px; height: 10px;
    background: repeating-linear-gradient(
        90deg,
        rgba(0, 255, 255, 0.3),
        rgba(0, 255, 255, 0.3) 2px,
        transparent 2px,
        transparent 8px
    );
}
.datav-decor-lines.left { left: 5%; transform: skewX(-30deg); }
.datav-decor-lines.right { right: 5%; transform: skewX(30deg); }


/* 4. Center Accent (The "Gem") */
.datav-center-accent {
    position: absolute; bottom: -4px; left: 0; right: 0; margin: 0 auto;
    width: 140px; height: 8px;
    display: flex; justify-content: center; align-items: center;
}
.accent-block {
    width: 60px; height: 4px; background: #00eaff;
    box-shadow: 0 0 10px #00eaff;
}
.accent-light {
    position: absolute; width: 100%; height: 20px; bottom: 0;
    background: radial-gradient(ellipse at bottom, rgba(0, 255, 255, 0.4), transparent 70%);
}


/* Title Text */
.main-title { 
   font-size: 30px; 
   font-weight: 700; 
   letter-spacing: 12px; /* Very spaced out */
   color: #fff;
   text-shadow: 0 0 20px rgba(0, 180, 255, 0.8), 0 0 40px rgba(0, 100, 255, 0.4);
   white-space: nowrap;
   z-index: 4;
   margin-bottom: 5px; 
}


/* Bottom Detail */
.title-glow {
    position: absolute; bottom: 8px; 
    width: 120px; height: 3px;
    background: radial-gradient(circle, #fff 0%, transparent 100%);
    box-shadow: 0 0 10px #00eaff;
    opacity: 0.8;
    z-index: 3;
}

.main-title { 
   font-size: 24px;  /* Reduced for long title fit */
   font-weight: 700; 
   letter-spacing: 4px; 
   color: #fff;
   text-shadow: 0 4px 8px rgba(0, 0, 0, 0.4);
   white-space: nowrap;
   z-index: 4;
   margin-bottom: -2px;
   position: relative; /* Ensure above plates */
}



/* --- NAV BUTTONS (Glass Azure Style) --- */
/* --- NAV BUTTONS (Glass Azure Style) --- */
.top-nav-btn {
   height: 40px; /* Increased height for better proportions */
   min-width: 108px;
   padding: 0 12px;
   
   display: flex; align-items: center; justify-content: center; gap: 8px;
   text-decoration: none; 
   font-family: 'Rajdhani', "Microsoft YaHei", sans-serif; /* Add Chinese font backup */
   font-weight: 600; font-size: 15px; letter-spacing: 1px;
   
   /* Skew Transformation */
   transform: skewX(-20deg);
   
   /* Colors: Semi-transparent White/Blue */
   color: #e8f5ff;
   background: rgba(0, 60, 130, 0.55);
   border: 1px solid rgba(0, 200, 255, 0.45);
   
   transition: background-color 0.3s ease, color 0.3s ease, border-color 0.3s ease, box-shadow 0.3s ease;
   position: relative;
   margin: 0 3px;
   flex-shrink: 0; /* Prevent shrinking */
}

/* Un-skew content */
.top-nav-btn span, .top-nav-btn .nav-icon {
    transform: skewX(20deg); /* Counter skew */
    white-space: nowrap; /* CRITICAL: Prevent wrapping */
}

/* Icon size */
.nav-icon { width: 18px; height: 18px; }

/* Active/Hover State */
.top-nav-btn:hover {
   background: rgba(0, 90, 180, 0.75);
   color: #fff;
   border-color: #00eaff;
   box-shadow: 0 0 20px rgba(0, 234, 255, 0.5);
   transform: skewX(-20deg) translateY(-2px); /* Lift effect */
}

.top-nav-btn.active {
   background: linear-gradient(90deg, rgba(0, 200, 255, 0.55), rgba(0, 130, 255, 0.4));
   border-color: #00eaff;
   color: #fff;
   box-shadow: 0 0 25px rgba(0, 180, 255, 0.7);
}

.top-nav-btn::before { display: none; }

.active-bar { display: none; } /* Replaced by full border highlight */


/* Settings Icon */
.settings-btn {
    width: 32px; height: 32px; 
    display: flex; align-items: center; justify-content: center;
    color: #8ce;
    border: 1px solid rgba(0, 234, 255, 0.4);
    border-radius: 4px;
    background: rgba(0, 60, 100, 0.65);
    transition: all 0.3s; cursor: pointer;
    flex-shrink: 0; /* Prevent shrinking */
}
.settings-btn svg, .settings-btn .el-icon {
    width: 18px; height: 18px; /* Force icon size */
    fill: currentColor;
}
.settings-btn:hover {
    color: #fff; border-color: #00eaff;
    background: rgba(0, 234, 255, 0.1);
    box-shadow: 0 0 10px rgba(0, 234, 255, 0.2);
}
.settings-btn.active { color: #fff; border-color: #00eaff; }


/* Scanline Overlay */
.scan-line {
   position: absolute; top: 0; left: 0; width: 100%; height: 1px;
   background: linear-gradient(90deg, transparent, #00eaff, transparent);
   opacity: 0.5; animation: scan 8s linear infinite; pointer-events: none;
   z-index: 101;
}
.scan-overlay {
    position: absolute; inset: 0;
    background: repeating-linear-gradient(0deg, transparent, transparent 3px, rgba(0, 234, 255, 0.02) 4px);
    pointer-events: none;
}
@keyframes scan { 0% { top: 0; } 100% { top: 100%; } }

/* --- MAIN CONTENT --- */
.meta-main-layout { flex: 1; position: relative; overflow: hidden; }
.meta-main { width: 100%; height: 100%; padding: 0; overflow-y: auto; }

/* Transitions */
.fade-enter-active, .fade-leave-active { transition: opacity 0.3s ease; }
.fade-enter-from, .fade-leave-to { opacity: 0; }

@media (max-width: 1600px) {
    .center-title-section { width: 500px; }
    .side-panel.left-info { width: 165px; }
    .top-nav-btn { min-width: 92px; padding: 0 8px; margin: 0 2px; font-size: 14px; }
    .nav-wing.left, .nav-wing.right { gap: 8px; padding-left: 0; padding-right: 0; }
}

@media (max-width: 1280px) {
    .center-title-section { width: 400px; }
    .side-panel.left-info { width: 120px; }
    .date-group, .info-separator { display: none; }
    .top-nav-btn { min-width: 82px; font-size: 13px; }
    .nav-icon { display: none; }
}

/* Keep the title centered and move navigation below it
   when the wings no longer have enough room. */
.agent-page .meta-main { overflow: hidden; }
.meta-main-layout { min-height: 0; }
.nav-group { gap: 12px; }
@media (min-width: 1501px) {
    .center-title-section { width: clamp(360px, 26vw, 540px); }
    .side-panel.left-info { width: auto; }
    .top-nav-btn { min-width: 84px; padding: 0 8px; font-size: 14px; }
}
@media (min-width: 1501px) and (max-width: 1700px) {
    .date-group, .info-separator { display: none; }
}
@media (max-width: 1500px) {
    .meta-top-bar { height: 112px; padding: 60px 20px 0; gap: 18px; }
    .center-title-section { position: absolute; top: 0; left: 50%; transform: translateX(-50%); width: min(650px, 90vw); }
    .nav-wing.left, .nav-wing.right { flex: 1; }
    .nav-wing.left { justify-content: flex-end; }
    .nav-wing.right { justify-content: flex-start; }
    .side-panel { display: none; }
    .side-panel.right-info { display: flex; width: auto; }
    .top-nav-btn { min-width: 82px; padding: 0 6px; }
}
@media (max-width: 760px) {
    .meta-top-bar { gap: 4px; padding-left: 8px; padding-right: 8px; }
    .nav-group { gap: 2px; }
    .nav-wing.left, .nav-wing.right { gap: 4px; }
    .top-nav-btn { min-width: 0; padding: 0 6px; margin: 0 1px; font-size: 12px; letter-spacing: 0; transform: none; }
    .top-nav-btn span, .top-nav-btn .nav-icon { transform: none; }
    .top-nav-btn:hover { transform: translateY(-2px); }
    .nav-icon { display: none; }
    .main-title { font-size: 20px; letter-spacing: 2px; }
}
@media (max-width: 640px) {
    .meta-top-bar { height: 148px; padding-top: 58px; flex-wrap: wrap; align-content: start; gap: 0; }
    .nav-wing.left, .nav-wing.right { flex-basis: 100%; height: 44px; justify-content: center; }
    .nav-group { flex: 1; min-width: 0; }
    .top-nav-btn { height: 34px; min-width: 0; flex: 1; margin: 0; }
    .side-panel.right-info { position: static; }
}
</style>
