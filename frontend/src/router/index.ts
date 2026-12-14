import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router';
import TaskList from '../components/TaskList.vue';
import TaskDetail from '../components/TaskDetail.vue';
import SimToDetect from '../components/SimToDetect.vue';
import RealToSim from '../components/RealToSim.vue';
import Monitor from '../components/Monitor.vue';
import Simulation from '../components/Simulation.vue';
const DigitalTwin = () => import('../components/DigitalTwin.vue');
const Detection3D = () => import('../components/Detection3D.vue');
import DataCenter from '../components/DataCenter.vue';
import Dashboard from '../components/Dashboard.vue';
import SystemSettings from '../components/SystemSettings.vue';
import RobotPatrol from '../components/RobotPatrol.vue';
import Login from '../views/Login.vue';
import { useAuthStore } from '../store/auth';
import { useSimulationStore } from '../store/simulation';

const tabProps = (route: RouteLocationNormalized) => ({ initialTab: typeof route.query.tab === 'string' ? route.query.tab : undefined });

const routes = [
  { path: '/login', component: Login, meta: { public: true } },
  { path: '/', component: Dashboard },
  { path: '/monitor', component: Monitor },
  { path: '/digital-twin', component: DigitalTwin },
  { path: '/detection-3d', component: Detection3D },
  { path: '/robot-patrol', component: RobotPatrol },
  { path: '/tunnel', props: tabProps, component: () => import('../components/tunnel/TunnelProtection.vue') },
  { path: '/simulation', component: Simulation },
  { path: '/data-center', component: DataCenter },
  { path: '/agent', redirect: '/agent/inspection' },
  { path: '/agent/traffic', component: () => import('../components/agent/traffic/TrafficAgent.vue') },
  { path: '/agent/inspection', component: () => import('../components/agent/inspection/InspectionAgent.vue') },
  { path: '/tasks', component: TaskList },
  { path: '/sim-to-detect', component: SimToDetect },
  { path: '/real-to-sim', component: RealToSim },
  { path: '/settings', component: SystemSettings, props: tabProps },
  { path: '/tasks/:id', component: TaskDetail, props: true }
];

const router = createRouter({
  history: createWebHistory(),
  routes,
});

// Global Guard to stop Monitor when leaving the page
// Global Guard
router.beforeEach(async to => {
  const auth = useAuthStore();
  const authenticated = await auth.ensureSession();
  if (to.path === '/login' && authenticated) {
    const redirect = to.query.redirect;
    return typeof redirect === 'string' && redirect.startsWith('/') && !redirect.startsWith('//')
      && !/[\\\r\n]/.test(redirect) && !redirect.startsWith('/login') ? redirect : '/';
  }
  if (!to.meta.public && !authenticated) {
    return { path: '/login', query: { redirect: to.fullPath } };
  }
  if (to.path === '/simulation' && authenticated) {
    const simulation = useSimulationStore();
    const query = simulation.restoreQuery(to.query);
    if (query.mode !== to.query.mode || query.eventId !== to.query.eventId || query.jobId !== to.query.jobId) {
      return { path: to.path, query, hash: to.hash, replace: true };
    }
    simulation.rememberRoute(to.query);
  }
});

export default router;
