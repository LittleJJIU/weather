
<template>
  <div ref="containerRef" class="pointcloud-viewer">
    <!-- 只保留真正发生错误时的提示 -->
    <div
      v-if="errorMessage"
      class="viewer-message error"
    >
      {{ errorMessage }}
    </div>

    <!-- 数据统计不因切帧而消失 -->
    <div v-if="loaded" class="viewer-info">
      <span>
        LiDAR:
        {{ pointCount.toLocaleString() }}
        /
        {{ sourcePointCount.toLocaleString() }}
        points
      </span>

      <span>
        GT:
        {{ visibleBoxCount }}
        /
        {{ objectCount }}
        boxes
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import {
  onMounted,
  onBeforeUnmount,
  ref,
  watch
} from 'vue';

import * as THREE from 'three';

import { OrbitControls } from
  'three/examples/jsm/controls/OrbitControls.js';

import { PLYLoader } from
  'three/examples/jsm/loaders/PLYLoader.js';

// ============================================
// 组件参数与事件
// ============================================

const props = defineProps<{
  pointcloudUrl: string;
  boxesUrl: string;
  nextPointcloudUrl?: string;
  nextBoxesUrl?: string;
  viewMode?: '3d' | 'bev';
}>();

const emit = defineEmits<{
  (e: 'frame-ready', url: string): void;
}>();

type Vec3 = [number, number, number];

interface GTBox {
  track_id?: string | number;
  category: string;
  center: Vec3;
  extent: Vec3;
  quaternion_xyzw: [
    number,
    number,
    number,
    number
  ];
}

interface FrameData {
  geometry: THREE.BufferGeometry;
  boxes: GTBox[];
  sourceCount: number;
  visibleCount: number;
  anchor: THREE.Vector3;
}

// ============================================
// Vue 响应式状态
// ============================================

const containerRef = ref<HTMLElement | null>(null);

const loaded = ref(false);
const errorMessage = ref('');

const pointCount = ref(0);
const sourcePointCount = ref(0);
const objectCount = ref(0);
const visibleBoxCount = ref(0);

// ============================================
// Three.js 场景
// ============================================

let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let renderer: THREE.WebGLRenderer | null = null;
let controls: OrbitControls | null = null;
let bevCamera: THREE.OrthographicCamera | null = null;

let activeView: '3d' | 'bev' = '3d';
let bevHalfHeight = 150;
let bevConfigured = false;

const view3dTarget = new THREE.Vector3();
const bevTarget = new THREE.Vector3();

let currentCloud: THREE.Points | null = null;
let currentBoxes: THREE.Group | null = null;

let animationId = 0;
let resizeObserver: ResizeObserver | null = null;

let disposed = false;
let requestId = 0;
let initialViewSet = false;

const loader = new PLYLoader();

const pointMaterial = new THREE.PointsMaterial({
  color: 0x41d5ff,
  size: 0.18,
  sizeAttenuation: true
});

const categoryColors: Record<string, number> = {
  CAR: 0x42c9ff,
  BUS: 0xff8665,
  TRUCK: 0xffb347,
  TRAILER: 0xb49aff,
  VAN: 0x74e9a5,
  PEDESTRIAN: 0xff70bf
};

// ============================================
// 点云帧缓存
//
// 每帧只下载和解析一次
// 切回已加载帧时直接使用缓存
// ============================================

const frameCache = new Map<
  string,
  Promise<FrameData>
>();

function cacheKey(
  pointcloudUrl: string,
  boxesUrl: string
): string {
  return `${pointcloudUrl}|${boxesUrl}`;
}

// ============================================
// 数据检查与异常点过滤
// ============================================

function median(values: number[]): number {
  if (!values.length) return 0;

  values.sort((a, b) => a - b);

  const mid = Math.floor(values.length / 2);

  return values.length % 2
    ? values[mid]
    : (values[mid - 1] + values[mid]) / 2;
}

function validBox(box: GTBox): boolean {
  return (
    Array.isArray(box.center) &&
    box.center.length === 3 &&
    box.center.every(Number.isFinite) &&

    Array.isArray(box.extent) &&
    box.extent.length === 3 &&
    box.extent.every(
      n =>
        Number.isFinite(n) &&
        n > 0 &&
        n < 50
    ) &&

    Array.isArray(box.quaternion_xyzw) &&
    box.quaternion_xyzw.length === 4 &&
    box.quaternion_xyzw.every(Number.isFinite)
  );
}

function getAnchor(
  boxes: GTBox[],
  geometry: THREE.BufferGeometry
): THREE.Vector3 {
  const valid = boxes.filter(validBox);

  if (valid.length) {
    return new THREE.Vector3(
      median(valid.map(b => b.center[0])),
      median(valid.map(b => b.center[1])),
      median(valid.map(b => b.center[2]))
    );
  }

  const position = geometry.getAttribute(
    'position'
  );

  if (!position || !position.count) {
    return new THREE.Vector3();
  }

  const xs: number[] = [];
  const ys: number[] = [];
  const zs: number[] = [];

  const step = Math.max(
    1,
    Math.floor(position.count / 3000)
  );

  for (
    let i = 0;
    i < position.count;
    i += step
  ) {
    const x = position.getX(i);
    const y = position.getY(i);
    const z = position.getZ(i);

    if (
      Number.isFinite(x) &&
      Number.isFinite(y) &&
      Number.isFinite(z)
    ) {
      xs.push(x);
      ys.push(y);
      zs.push(z);
    }
  }

  return new THREE.Vector3(
    median(xs),
    median(ys),
    median(zs)
  );
}

function inDisplayRange(
  x: number,
  y: number,
  z: number,
  anchor: THREE.Vector3
): boolean {
  return (
    Number.isFinite(x) &&
    Number.isFinite(y) &&
    Number.isFinite(z) &&
    Math.abs(x - anchor.x) <= 300 &&
    Math.abs(y - anchor.y) <= 300 &&
    Math.abs(z - anchor.z) <= 60
  );
}

// 保留原来成功运行的坐标过滤逻辑
function sanitizePointCloud(
  input: THREE.BufferGeometry,
  anchor: THREE.Vector3
): THREE.BufferGeometry {
  const positions = input.getAttribute(
    'position'
  );

  if (!positions) {
    throw new Error(
      'PLY 中没有 position 坐标属性'
    );
  }

  const filtered: number[] = [];

  for (
    let i = 0;
    i < positions.count;
    i++
  ) {
    const x = positions.getX(i);
    const y = positions.getY(i);
    const z = positions.getZ(i);

    if (
      inDisplayRange(
        x,
        y,
        z,
        anchor
      )
    ) {
      filtered.push(x, y, z);
    }
  }

  if (!filtered.length) {
    throw new Error(
      '未找到有效点云，请检查坐标系'
    );
  }

  const output = new THREE.BufferGeometry();

  output.setAttribute(
    'position',
    new THREE.Float32BufferAttribute(
      filtered,
      3
    )
  );

  output.computeBoundingBox();
  output.computeBoundingSphere();

  return output;
}

// ============================================
// 加载并缓存一帧
// ============================================

async function fetchFrameData(
  pointcloudUrl: string,
  boxesUrl: string
): Promise<FrameData> {
  let rawGeometry:
    THREE.BufferGeometry | null = null;

  try {
    const [raw, response] = await Promise.all([
      loader.loadAsync(pointcloudUrl),
      fetch(boxesUrl)
    ]);

    rawGeometry = raw;

    if (!response.ok) {
      throw new Error(
        `GT JSON 请求失败：HTTP ${response.status}`
      );
    }

    const boxes: GTBox[] = await response.json();

    if (!Array.isArray(boxes)) {
      throw new Error(
        'GT JSON 格式不是数组'
      );
    }

    const position =
      rawGeometry.getAttribute('position');

    if (!position) {
      throw new Error(
        'PLY 没有 position 属性'
      );
    }

    const sourceCount = position.count;

    const anchor = getAnchor(
      boxes,
      rawGeometry
    );

    const geometry = sanitizePointCloud(
      rawGeometry,
      anchor
    );

    const visibleCount = boxes.filter(
      box =>
        validBox(box) &&
        inDisplayRange(
          ...box.center,
          anchor
        )
    ).length;

    console.info(
      '[DigitalTwin] 缓存点云:',
      pointcloudUrl,
      geometry.getAttribute('position').count,
      '/',
      sourceCount
    );

    return {
      geometry,
      boxes,
      sourceCount,
      visibleCount,
      anchor
    };
  } finally {
    rawGeometry?.dispose();
  }
}

function getFrameData(
  pointcloudUrl: string,
  boxesUrl: string
): Promise<FrameData> {
  const key = cacheKey(
    pointcloudUrl,
    boxesUrl
  );

  const cached = frameCache.get(key);

  if (cached) return cached;

  const promise = fetchFrameData(
    pointcloudUrl,
    boxesUrl
  ).catch(error => {
    // 加载失败允许下次重试
    frameCache.delete(key);
    throw error;
  });

  frameCache.set(key, promise);

  return promise;
}

// 预加载下一帧
function preloadNextFrame() {
  if (
    disposed ||
    !props.nextPointcloudUrl ||
    !props.nextBoxesUrl
  ) {
    return;
  }

  void getFrameData(
    props.nextPointcloudUrl,
    props.nextBoxesUrl
  ).catch(error => {
    console.warn(
      '[DigitalTwin] 下一帧预加载失败:',
      error
    );
  });
}

// ============================================
// Three.js 场景初始化
// ============================================

function createControls(
  selectedCamera:
    THREE.PerspectiveCamera | THREE.OrthographicCamera
): OrbitControls {
  if (!renderer) {
    throw new Error('Three.js Renderer 尚未初始化');
  }

  const instance = new OrbitControls(
    selectedCamera,
    renderer.domElement
  );

  instance.enableDamping = true;
  instance.enablePan = true;
  instance.enableZoom = true;
  instance.enableRotate = activeView === '3d';

  instance.mouseButtons = {
    LEFT: THREE.MOUSE.ROTATE,
    MIDDLE: THREE.MOUSE.PAN,
    RIGHT: null
  };

  instance.target.copy(
    activeView === 'bev'
      ? bevTarget
      : view3dTarget
  );

  instance.update();
  return instance;
}

function configureBevCamera(
  geometry: THREE.BufferGeometry
) {
  if (!bevCamera || !containerRef.value) return;

  geometry.computeBoundingBox();

  const bounds = geometry.boundingBox;
  if (!bounds) return;

  const center = new THREE.Vector3();
  const size = new THREE.Vector3();

  bounds.getCenter(center);
  bounds.getSize(size);

  const aspect = Math.max(
    containerRef.value.clientWidth /
      Math.max(containerRef.value.clientHeight, 1),
    0.1
  );

  bevHalfHeight = Math.max(
    40,
    size.y * 0.65,
    (size.x * 0.65) / aspect
  );

  bevTarget.copy(center);

  bevCamera.up.set(0, 1, 0);
  bevCamera.position.set(
    center.x,
    center.y,
    center.z + 500
  );

  bevCamera.lookAt(center);
  bevConfigured = true;

  resize();
}

function switchViewMode() {
  if (!camera || !bevCamera || !renderer) return;

  const nextMode =
    props.viewMode === 'bev' ? 'bev' : '3d';

  if (activeView === nextMode) return;

  // 保存当前模式的平移中心
  if (controls) {
    if (activeView === '3d') {
      view3dTarget.copy(controls.target);
    } else {
      bevTarget.copy(controls.target);
    }

    controls.dispose();
  }

  activeView = nextMode;

  // 还没有读入第一帧时保持默认 BEV 位置
  if (nextMode === 'bev' && !bevConfigured) {
    bevTarget.set(0, 0, 0);
  }

  controls = createControls(
    nextMode === 'bev' ? bevCamera : camera
  );
}

function preventContextMenu(
  event: MouseEvent
) {
  event.preventDefault();
}

function resize() {
  if (
    !containerRef.value ||
    !renderer ||
    !camera
  ) {
    return;
  }

  const width =
    containerRef.value.clientWidth;

  const height =
    containerRef.value.clientHeight;

  if (width <= 0 || height <= 0) return;

  camera.aspect = width / height;
  camera.updateProjectionMatrix();

  if (bevCamera) {
    const aspect = width / height;

    bevCamera.left = -bevHalfHeight * aspect;
    bevCamera.right = bevHalfHeight * aspect;
    bevCamera.top = bevHalfHeight;
    bevCamera.bottom = -bevHalfHeight;
    bevCamera.updateProjectionMatrix();
  }

  renderer.setSize(width, height, false);
}

function animate() {
  if (
    disposed ||
    !renderer ||
    !scene ||
    !camera ||
    !controls
  ) {
    return;
  }

  try {
    controls.update();
    renderer.render(
      scene,
      activeView === 'bev' && bevCamera
        ? bevCamera
        : camera
    );

    animationId =
      requestAnimationFrame(animate);
  } catch (error) {
    console.error(
      '[DigitalTwin] 三维渲染失败:',
      error
    );

    errorMessage.value =
      error instanceof Error
        ? error.message
        : '三维渲染失败';
  }
}

function initializeScene() {
  if (!containerRef.value) return;

  scene = new THREE.Scene();
  scene.background =
    new THREE.Color(0x07111e);

  camera = new THREE.PerspectiveCamera(
    60,
    1,
    0.1,
    3000
  );

  // 与原工程一致：Z 轴向上
  camera.up.set(0, 0, 1);
  camera.position.set(
    100,
    -150,
    120
  );

  bevCamera = new THREE.OrthographicCamera(
    -150, 150, 150, -150, 0.1, 5000
  );

  bevCamera.up.set(0, 1, 0);
  bevCamera.position.set(0, 0, 500);
  bevCamera.lookAt(0, 0, 0);

  renderer = new THREE.WebGLRenderer({
    antialias: true
  });

  renderer.setPixelRatio(
    Math.min(
      window.devicePixelRatio || 1,
      2
    )
  );

  renderer.domElement.style.display =
    'block';

  renderer.domElement.style.width =
    '100%';

  renderer.domElement.style.height =
    '100%';

  containerRef.value.appendChild(
    renderer.domElement
  );

  activeView = '3d';
  controls = createControls(camera);

  renderer.domElement.addEventListener(
    'contextmenu',
    preventContextMenu
  );

  currentBoxes = new THREE.Group();
  scene.add(currentBoxes);

  resizeObserver =
    new ResizeObserver(resize);

  resizeObserver.observe(
    containerRef.value
  );

  resize();
  animate();
}

// ============================================
// 三维框
// ============================================

function clearCurrentFrame() {
  if (!scene || !currentBoxes) return;

  if (currentCloud) {
    scene.remove(currentCloud);

    // 不释放 geometry
    // 它由帧缓存持有，可重复使用
    currentCloud = null;
  }

  for (
    const child of [...currentBoxes.children]
  ) {
    currentBoxes.remove(child);

    if (
      child instanceof
      THREE.LineSegments
    ) {
      child.geometry.dispose();

      if (
        Array.isArray(child.material)
      ) {
        child.material.forEach(
          material => material.dispose()
        );
      } else {
        child.material.dispose();
      }
    }
  }
}

function createGTBox(item: GTBox) {
  if (!currentBoxes) return;

  const sourceGeometry =
    new THREE.BoxGeometry(
      ...item.extent
    );

  const edges =
    new THREE.EdgesGeometry(
      sourceGeometry
    );

  sourceGeometry.dispose();

  const box = new THREE.LineSegments(
    edges,
    new THREE.LineBasicMaterial({
      color:
        categoryColors[item.category] ??
        0xff5333
    })
  );

  const q = item.quaternion_xyzw;

  box.quaternion.set(
    q[0],
    q[1],
    q[2],
    q[3]
  );

  box.position.set(
    ...item.center
  );

  box.userData.trackId =
    item.track_id;

  currentBoxes.add(box);
}

// ============================================
// 初始相机视角
// ============================================

function setInitialView(
  geometry: THREE.BufferGeometry
) {
  if (!camera || !controls) return;

  geometry.computeBoundingBox();

  const bounds =
    geometry.boundingBox;

  if (!bounds) return;

  const center =
    new THREE.Vector3();

  const size =
    new THREE.Vector3();

  bounds.getCenter(center);
  bounds.getSize(size);

  const distance =
    THREE.MathUtils.clamp(
      Math.max(
        size.x,
        size.y
      ) * 0.85,
      100,
      500
    );

  controls.target.copy(center);

  camera.position.set(
    center.x + distance * 0.7,
    center.y - distance * 0.8,
    center.z + distance * 0.55
  );

  camera.near = 0.1;
  camera.far = 3000;

  camera.updateProjectionMatrix();
  camera.lookAt(center);

  view3dTarget.copy(center);
  configureBevCamera(geometry);

  if (activeView === '3d') {
    controls.target.copy(center);
  }

  controls.update();
}

// ============================================
// 显示指定帧
// ============================================

async function loadFrame() {
  if (
    !scene ||
    !props.pointcloudUrl ||
    !props.boxesUrl
  ) {
    return;
  }

  const ticket = ++requestId;
  const requestedUrl =
    props.pointcloudUrl;

  errorMessage.value = '';

  try {
    const data = await getFrameData(
      props.pointcloudUrl,
      props.boxesUrl
    );

    // 快速拖动只允许最后一次请求更新画面
    if (
      disposed ||
      ticket !== requestId ||
      !scene ||
      !currentBoxes
    ) {
      return;
    }

    clearCurrentFrame();

    currentCloud =
      new THREE.Points(
        data.geometry,
        pointMaterial
      );

    currentCloud.frustumCulled =
      false;

    scene.add(currentCloud);

    for (const box of data.boxes) {
      if (
        validBox(box) &&
        inDisplayRange(
          ...box.center,
          data.anchor
        )
      ) {
        createGTBox(box);
      }
    }

    pointCount.value =
      data.geometry.getAttribute(
        'position'
      ).count;

    sourcePointCount.value =
      data.sourceCount;

    objectCount.value =
      data.boxes.length;

    visibleBoxCount.value =
      data.visibleCount;

    if (!initialViewSet) {
      setInitialView(
        data.geometry
      );

      initialViewSet = true;
    }

    loaded.value = true;

    // 通知父组件：
    // 当前三维帧已经准备好
    emit(
      'frame-ready',
      requestedUrl
    );

    // 当前帧正常显示后，再预加载下一帧
    preloadNextFrame();

  } catch (error) {
    if (
      disposed ||
      ticket !== requestId
    ) {
      return;
    }

    console.error(
      '[DigitalTwin] 点云加载失败:',
      error
    );

    errorMessage.value =
      error instanceof Error
        ? error.message
        : '点云加载失败';

    // 不清除上一帧，让画面保持可见
  }
}

// ============================================
// Vue 生命周期
// ============================================

onMounted(() => {
  initializeScene();
  void loadFrame();
});

watch(
  () => [
    props.pointcloudUrl,
    props.boxesUrl
  ],
  () => {
    void loadFrame();
  }
);

watch(
  () => props.viewMode,
  () => switchViewMode()
);

onBeforeUnmount(() => {
  disposed = true;
  requestId++;

  cancelAnimationFrame(
    animationId
  );

  resizeObserver?.disconnect();
  controls?.dispose();

  renderer?.domElement.removeEventListener(
    'contextmenu',
    preventContextMenu
  );

  clearCurrentFrame();

  // 释放所有已缓存的点云几何体
  for (const promise of frameCache.values()) {
    void promise.then(
      data => data.geometry.dispose(),
      () => {}
    );
  }

  frameCache.clear();

  pointMaterial.dispose();

  renderer?.dispose();
  renderer?.domElement.remove();

  scene = null;
  camera = null;
  bevCamera = null;
  renderer = null;
  controls = null;
  currentBoxes = null;
});
</script>

<style scoped>
.pointcloud-viewer {
  position: relative;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: #07111e;
}

.viewer-message {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 2;
  transform: translate(-50%, -50%);

  padding: 12px 18px;
  color: #93c5fd;
  font-size: 13px;
  text-align: center;

  background: rgba(3, 15, 35, 0.88);
  border: 1px solid #225b8d;
  border-radius: 5px;

  pointer-events: none;
}

.viewer-message.error {
  color: #fca5a5;
  border-color: #b91c1c;
}

.viewer-info {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 2;

  display: flex;
  flex-direction: column;
  gap: 5px;

  padding: 8px 12px;

  color: #bdeaff;
  font-size: 12px;

  background: rgba(3, 15, 35, 0.8);
  border: 1px solid rgba(56, 189, 248, 0.3);
  border-radius: 4px;

  pointer-events: none;
}
</style>
