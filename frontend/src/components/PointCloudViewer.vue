
<template>
  <div ref="containerRef" class="pointcloud-viewer">
    <div
      v-if="errorMessage"
      class="viewer-message error"
    >
      {{ errorMessage }}
    </div>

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

      <span v-if="showTracks && tracksLoaded">
        轨迹：
        {{ displayedTrackCount }}
        /
        {{ tracks.length }}
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import {
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from 'vue';

import * as THREE from 'three';

import { OrbitControls } from
  'three/examples/jsm/controls/OrbitControls.js';

import { PLYLoader } from
  'three/examples/jsm/loaders/PLYLoader.js';

// ====================================================
// 类型
// ====================================================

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

interface TrackPoint {
  frame: number;
  timestamp: number;
  center: Vec3;
}

interface TrackRecord {
  track_id: string;
  category: string;
  frame_count: number;
  points: TrackPoint[];
}

interface FrameData {
  geometry: THREE.BufferGeometry;
  boxes: GTBox[];
  sourceCount: number;
  visibleCount: number;
  anchor: THREE.Vector3;
}

// ====================================================
// Props / Emits
// ====================================================

const props = withDefaults(defineProps<{
  pointcloudUrl: string;
  boxesUrl: string;
  nextPointcloudUrl?: string;
  nextBoxesUrl?: string;

  frameIndex: number;

  viewMode?: '3d' | 'bev';

  showTracks?: boolean;
  tracksUrl?: string;

  // 新增：目标聚焦
  selectedTrackId?: string;
  focusRequestId?: number;
}>(), {
  viewMode: '3d',
  showTracks: false,
  tracksUrl: '/twin-data/replay/tracks.json',
  selectedTrackId: '',
  focusRequestId: 0
});

const emit = defineEmits<{
  (e: 'frame-ready', url: string): void;

  (
    e: 'tracks-loaded',
    records: TrackRecord[]
  ): void;

  (
    e: 'focus-result',
    success: boolean,
    message: string
  ): void;
}>();

// ====================================================
// Vue 状态
// ====================================================

const containerRef = ref<HTMLElement | null>(null);

const loaded = ref(false);
const errorMessage = ref('');

const pointCount = ref(0);
const sourcePointCount = ref(0);

const objectCount = ref(0);
const visibleBoxCount = ref(0);

const tracks = ref<TrackRecord[]>([]);
const tracksLoaded = ref(false);
const displayedTrackCount = ref(0);

// ====================================================
// Three.js
// ====================================================

let scene: THREE.Scene | null = null;
let renderer: THREE.WebGLRenderer | null = null;

let camera: THREE.PerspectiveCamera | null = null;
let bevCamera: THREE.OrthographicCamera | null = null;

let controls: OrbitControls | null = null;

let currentCloud: THREE.Points | null = null;
let currentBoxes: THREE.Group | null = null;
let trackGroup: THREE.Group | null = null;

let animationId = 0;
let resizeObserver: ResizeObserver | null = null;

let disposed = false;
let requestId = 0;
let initialViewSet = false;

let activeView: '3d' | 'bev' = '3d';

let bevHalfHeight = 150;
let bevConfigured = false;

const view3dTarget = new THREE.Vector3();
const bevTarget = new THREE.Vector3();

let displayedFrameIndex = -1;
let displayedAnchor = new THREE.Vector3();

// 若点云正在加载，延后执行聚焦
let pendingFocusRequestId = 0;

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
  PEDESTRIAN: 0xff70bf,
  BICYCLE: 0xfacc15,
  CYCLIST: 0xfacc15,
  MOTORCYCLE: 0xfb923c
};

function getCategoryColor(category: string): number {
  return (
    categoryColors[category.toUpperCase()] ??
    0xff5333
  );
}

// ====================================================
// 点云数据缓存
// ====================================================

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
      median(valid.map(box => box.center[0])),
      median(valid.map(box => box.center[1])),
      median(valid.map(box => box.center[2]))
    );
  }

  const position = geometry.getAttribute('position');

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

function sanitizePointCloud(
  input: THREE.BufferGeometry,
  anchor: THREE.Vector3
): THREE.BufferGeometry {
  const positions = input.getAttribute('position');

  if (!positions) {
    throw new Error(
      'PLY 中没有 position 坐标属性'
    );
  }

  const filtered: number[] = [];

  for (let i = 0; i < positions.count; i++) {
    const x = positions.getX(i);
    const y = positions.getY(i);
    const z = positions.getZ(i);

    if (
      inDisplayRange(x, y, z, anchor)
    ) {
      filtered.push(x, y, z);
    }
  }

  if (!filtered.length) {
    throw new Error(
      '未找到有效点云，请检查 PLY / GT 坐标系'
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

async function fetchFrameData(
  pointcloudUrl: string,
  boxesUrl: string
): Promise<FrameData> {
  let rawGeometry: THREE.BufferGeometry | null = null;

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

    const boxes: GTBox[] =
      await response.json();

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
    frameCache.delete(key);
    throw error;
  });

  frameCache.set(key, promise);

  return promise;
}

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

// ====================================================
// Three.js 控制器
// ====================================================

function preventContextMenu(event: MouseEvent) {
  event.preventDefault();
}

function createControls(
  selectedCamera:
    THREE.PerspectiveCamera |
    THREE.OrthographicCamera
): OrbitControls {
  if (!renderer) {
    throw new Error(
      'Renderer 尚未初始化'
    );
  }

  const instance = new OrbitControls(
    selectedCamera,
    renderer.domElement
  );

  instance.enableDamping = true;
  instance.enablePan = true;
  instance.enableZoom = true;

  // BEV 不允许旋转
  instance.enableRotate =
    activeView === '3d';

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

    bevCamera.left =
      -bevHalfHeight * aspect;

    bevCamera.right =
      bevHalfHeight * aspect;

    bevCamera.top = bevHalfHeight;
    bevCamera.bottom = -bevHalfHeight;

    bevCamera.updateProjectionMatrix();
  }

  renderer.setSize(
    width,
    height,
    false
  );
}

function configureBevCamera(
  geometry: THREE.BufferGeometry
) {
  if (
    !bevCamera ||
    !containerRef.value
  ) {
    return;
  }

  geometry.computeBoundingBox();

  const bounds = geometry.boundingBox;
  if (!bounds) return;

  const center = new THREE.Vector3();
  const size = new THREE.Vector3();

  bounds.getCenter(center);
  bounds.getSize(size);

  const aspect = Math.max(
    containerRef.value.clientWidth /
      Math.max(
        containerRef.value.clientHeight,
        1
      ),
    0.1
  );

  bevHalfHeight = Math.max(
    40,
    size.y * 0.65,
    size.x * 0.65 / aspect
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

  if (
    activeView === 'bev' &&
    controls
  ) {
    controls.target.copy(center);
    controls.update();
  }
}

function switchViewMode() {
  if (
    !camera ||
    !bevCamera ||
    !renderer
  ) {
    return;
  }

  const nextMode =
    props.viewMode === 'bev'
      ? 'bev'
      : '3d';

  if (activeView === nextMode) {
    return;
  }

  if (controls) {
    if (activeView === '3d') {
      view3dTarget.copy(
        controls.target
      );
    } else {
      bevTarget.copy(
        controls.target
      );
    }

    controls.dispose();
  }

  activeView = nextMode;

  if (
    nextMode === 'bev' &&
    !bevConfigured
  ) {
    bevTarget.set(0, 0, 0);
  }

  controls = createControls(
    nextMode === 'bev'
      ? bevCamera
      : camera
  );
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
      '[DigitalTwin] 渲染失败:',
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

  camera.up.set(0, 0, 1);
  camera.position.set(
    100,
    -150,
    120
  );

  bevCamera =
    new THREE.OrthographicCamera(
      -150,
      150,
      150,
      -150,
      0.1,
      5000
    );

  bevCamera.up.set(0, 1, 0);

  bevCamera.position.set(
    0,
    0,
    500
  );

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

  trackGroup = new THREE.Group();
  scene.add(trackGroup);

  resizeObserver =
    new ResizeObserver(resize);

  resizeObserver.observe(
    containerRef.value
  );

  resize();
  animate();
}

// ====================================================
// GT 三维框
// ====================================================

function clearCurrentFrame() {
  if (!scene || !currentBoxes) return;

  if (currentCloud) {
    scene.remove(currentCloud);

    // 点云 geometry 由缓存持有
    currentCloud = null;
  }

  for (
    const child of [
      ...currentBoxes.children
    ]
  ) {
    currentBoxes.remove(child);

    if (
      child instanceof THREE.LineSegments
    ) {
      child.geometry.dispose();

      if (Array.isArray(child.material)) {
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
      color: getCategoryColor(
        item.category
      )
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

function setInitialView(
  geometry: THREE.BufferGeometry
) {
  if (!camera || !controls) return;

  geometry.computeBoundingBox();

  const bounds = geometry.boundingBox;
  if (!bounds) return;

  const center = new THREE.Vector3();
  const size = new THREE.Vector3();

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

  view3dTarget.copy(center);

  camera.position.set(
    center.x + distance * 0.7,
    center.y - distance * 0.8,
    center.z + distance * 0.55
  );

  camera.near = 0.1;
  camera.far = 3000;
  camera.updateProjectionMatrix();

  camera.lookAt(center);

  if (activeView === '3d') {
    controls.target.copy(center);
    controls.update();
  }

  configureBevCamera(geometry);
}

// ====================================================
// 目标轨迹
// ====================================================

function validTrackPoint(
  point: TrackPoint
): boolean {
  return (
    Number.isInteger(point.frame) &&
    point.frame >= 0 &&
    Array.isArray(point.center) &&
    point.center.length === 3 &&
    point.center.every(Number.isFinite)
  );
}

async function loadTracks() {
  try {
    const response = await fetch(
      props.tracksUrl
    );

    if (!response.ok) {
      throw new Error(
        `tracks.json 请求失败：HTTP ${response.status}`
      );
    }

    const data: unknown =
      await response.json();

    if (!Array.isArray(data)) {
      throw new Error(
        'tracks.json 格式不是数组'
      );
    }

    const valid =
      data.filter((item: any) =>
        typeof item.track_id === 'string' &&
        typeof item.category === 'string' &&
        Array.isArray(item.points)
      ) as TrackRecord[];

    if (disposed) return;

    tracks.value = valid;
    tracksLoaded.value = true;

    // 将实际轨迹数据发送给父组件，
    // 用于生成下拉菜单
    emit('tracks-loaded', valid);

    console.info(
      '[DigitalTwin] 轨迹加载完成:',
      valid.length
    );

    updateTrackView();
  } catch (error) {
    if (disposed) return;

    console.warn(
      '[DigitalTwin] 轨迹加载失败:',
      error
    );
  }
}

function clearTrackLines() {
  if (!trackGroup) return;

  for (
    const child of [
      ...trackGroup.children
    ]
  ) {
    trackGroup.remove(child);

    if (
      child instanceof THREE.Line ||
      child instanceof THREE.Mesh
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

  displayedTrackCount.value = 0;
}

function updateTrackView() {
  if (!trackGroup) return;

  clearTrackLines();

  trackGroup.visible =
    !!props.showTracks;

  if (
    !props.showTracks ||
    !tracksLoaded.value ||
    displayedFrameIndex < 0
  ) {
    return;
  }

  for (const track of tracks.value) {
    const history = track.points
      .filter(
        point =>
          validTrackPoint(point) &&
          point.frame <=
            displayedFrameIndex &&
          inDisplayRange(
            ...point.center,
            displayedAnchor
          )
      )
      .sort(
        (a, b) =>
          a.frame - b.frame
      );

    if (!history.length) continue;

    const color = getCategoryColor(
      track.category
    );

    // 历史轨迹线
    if (history.length >= 2) {
      const geometry =
        new THREE.BufferGeometry();

      geometry.setFromPoints(
        history.map(
          point =>
            new THREE.Vector3(
              point.center[0],
              point.center[1],
              point.center[2] + 0.15
            )
        )
      );

      const material =
        new THREE.LineBasicMaterial({
          color,
          transparent: true,
          opacity: 0.95,
          depthTest: false
        });

      const line = new THREE.Line(
        geometry,
        material
      );

      line.renderOrder = 2;
      line.userData.trackId =
        track.track_id;

      trackGroup.add(line);
    }

    const latest =
      history[history.length - 1];

    // 当前帧存在目标才画圆点
    if (
      latest.frame ===
      displayedFrameIndex
    ) {
      // 原半径 0.65 -> 0.30
      const markerGeometry =
        new THREE.SphereGeometry(
          0.30,
          8,
          8
        );

      const markerMaterial =
        new THREE.MeshBasicMaterial({
          color,
          depthTest: false
        });

      const marker = new THREE.Mesh(
        markerGeometry,
        markerMaterial
      );

      marker.position.set(
        latest.center[0],
        latest.center[1],
        latest.center[2] + 0.2
      );

      marker.renderOrder = 3;
      marker.userData.trackId =
        track.track_id;

      trackGroup.add(marker);
    }

    displayedTrackCount.value++;
  }
}

// ====================================================
// 新增：目标聚焦
// ====================================================

function focusOnTrack(): boolean {
  if (
    !camera ||
    !bevCamera ||
    !controls
  ) {
    emit(
      'focus-result',
      false,
      '相机尚未初始化'
    );
    return false;
  }

  const track = tracks.value.find(
    item =>
      item.track_id ===
      props.selectedTrackId
  );

  if (!track) {
    emit(
      'focus-result',
      false,
      '没有找到选中的目标'
    );
    return false;
  }

  // 只使用当前帧的目标位置
  const point = track.points.find(
    item =>
      item.frame ===
      displayedFrameIndex &&
      validTrackPoint(item)
  );

  if (!point) {
    emit(
      'focus-result',
      false,
      '该目标在当前帧没有位置数据'
    );
    return false;
  }

  const target = new THREE.Vector3(
    ...point.center
  );

  if (activeView === 'bev') {
    // BEV：保持正上方俯视，仅改变中心和缩放
    bevTarget.copy(target);

    bevCamera.position.set(
      target.x,
      target.y,
      target.z + 500
    );

    bevCamera.up.set(0, 1, 0);

    bevCamera.lookAt(target);

    // 适度放大目标周围区域
    bevCamera.zoom = 3.0;
    bevCamera.updateProjectionMatrix();

    controls.target.copy(target);
    controls.update();
  } else {
    // 3D：保持当前观察方向，移动到目标附近
    const direction =
      new THREE.Vector3().subVectors(
        camera.position,
        controls.target
      );

    // 避免原始相机距离过大，
    // 聚焦后仍看不到选中目标
    if (direction.lengthSq() < 0.001) {
      direction.set(1, -1, 0.8);
    }

    direction.normalize().multiplyScalar(
      45
    );

    // 稍微确保有俯视高度
    if (direction.z < 10) {
      direction.z = 15;
    }

    camera.position.copy(target).add(
      direction
    );

    view3dTarget.copy(target);

    controls.target.copy(target);
    camera.lookAt(target);
    controls.update();
  }

  emit(
    'focus-result',
    true,
    `已聚焦 ${track.category} · ` +
      track.track_id.slice(0, 12)
  );

  return true;
}

// 处理用户点击聚焦按钮的请求
function handleFocusRequest() {
  if (!props.focusRequestId) return;

  // 若正在加载下一帧，先保存请求
  if (
    displayedFrameIndex !==
    props.frameIndex
  ) {
    pendingFocusRequestId =
      props.focusRequestId;
    return;
  }

  pendingFocusRequestId = 0;

  focusOnTrack();
}

// ====================================================
// 显示指定帧
// ====================================================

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

  const requestedBoxesUrl =
    props.boxesUrl;

  const requestedFrameIndex =
    props.frameIndex;

  errorMessage.value = '';

  try {
    const data = await getFrameData(
      requestedUrl,
      requestedBoxesUrl
    );

    // 丢弃快速拖动时过期的请求
    if (
      disposed ||
      ticket !== requestId ||
      !scene ||
      !currentBoxes
    ) {
      return;
    }

    clearCurrentFrame();

    currentCloud = new THREE.Points(
      data.geometry,
      pointMaterial
    );

    currentCloud.frustumCulled = false;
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
      data.geometry
        .getAttribute('position')
        .count;

    sourcePointCount.value =
      data.sourceCount;

    objectCount.value =
      data.boxes.length;

    visibleBoxCount.value =
      data.visibleCount;

    if (!initialViewSet) {
      setInitialView(data.geometry);
      initialViewSet = true;
    }

    displayedFrameIndex =
      requestedFrameIndex;

    displayedAnchor.copy(
      data.anchor
    );

    loaded.value = true;

    updateTrackView();

    emit(
      'frame-ready',
      requestedUrl
    );

    preloadNextFrame();

    // 若有待执行的聚焦请求，
    // 等这一帧真正显示后再聚焦
    if (
      pendingFocusRequestId > 0 &&
      pendingFocusRequestId ===
        props.focusRequestId &&
      displayedFrameIndex ===
        props.frameIndex
    ) {
      pendingFocusRequestId = 0;
      focusOnTrack();
    }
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
  }
}

// ====================================================
// 生命周期与监听
// ====================================================

onMounted(() => {
  initializeScene();

  void loadTracks();
  void loadFrame();

  if (props.viewMode === 'bev') {
    switchViewMode();
  }
});

watch(
  () => [
    props.pointcloudUrl,
    props.boxesUrl,
    props.frameIndex
  ],
  () => {
    void loadFrame();
  }
);

watch(
  () => props.viewMode,
  () => {
    switchViewMode();
  }
);

watch(
  () => props.showTracks,
  () => {
    updateTrackView();
  }
);

watch(
  () => props.focusRequestId,
  () => {
    handleFocusRequest();
  }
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

  clearTrackLines();
  clearCurrentFrame();

  if (trackGroup && scene) {
    scene.remove(trackGroup);
  }

  for (
    const promise of
    frameCache.values()
  ) {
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
  trackGroup = null;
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
