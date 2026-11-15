"""Weather video reconstruction: presentation.scene."""
import cv2
import numpy as np
from app.reconstruction.replay.render import color
from app.reconstruction.presentation.cameras import camera_pose, choose_target, fit_transform
from app.reconstruction.presentation.ground import attach_surface
from app.reconstruction.presentation.appearance import visual_kind


class PresentationScene:

    def __init__(self, env, scenario, config, surface_path, surface_bounds, road_model=None):
        from panda3d.core import AmbientLight, DirectionalLight, PerspectiveLens
        from metadrive.engine.asset_loader import AssetLoader
        (self.env, self.config) = (env, config)
        self.urban = config.get('visual_style') == 'urban'
        self.scenery_context = None
        self.track_metadata = {
            key: track['metadata']
            for (key, track) in scenario['tracks'].items()
        }
        self.event_targets = set(scenario['metadata'].get('event_target_ids', []))
        self.extrapolated_frames = {
            key: set(track['metadata'].get('extrapolated_frame_indices', []))
            for (key, track) in scenario['tracks'].items()
        }
        (self.decorated, self.views) = ({}, {})
        points = np.concatenate(
            [t['state']['position'][t['state']['valid'], :2] for t in scenario['tracks'].values()])
        self.bounds = [points.min(axis=0) - 4, points.max(axis=0) + 4]
        self.framing = None
        if config.get('framing_mode') == 'automatic':
            from app.reconstruction.presentation.framing import AutomaticFraming
            times = scenario['metadata']['ts']
            fps = 1 / np.median(np.diff(times)) if len(times) > 1 else 30.0
            self.framing = AutomaticFraming(scenario, fps, config)
        self.last_camera_state = {}
        self._render_warm = True
        env.engine.render.clearLight()
        ambient = AmbientLight('reconstruction_ambient')
        ambient.setColor((0.6, 0.6, 0.65, 1))
        sun = DirectionalLight('reconstruction_sun')
        sun.setColor((0.75, 0.72, 0.67, 1))
        sun_node = env.engine.render.attachNewNode(sun)
        sun_node.setHpr(-35, -55, 0)
        env.engine.render.setLight(env.engine.render.attachNewNode(ambient))
        env.engine.render.setLight(sun_node)
        if self.urban:
            from app.reconstruction.presentation.materials import lighting
            lighting(env.engine, self.bounds)
        for plane in env.engine.render.findAllMatches('**/diagnostic_ground'):
            plane.setColor(0.27, 0.3, 0.33, 1)
        if road_model is not None:
            from app.reconstruction.road.render import attach_road
            for pattern in ('**/diagnostic_ground', '**/experimental_5m_grid_not_lanes'):
                for node in env.engine.render.findAllMatches(pattern):
                    node.hide()
            if self.urban:
                from app.reconstruction.road.urban_render import attach_urban_road
                (self.surface,
                 self.scenery_context) = attach_urban_road(env.engine, road_model, scenario,
                                                           self.framing)
            else:
                self.surface = attach_road(env.engine, road_model)
        else:
            self.surface = attach_surface(env.engine, surface_path, surface_bounds)
        needed = set()
        for (ident, track) in scenario['tracks'].items():
            s = track['state']
            first = int(np.flatnonzero(s['valid'])[0])
            needed.add(
                visual_kind(self.track_metadata[ident],
                            [s[k][first] for k in ('width', 'length', 'height')], self.urban))
        self.templates = {}
        for kind in needed:
            directory = {
                'truck': 'truck',
                'bus': 'truck',
                'suv': 'lada',
                'car': '130' if self.urban else 'ferra'
            }[kind]
            if kind == 'bus':
                from app.reconstruction.presentation.appearance import bus_template
                body = bus_template()
            else:
                body = env.engine.loader.loadModel(
                    AssetLoader.file_path('models', directory, 'vehicle.gltf'))
            tire = env.engine.loader.loadModel(
                AssetLoader.file_path('models', directory, 'right_tire_front.gltf'))
            if body.isEmpty() or tire.isEmpty():
                raise RuntimeError('Local MetaDrive vehicle meshes are unavailable')
            self.templates[kind] = (body, tire)
        for (name, width, height) in (('oblique', 1280, 720), ('overview', 640, 360), ('follow',
                                                                                       640, 360)):
            buffer = env.engine.win.makeTextureBuffer('reconstruction_' + name, width, height)
            buffer.setClearColor((0.12, 0.15, 0.18, 1))
            if self.urban:
                buffer.setClearColor((0.68, 0.76, 0.81, 1))
            lens = PerspectiveLens()
            lens.setFov(60)
            lens.setAspectRatio(width / height)
            lens.setNearFar(0.1, 1000)
            camera = env.engine.makeCamera(buffer, lens=lens)
            camera.reparentTo(env.engine.render)
            self.views[name] = (buffer, camera)
        self.update([], config['preferred_track_id'])

    @staticmethod
    def _fitted_copy(template, parent, low, high):
        model = template.copyTo(parent)
        original = template.getTightBounds()
        (scale, offset) = fit_transform(original[0], original[1], low, high)
        model.setScale(*map(float, scale))
        model.setPos(*map(float, offset))
        model.setTwoSided(True)
        return model

    def decorate(self):
        actors = self.env.engine.video_replay_manager.actors
        for ident in list(self.decorated):
            if ident not in actors or self.decorated[ident][0] is not actors[ident]:
                self.decorated.pop(ident)
        for (ident, actor) in actors.items():
            if ident in self.decorated:
                continue
            for node in actor.origin.findAllMatches('**/box.egg'):
                node.hide()
            for node in actor.origin.findAllMatches('**/motion_heading'):
                node.hide()
            (width, length, height) = (actor.WIDTH, actor.LENGTH, actor.HEIGHT)
            metadata = self.track_metadata[ident]
            kind = visual_kind(metadata, [width, length, height], self.urban)
            if self.urban:
                actor.origin.setColor(1, 1, 1, 1)
            (body_template, tire_template) = self.templates[kind]
            assembly = actor.origin.attachNewNode('generic_' + kind + '_visual')
            body = self._fitted_copy(body_template, assembly,
                                     [-width / 2, -length / 2, -0.4 * height],
                                     [width / 2, length / 2, height / 2])
            if self.urban:
                from app.reconstruction.presentation.appearance import prepare_body
                prepare_body(body, ident, kind)
            else:
                (b, g, r) = color(int(ident))
                body.setColor(r / 255, g / 255, b / 255, 1)
            if ident in self.event_targets:
                body.setColor(1.0, 0.68, 0.12, 1.0)
                self.highlight_target(actor, width, length, height)
            (radius, thickness) = (0.18 * height, 0.12 * width)
            for side in (-1, 1):
                for along in (-1, 1):
                    center = np.array([
                        side * (width / 2 - thickness / 2), along * length * 0.3,
                        radius - height / 2
                    ])
                    extent = np.array([thickness / 2, radius, radius])
                    tire = self._fitted_copy(tire_template, assembly, center - extent,
                                             center + extent)
                    tire.setColor(0.13, 0.13, 0.14, 1)
            if self.urban:
                assembly.clearModelNodes()
                assembly.flattenStrong()
            for tag in actor.origin.findAllMatches('**/video_id_*'):
                tag.setLightOff()
                label = metadata.get('dimension_source_label')
                if label:
                    tag.node().setText('#' + ident + ' ' + label)
                    tag.setScale(0.45)
            (low, high) = assembly.getTightBounds(actor.origin)
            extent = np.array(high) - np.array(low)
            if not np.allclose(extent, [width, length, height], atol=0.0001):
                raise ValueError(
                    'Generic visual model does not match the fixed estimated dimensions')
            self.decorated[ident] = (actor, assembly)
            if self.urban:
                continue
            from panda3d.core import GeomVertexData, GeomVertexFormat, GeomVertexWriter, GeomTriangles, Geom, GeomNode, TransparencyAttrib
            data = GeomVertexData('contact_shadow', GeomVertexFormat.getV3(), Geom.UHStatic)
            vertex = GeomVertexWriter(data, 'vertex')
            vertex.addData3f(0, 0, -height / 2 + 0.025)
            steps = 32
            for angle in np.linspace(0, 2 * np.pi, steps, endpoint=False):
                vertex.addData3f(float(np.cos(angle) * width * 0.55),
                                 float(np.sin(angle) * length * 0.52), -height / 2 + 0.025)
            triangles = GeomTriangles(Geom.UHStatic)
            for i in range(steps):
                triangles.addVertices(0, i + 1, (i + 1) % steps + 1)
            geometry = Geom(data)
            geometry.addPrimitive(triangles)
            node = GeomNode('contact_shadow')
            node.addGeom(geometry)
            shadow = actor.origin.attachNewNode(node)
            shadow.setColor(0, 0, 0, 0.22)
            shadow.setTransparency(TransparencyAttrib.MAlpha)
            shadow.setLightOff()
            shadow.setDepthWrite(False)
            shadow.setTwoSided(True)

    @staticmethod
    def highlight_target(actor, width, length, height):
        """Add a visual-only outline; the measured chassis stays untouched."""
        from panda3d.core import LineSegs
        outline = LineSegs('event_target_outline')
        outline.setColor(1.0, 0.76, 0.16, 1.0)
        outline.setThickness(2.5)
        for z in (-height / 2, height / 2):
            points = [(-width / 2, -length / 2, z), (width / 2, -length / 2, z),
                      (width / 2, length / 2, z), (-width / 2, length / 2, z)]
            outline.moveTo(*points[-1])
            for point in points:
                outline.drawTo(*point)
        for x in (-width / 2, width / 2):
            for y in (-length / 2, length / 2):
                outline.moveTo(x, y, -height / 2)
                outline.drawTo(x, y, height / 2)
        actor.origin.attachNewNode(outline.create()).setLightOff()

    def update(self, actors, preferred, zoom=1.0, orbit=0.0):
        self.decorate()
        for (ident, actor) in self.env.engine.video_replay_manager.actors.items():
            label = self.track_metadata[ident].get('dimension_source_label')
            if label:
                suffix = ' EXT' if self.env.engine.episode_step in self.extrapolated_frames[
                    ident] else ''
                for tag in actor.origin.findAllMatches('**/video_id_*'):
                    tag.node().setText('#' + ident + ' ' + label + suffix)
        locked_target = str(preferred) in self.event_targets
        target = choose_target(actors, preferred, strict=locked_target)
        target_missing = locked_target and target is None
        index = max(0, self.env.engine.episode_step)
        automatic = not locked_target and self.framing is not None and (not any(
            (a['track_id'] == preferred for a in actors)))
        if automatic:
            target = self.framing.target(actors, index) or target
        if self.urban:
            for (ident, actor) in self.env.engine.video_replay_manager.actors.items():
                for tag in actor.origin.findAllMatches('**/video_id_*'):
                    tag.node().setText(('EVENT #' if ident in self.event_targets else '#') + ident)
                    tag.setScale(0.32)
                    tag.show() if ident in self.event_targets or (
                        target and int(ident) == target['track_id']) else tag.hide()
        previous_views = self.last_camera_state.get('views', {})
        self.last_camera_state = {'automatic': automatic, 'frame_index': int(index),
                                  'event_target_missing': target_missing, 'views': {}}
        for (mode, (_, camera)) in self.views.items():
            if target_missing and mode != 'overview' and mode in previous_views:
                self.last_camera_state['views'][mode] = previous_views[mode]
                continue
            if automatic and mode in ('oblique', 'overview'):
                (eye, look) = self.framing.pose(mode, index, actors, zoom, orbit)
            else:
                (eye, look) = camera_pose(mode, target, self.bounds, self.config, zoom, orbit)
            camera.setPos(*map(float, eye))
            if mode == 'overview' or target is None:
                camera.setHpr(0, -90, 0)
            else:
                camera.lookAt(*map(float, look))
            self.last_camera_state['views'][mode] = {
                'eye_m': eye.tolist(),
                'look_at_m': look.tolist()
            }
        return target

    def images(self):
        engine = self.env.engine
        engine.graphicsEngine.renderFrame()
        if self._render_warm:
            engine.graphicsEngine.renderFrame()
            self._render_warm = False
        from panda3d.core import Texture
        result = {}
        for (mode, (buffer, _)) in self.views.items():
            texture = buffer.getScreenshot()
            dtype = np.float32 if texture.getComponentType() == Texture.T_float else np.uint8
            pixels = np.frombuffer(texture.getRamImageAs('RGB'), dtype)
            rgb = pixels.reshape(texture.getYSize(), texture.getXSize(), 3)[::-1]
            if dtype == np.float32:
                rgb = np.clip(rgb * 255, 0, 255).astype(np.uint8)
            result[mode] = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        return result
