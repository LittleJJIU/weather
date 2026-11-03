<template>
  <div class="meta-app-bg login-container">
    <div class="scan-overlay"></div>
    <div class="scan-line"></div>
    
    <div class="login-wrapper">
      <div class="datav-wrapper">
          <div class="datav-bg"></div>
          <div class="datav-main-border"></div>
          <div class="datav-decor-lines left"></div>
          <div class="datav-decor-lines right"></div>
          <div class="datav-center-accent">
              <div class="accent-block"></div>
              <div class="accent-light"></div>
          </div>
      </div>

      <div class="login-box">
        <h2 class="main-title">单目视觉车辆异常监测及三维重建系统</h2>
        <h3 class="sub-title">系统登录</h3>
        
        <form @submit.prevent="handleLoginSubmit" class="login-form">
          <div class="input-group">
            <label for="username">用户名</label>
            <div class="input-wrapper">
              <el-icon class="input-icon"><User /></el-icon>
              <input type="text" id="username" v-model="loginForm.username" placeholder="请输入用户名" autocomplete="username" required />
            </div>
          </div>
          
          <div class="input-group">
            <label for="password">密 码</label>
            <div class="input-wrapper">
              <el-icon class="input-icon"><Lock /></el-icon>
              <input type="password" id="password" v-model="loginForm.password" placeholder="请输入密码" autocomplete="current-password" required />
            </div>
          </div>
          
          <button type="submit" class="login-btn" :disabled="loading">
            {{ loading ? '权限验证中...' : '安全登录' }}
          </button>
          
          <p v-if="errorMsg" class="error-text">
            <el-icon><Warning /></el-icon> {{ errorMsg }}
          </p>
        </form>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../store/auth'
import { User, Lock, Warning } from '@element-plus/icons-vue'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()

const loginForm = ref({
  username: '',
  password: ''
})

const loading = ref(false)
const errorMsg = ref('')

const handleLoginSubmit = async () => {
  loading.value = true
  errorMsg.value = ''
  
  const success = await authStore.handleLogin(loginForm.value)
  loading.value = false
  
  if (success) {
    const redirect = route.query.redirect
    router.replace(typeof redirect === 'string' && redirect.startsWith('/') && !redirect.startsWith('//') && !/[\\\r\n]/.test(redirect) && !redirect.startsWith('/login')
      ? redirect : '/')
  } else {
    errorMsg.value = '用户名或密码不正确，请重新输入。'
  }
}
</script>

<style scoped>
/* Resemble global bg */
.meta-app-bg {
  width: 100vw; height: 100vh;
  background: var(--meta-bg-dark, #000a1f);
  background-size: cover;
  background-position: center;
  display: flex; flex-direction: column;
  overflow: hidden;
  font-family: 'Rajdhani', 'Microsoft YaHei', sans-serif;
}

.login-container {
  display: flex;
  align-items: center;
  justify-content: center;
  background: radial-gradient(circle at center, rgba(0, 34, 136, 0.4) 0%, rgba(0, 10, 31, 1) 100%);
}

/* Scanline Overlay matching App.vue */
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

.login-wrapper {
  position: relative;
  width: 100%;
  max-width: 520px;
  padding: 40px;
  z-index: 10;
}

/* DataV Wrapper from App.vue */
.datav-wrapper {
    position: absolute; top: 0; bottom: 0; left: 0; right: 0;
    pointer-events: none;
    z-index: 0;
}

.datav-bg {
    position: absolute; inset: 0;
    background: linear-gradient(180deg, 
        rgba(0, 30, 70, 0.6) 0%, 
        rgba(0, 20, 50, 0.9) 100%
    );
    border: 1px solid rgba(0, 150, 255, 0.3);
    box-shadow: 0 0 30px rgba(0, 100, 255, 0.2);
    backdrop-filter: blur(10px);
}

.datav-main-border {
    position: absolute; inset: 0;
}
.datav-main-border::before, .datav-main-border::after {
    content: ''; position: absolute; top: -1px; width: 30%; height: 2px;
    background: linear-gradient(90deg, transparent, #00eaff, transparent);
    box-shadow: 0 0 10px #00eaff;
}
.datav-main-border::before { left: 0; }
.datav-main-border::after { right: 0; }

.login-box {
  position: relative;
  z-index: 1;
  padding: 20px;
}

.main-title { 
   font-size: 26px; /* Adjusted font size for longer title */
   font-weight: 700; 
   letter-spacing: 4px; /* Reduced letter spacing for fit */
   color: #fff;
   text-align: center;
   text-shadow: 0 0 20px rgba(0, 180, 255, 0.8);
   margin-bottom: 10px; 
}

.sub-title {
  color: #00eaff;
  text-align: center;
  font-size: 18px;
  letter-spacing: 8px;
  font-weight: 300;
  margin-bottom: 40px;
}

.login-form {
  padding: 0 20px;
}

.input-group {
  margin-bottom: 25px;
}

.input-group label {
  display: block;
  color: #a0aec0;
  margin-bottom: 10px;
  font-size: 14px;
  letter-spacing: 1px;
}

.input-wrapper {
  position: relative;
  display: flex;
  align-items: center;
}

.input-icon {
  position: absolute;
  left: 15px;
  color: #00eaff;
  font-size: 18px;
}

.input-wrapper input {
  width: 100%;
  padding: 14px 16px 14px 45px;
  background: rgba(0, 15, 40, 0.6);
  border: 1px solid rgba(0, 180, 255, 0.3);
  color: #e0f0ff;
  font-size: 16px;
  transition: all 0.3s ease;
  box-sizing: border-box;
}

.input-wrapper input:focus {
  outline: none;
  border-color: #00eaff;
  box-shadow: 0 0 15px rgba(0, 234, 255, 0.3);
  background: rgba(0, 25, 60, 0.8);
}

.input-wrapper input::placeholder {
  color: rgba(160, 174, 192, 0.4);
}

.login-btn {
  width: 100%;
  padding: 14px;
  background: linear-gradient(90deg, rgba(0, 100, 255, 0.8), rgba(0, 150, 255, 0.6));
  color: white;
  border: 1px solid #00eaff;
  font-size: 18px;
  font-weight: 600;
  letter-spacing: 4px;
  cursor: pointer;
  transition: all 0.3s ease;
  margin-top: 20px;
  text-shadow: 0 2px 4px rgba(0,0,0,0.5);
  box-shadow: 0 0 15px rgba(0, 150, 255, 0.4);
}

.login-btn:hover {
  background: linear-gradient(90deg, rgba(0, 120, 255, 1), rgba(0, 180, 255, 0.8));
  box-shadow: 0 0 25px rgba(0, 234, 255, 0.6);
}

.login-btn:disabled {
  background: rgba(75, 85, 99, 0.5);
  border-color: rgba(75, 85, 99, 1);
  color: #9ca3af;
  cursor: not-allowed;
  box-shadow: none;
}

.error-text {
  color: #ff4d4f;
  text-align: center;
  margin-top: 20px;
  font-size: 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  background: rgba(255, 77, 79, 0.1);
  padding: 10px;
  border: 1px solid rgba(255, 77, 79, 0.3);
}
</style>
