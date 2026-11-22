"""Weather video reconstruction: replay.runtime."""
import numpy as np


def open_replay(scenario, fps, render):
    from metadrive.engine.asset_loader import AssetLoader
    if AssetLoader.should_update_asset():
        raise RuntimeError(
            'Existing MetaDrive assets are missing/outdated; automatic downloading is disabled')
    from panda3d.core import loadPrcFileData
    loadPrcFileData(
        'video_to_sim',
        'audio-library-name null\nconsole-signal-handler 0\nnotify-level warning\nmodel-cache-dir')
    from metadrive.envs.base_env import BaseEnv
    from metadrive.manager.base_manager import BaseManager
    from metadrive.manager.agent_manager import VehicleAgentManager
    from metadrive.component.vehicle.vehicle_type import VaryingDynamicsBoundingBoxVehicle

    class FixedReplayManager(BaseManager):

        def __init__(self):
            super().__init__()
            self.actors = {}

        def reset(self):
            self.apply(0)

        def before_step(self):
            self.apply(self.episode_step)
            return {}

        def apply(self, index):
            for (ident, track) in scenario['tracks'].items():
                state = track['state']
                valid = index < scenario['length'] and state['valid'][index]
                if not valid:
                    if ident in self.actors:
                        self.clear_objects([self.actors.pop(ident).id], force_destroy=True)
                    continue
                if ident not in self.actors:
                    (width, length,
                     height) = [float(state[k][index]) for k in ('width', 'length', 'height')]
                    self.actors[ident] = self.spawn_object(
                        VaryingDynamicsBoundingBoxVehicle,
                        name='video_' + ident,
                        position=state['position'][index].tolist(),
                        heading=float(state['heading'][index]),
                        vehicle_config={
                            'width': width,
                            'length': length,
                            'height': height,
                            'navigation_module': None,
                            'enable_reverse': False,
                            'show_navi_mark': False,
                            'show_dest_mark': False,
                            'random_color': False
                        })
                    from app.reconstruction.replay.render import color
                    (b, g, r) = color(ident)
                    self.actors[ident].origin.setColor(r / 255, g / 255, b / 255, 1)
                    if render:
                        from panda3d.core import TextNode, LineSegs
                        label = TextNode('video_id_' + ident)
                        label.setText('#' + ident)
                        label.setAlign(TextNode.ACenter)
                        label.setTextColor(1, 1, 1, 1)
                        tag = self.actors[ident].origin.attachNewNode(label)
                        tag.setPos(0, 0, height / 2 + 0.3)
                        tag.setScale(0.7)
                        tag.setBillboardPointEye()
                        arrow = LineSegs('motion_heading')
                        arrow.setColor(1, 1, 1, 1)
                        arrow.setThickness(2)
                        roof = height / 2 + 0.02
                        arrow.moveTo(0, -length * 0.3, roof)
                        arrow.drawTo(0, length * 0.35, roof)
                        arrow.drawTo(-width * 0.18, length * 0.12, roof)
                        arrow.moveTo(0, length * 0.35, roof)
                        arrow.drawTo(width * 0.18, length * 0.12, roof)
                        self.actors[ident].origin.attachNewNode(arrow.create())
                actor = self.actors[ident]
                actor.set_position(state['position'][index].tolist())
                actor.set_heading_theta(float(state['heading'][index]))
                actor.set_static(True)
                actor.set_velocity([0.0, 0.0])
                actor.set_angular_velocity(0.0)

    class EmptyAgentManager(VehicleAgentManager):

        def before_step(self):
            return {}

        def after_step(self):
            return {}

    class VideoReplayEnv(BaseEnv):

        def _get_observations(self):
            return {}

        def _get_agent_manager(self):
            return EmptyAgentManager({})

        def setup_engine(self):
            super().setup_engine()
            self.engine.register_manager('video_replay_manager', FixedReplayManager())

        def reset_sensors(self):
            if self.main_camera is not None:
                self.main_camera.stop_track(False)
                self.main_camera.run_task = False
            self.engine.taskMgr.step()

    config = {
        'use_render': False,
        'image_observation': render,
        'is_multi_agent': True,
        'num_agents': -1,
        'agent_configs': {},
        'sensors': {
            'main_camera': ('MainCamera', 960, 720)
        } if render else {},
        'window_size': (960, 720),
        'show_interface': False,
        'show_logo': False,
        'show_fps': False,
        'show_skybox': False,
        'show_terrain': False,
        'multi_thread_render': False,
        'physics_world_step_size': 1 / fps,
        'decision_repeat': 1,
        'log_level': 40,
        'vehicle_config': {
            'navigation_module': None,
            'lidar': {
                'num_lasers': 0
            },
            'side_detector': {
                'num_lasers': 0
            },
            'lane_line_detector': {
                'num_lasers': 0
            }
        }
    }
    env = VideoReplayEnv(config)
    try:
        env.reset(seed=0)
        if render:
            from panda3d.core import CardMaker
            maker = CardMaker('diagnostic_ground')
            maker.setFrame(-120, 120, -120, 120)
            ground = env.engine.render.attachNewNode(maker.generate())
            ground.setP(-90)
            ground.setZ(-0.02)
            ground.setColor(0.19, 0.23, 0.27, 1)
            ground.setLightOff()
            ground.setTwoSided(True)
            points = np.concatenate([
                t['state']['position'][t['state']['valid'], :2]
                for t in scenario['tracks'].values()
            ])
            (low, high) = (points.min(axis=0) - 4, points.max(axis=0) + 4)
            from panda3d.core import LineSegs
            grid = LineSegs('experimental_5m_grid_not_lanes')
            grid.setColor(0.32, 0.36, 0.4, 1)
            for x in np.arange(np.ceil(low[0] / 5) * 5, high[0], 5):
                grid.moveTo(float(x), float(low[1]), 0.01)
                grid.drawTo(float(x), float(high[1]), 0.01)
            for y in np.arange(np.ceil(low[1] / 5) * 5, high[1], 5):
                grid.moveTo(float(low[0]), float(y), 0.01)
                grid.drawTo(float(high[0]), float(y), 0.01)
            env.engine.render.attachNewNode(grid.create())
            center = (low + high) / 2
            extent = max(high - low)
            from metadrive.utils.coordinates_shift import panda_vector
            camera_pos = panda_vector([center[0], center[1] - extent * 0.7], extent * 1.1)
            target = panda_vector(center, 0)
            env.engine.camera.setPos(*camera_pos)
            env.engine.camera.lookAt(*target)
            from panda3d.core import PerspectiveLens
            env.engine.render.setShaderOff()
            env.engine.render.setLightOff()
            buffer = env.engine.win.makeTextureBuffer('video_replay_view', 960, 720)
            buffer.setClearColor((0.12, 0.15, 0.18, 1))
            lens = PerspectiveLens()
            lens.setFov(65)
            lens.setAspectRatio(960 / 720)
            lens.setNearFar(0.1, 1000)
            view = env.engine.makeCamera(buffer, lens=lens)
            view.reparentTo(env.engine.render)
            view.setPos(*camera_pos)
            view.lookAt(*target)
            env.video_replay_buffer = buffer
        return env
    except BaseException:
        env.close()
        raise


def read_actors(env, scenario, index):
    result = []
    expected_ids = {
        key
        for (key, track) in scenario['tracks'].items() if track['state']['valid'][index]
    }
    actors = env.engine.video_replay_manager.actors
    if set(actors) != expected_ids:
        raise ValueError('MetaDrive active actors differ from the validity mask')
    for (ident, actor) in actors.items():
        state = scenario['tracks'][ident]['state']
        position = np.asarray(actor.position, float)
        angle = float(actor.heading_theta)
        error = float(np.linalg.norm(position - state['position'][index, :2]))
        angle_error = float(
            abs(
                np.arctan2(np.sin(angle - state['heading'][index]),
                           np.cos(angle - state['heading'][index]))))
        dimensions = [float(actor.WIDTH), float(actor.LENGTH), float(actor.HEIGHT)]
        z_error = abs(float(actor.get_z()) - state['position'][index, 2])
        if error > 0.0001 or z_error > 0.0001 or angle_error > 1e-05 or (not np.allclose(
                dimensions, [state[k][index] for k in ('width', 'length', 'height')])):
            raise ValueError('MetaDrive actor differs from the fixed-size replay state')
        result.append({
            'track_id': int(ident),
            'position_m': position.tolist(),
            'heading_rad': angle,
            'dimensions_m_wlh': dimensions,
            'position_error_m': error,
            'heading_error_rad': angle_error,
            'center_height_m': float(actor.get_z()),
            'center_height_error_m': z_error
        })
    return result
