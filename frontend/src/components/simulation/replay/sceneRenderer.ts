import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import type { SimulationPlayback, ReplayVehicle } from '../../../types/eventSimulation'
import type { VehiclePose } from './kinematics'

export type CameraPreset = 'oblique' | 'overview' | 'follow'

/** Presentation only: the renderer never edits reconstructed positions or headings. */
export function createReplayScene(host: HTMLElement, data: SimulationPlayback, onSelect: (id: string) => void) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'low-power' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75))
  renderer.setClearColor('#17232e')
  renderer.shadowMap.enabled = data.vehicles.length < 65
  renderer.shadowMap.type = THREE.PCFSoftShadowMap
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.domElement.setAttribute('aria-label', '可旋转缩放的事件三维场景，点击车辆选择分析目标')
  renderer.domElement.setAttribute('role', 'img')
  host.appendChild(renderer.domElement)
  const scene = new THREE.Scene()
  scene.background = new THREE.Color('#17232e')
  const camera = new THREE.PerspectiveCamera(42, 1, .1, 5000)
  const controls = new OrbitControls(camera, renderer.domElement)
  controls.enableDamping = true
  controls.dampingFactor = .12
  controls.maxPolarAngle = Math.PI / 2 - .025
  controls.minDistance = 3
  const low = data.bounds_m[0], high = data.bounds_m[1]
  const center = new THREE.Vector3((low[0] + high[0]) / 2, 0, -(low[1] + high[1]) / 2)
  const span = Math.max(high[0] - low[0], high[1] - low[1], 20)
  controls.maxDistance = span * 5
  scene.add(new THREE.HemisphereLight('#deeeff', '#747a6a', 2.5))
  const sun = new THREE.DirectionalLight('#fff5df', 3)
  sun.position.copy(center).add(new THREE.Vector3(-span * .4, span, span * .3))
  sun.target.position.copy(center)
  sun.castShadow = true
  sun.shadow.mapSize.set(1024, 1024)
  Object.assign(sun.shadow.camera, { left: -span, right: span, top: span, bottom: -span, far: span * 4 })
  sun.shadow.bias = -.001
  scene.add(sun, sun.target)
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(span * 5, span * 5),
    new THREE.MeshStandardMaterial({ color: '#68766e', roughness: 1 }))
  ground.rotation.x = -Math.PI / 2
  ground.position.copy(center); ground.position.y = -.045
  ground.receiveShadow = true
  scene.add(ground)

  function surface(rectangles: number[][], color: string, height: number) {
    if (!rectangles.length) return
    const vertices: number[] = []
    for (const [x1, y1, x2, y2] of rectangles) {
      vertices.push(x1,height,-y1, x2,height,-y1, x2,height,-y2,
        x1,height,-y1, x2,height,-y2, x1,height,-y2)
    }
    const geometry = new THREE.BufferGeometry()
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3))
    geometry.computeVertexNormals()
    const mesh = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ color, roughness: .95, side: THREE.DoubleSide }))
    mesh.receiveShadow = true; scene.add(mesh)
  }
  surface(data.road.surfaces, '#434d56', 0)
  for (const layer of data.road.context) surface(layer.rectangles,
    layer.kind === 'image_supported_green' ? '#59775e' : '#8b9294', .008)
  const grid = new THREE.GridHelper(Math.ceil(span / 5) * 10, Math.ceil(span / 5) * 2, '#95b2bd', '#698390')
  grid.position.copy(center); grid.position.y = .012; grid.visible = false
  const gridMaterial = grid.material as THREE.Material
  gridMaterial.transparent = true; gridMaterial.opacity = .15
  scene.add(grid)

  const cars = new Map<string, THREE.Group>(), outlines = new Map<string, THREE.LineSegments>()
  const box = new THREE.BoxGeometry(1, 1, 1), wheel = new THREE.CylinderGeometry(1, 1, 1, 12)
  const tire = new THREE.MeshStandardMaterial({ color: '#171e25', roughness: .9 })
  const glass = new THREE.MeshStandardMaterial({ color: '#213948', metalness: .2, roughness: .25 })
  function vehicleModel(vehicle: ReplayVehicle, index: number) {
    const { width: w, length: l, height: h } = vehicle.dimensions_m
    const root = new THREE.Group()
    root.userData.vehicleId = vehicle.id
    const palette = ['#c1d1dc', '#7b9fae', '#bbc6bb', '#d0c2af', '#9aabc1']
    const paint = new THREE.MeshStandardMaterial({ color: vehicle.is_event_target ? '#ecc264' : palette[index % palette.length], metalness: .25, roughness: .42 })
    const add = (x: number, y: number, z: number, sx: number, sy: number, sz: number, material: THREE.Material) => {
      const part = new THREE.Mesh(box, material)
      part.position.set(x, y, z); part.scale.set(sx, sy, sz)
      part.castShadow = true; part.receiveShadow = true; root.add(part)
    }
    const large = vehicle.class_name === 'truck' || vehicle.class_name === 'bus'
    add(0, h * .32, 0, l, h * .44, w, paint)
    add(large ? -l * .12 : -l * .06, h * .72, 0, l * (large ? .68 : .53), h * .55, w * .88, paint)
    add(l * (large ? .225 : .205), h * .75, 0, .035, h * .3, w * .78, glass)
    if (!large) for (const side of [-1, 1]) add(-l * .065, h * .75, side * w * .447, l * .43, h * .28, .025, glass)
    if (data.vehicles.length < 80) for (const x of [-.31, .31]) for (const z of [-.46, .46]) {
      const part = new THREE.Mesh(wheel, tire)
      const radius = Math.min(h * .19, w * .21)
      part.rotation.x = Math.PI / 2; part.scale.set(radius, w * .12, radius)
      part.position.set(x * l, radius, z * w); root.add(part)
    }
    const outline = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(l + .12, h + .12, w + .12)),
      new THREE.LineBasicMaterial({ color: vehicle.is_event_target ? '#ffd66f' : '#72dcf3' }))
    outline.position.y = h / 2; outline.visible = vehicle.is_event_target
    root.add(outline); outlines.set(vehicle.id, outline)
    const labelCanvas = document.createElement('canvas')
    labelCanvas.width = 256; labelCanvas.height = 64
    const ctx = labelCanvas.getContext('2d')!
    ctx.fillStyle = '#102332df'; ctx.fillRect(0, 0, 256, 64)
    ctx.font = '600 29px sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'
    ctx.fillStyle = vehicle.is_event_target ? '#ffdb87' : '#e5f1fa'
    ctx.fillText(`${vehicle.is_event_target ? 'EVENT · ' : ''}#${vehicle.id}`, 128, 34)
    const label = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(labelCanvas), depthTest: false }))
    label.position.y = h + .9; label.scale.set(3.6, .9, 1); root.add(label)
    root.visible = false; cars.set(vehicle.id, root); scene.add(root)
  }
  data.vehicles.forEach(vehicleModel)
  const trajectory = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: '#7cdbed', transparent: true, opacity: .65 }))
  scene.add(trajectory)
  const measure = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineDashedMaterial({ color: '#ffde93', dashSize: .65, gapSize: .3 }))
  scene.add(measure)
  let dirty = true, disposed = false, preset: CameraPreset = 'oblique', selected = '', following: VehiclePose | null = null
  function resetView(next: CameraPreset = 'oblique') {
    preset = next
    const target = next === 'follow' && following ? new THREE.Vector3(following.x, 0, -following.y) : center
    controls.target.copy(target)
    const distance = next === 'follow' ? 18 : span * .85 / Math.max(.55, camera.aspect)
    camera.position.copy(target).add(next === 'overview'
      ? new THREE.Vector3(0, distance * 1.8, .01) : new THREE.Vector3(distance * .7, distance * .9, distance))
    controls.update(); dirty = true
  }
  function select(id: string) {
    selected = id
    const positions: number[] = []
    const vehicle = data.vehicles.find(v => v.id === id)
    if (vehicle) for (let i = 1; i < vehicle.samples.length; i++) {
      const a = vehicle.samples[i - 1], b = vehicle.samples[i]
      if (a && b && data.times[i] - data.times[i - 1] <= .5) positions.push(a[0], .035, -a[1], b[0], .035, -b[1])
    }
    trajectory.geometry.dispose(); trajectory.geometry = new THREE.BufferGeometry()
    trajectory.geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
    for (const vehicle of data.vehicles) outlines.get(vehicle.id)!.visible = vehicle.is_event_target || vehicle.id === id
    dirty = true
  }
  function update(poses: VehiclePose[], id: string, otherId: string) {
    if (id !== selected) select(id)
    for (const root of cars.values()) root.visible = false
    for (const pose of poses) {
      const root = cars.get(pose.vehicle.id)!
      root.visible = true; root.position.set(pose.x, 0, -pose.y); root.rotation.y = pose.heading
    }
    const target = poses.find(p => p.vehicle.id === id) || null
    if (preset === 'follow' && target) {
      const next = new THREE.Vector3(target.x, 0, -target.y)
      camera.position.add(next.clone().sub(controls.target)); controls.target.copy(next)
    }
    following = target
    const other = poses.find(p => p.vehicle.id === otherId)
    measure.visible = !!target && !!other
    measure.geometry.dispose(); measure.geometry = new THREE.BufferGeometry()
    if (target && other) {
      measure.geometry.setFromPoints([new THREE.Vector3(target.x, .35, -target.y), new THREE.Vector3(other.x, .35, -other.y)])
      measure.computeLineDistances()
    }
    dirty = true
  }
  const observer = new ResizeObserver(() => {
    const { width, height } = host.getBoundingClientRect()
    if (!width || !height) return
    renderer.setSize(width, height, false); camera.aspect = width / height; camera.updateProjectionMatrix(); dirty = true
  })
  observer.observe(host)
  controls.addEventListener('change', () => { dirty = true })
  // Manual orbit releases follow mode so a user can inspect a stable free view.
  controls.addEventListener('start', () => { preset = 'oblique' })
  const raycaster = new THREE.Raycaster(), pointer = new THREE.Vector2()
  let down = [0, 0]
  const pointerDown = (e: PointerEvent) => { down = [e.clientX, e.clientY] }
  const pointerUp = (e: PointerEvent) => {
    if (e.button !== 0 || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return
    const rect = renderer.domElement.getBoundingClientRect()
    pointer.set((e.clientX - rect.left) / rect.width * 2 - 1, -(e.clientY - rect.top) / rect.height * 2 + 1)
    raycaster.setFromCamera(pointer, camera)
    for (const hit of raycaster.intersectObjects([...cars.values()], true)) {
      let object: THREE.Object3D | null = hit.object
      while (object && !object.userData.vehicleId) object = object.parent
      if (object && object.visible) { onSelect(object.userData.vehicleId); break }
    }
  }
  renderer.domElement.addEventListener('pointerdown', pointerDown)
  renderer.domElement.addEventListener('pointerup', pointerUp)
  let frame = 0
  function animate() {
    if (disposed) return
    frame = requestAnimationFrame(animate)
    if (document.hidden) return
    const changed = controls.update()
    if (dirty || changed) { renderer.render(scene, camera); dirty = false }
  }
  resetView(); animate()
  return { update, resetView,
    toggleGrid(visible: boolean) { grid.visible = visible; dirty = true },
    dispose() {
      disposed = true; cancelAnimationFrame(frame); observer.disconnect(); controls.dispose()
      renderer.domElement.removeEventListener('pointerdown', pointerDown)
      renderer.domElement.removeEventListener('pointerup', pointerUp)
      const geometries = new Set<THREE.BufferGeometry>(), materials = new Set<THREE.Material>(), textures = new Set<THREE.Texture>()
      scene.traverse(object => {
        const item = object as THREE.Mesh
        if (item.geometry) geometries.add(item.geometry)
        if (item.material) for (const material of Array.isArray(item.material) ? item.material : [item.material]) {
          materials.add(material)
          const map = (material as THREE.MeshStandardMaterial).map
          if (map) textures.add(map)
        }
      })
      geometries.forEach(g => g.dispose()); materials.forEach(m => m.dispose()); textures.forEach(t => t.dispose())
      sun.shadow.dispose(); renderer.dispose(); renderer.forceContextLoss(); renderer.domElement.remove()
    },
  }
}
