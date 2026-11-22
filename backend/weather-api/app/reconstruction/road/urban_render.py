"""Weather video reconstruction: road.urban render."""
import numpy as np
from app.reconstruction.presentation.materials import mesh, boxes, texture
from app.reconstruction.road.scenery import city_blocks, protect_camera_views


def road_faces(rectangles, height):
    return [[(x1, y1, height), (x2, y1, height), (x2, y2, height), (x1, y2, height)]
            for (x1, y1, x2, y2) in rectangles]


def building(parent, block, number, engine, road_center):
    (x1, y1, x2, y2) = block['footprint_m']
    height = block['height_m']
    colors = [(0.66, 0.64, 0.59), (0.64, 0.68, 0.7), (0.72, 0.68, 0.6), (0.59, 0.62, 0.64),
              (0.69, 0.64, 0.59)]
    wall = colors[block['palette_index']]
    mesh(parent, f'building_pavement_{number}', road_faces([[x1 - 3, y1 - 3, x2 + 3, y2 + 3]],
                                                           0.045), (0.86, 0.87, 0.83))
    mesh(parent, f'city_block_{number}', boxes([[x1, y1, x2, y2]], 0.0, height), wall)
    mesh(parent, f'roof_{number}',
         boxes([[x1 - 0.15, y1 - 0.15, x2 + 0.15, y2 + 0.15]], height, height + 0.35),
         (0.33, 0.36, 0.38))
    mesh(parent, f'plinth_{number}', boxes([[x1 - 0.2, y1 - 0.2, x2 + 0.2, y2 + 0.2]], 0.0, 0.45),
         (0.38, 0.4, 0.41))
    mesh(parent, f'roof_unit_{number}',
         boxes([[x1 + 2, y1 + 2, x1 + 4, y1 + 4]], height + 0.35, height + 1.1), (0.52, 0.55, 0.56))
    (windows, belts) = ([], [])
    for z in np.arange(1.2, height - 1.2, 3.1):
        for x in np.arange(x1 + 1.0, x2 - 1.4, 2.6):
            windows.extend([[(x, y1 - 0.025, z), (x + 1.4, y1 - 0.025, z),
                             (x + 1.4, y1 - 0.025, z + 1.6), (x, y1 - 0.025, z + 1.6)],
                            [(x + 1.4, y2 + 0.025, z), (x, y2 + 0.025, z), (x, y2 + 0.025, z + 1.6),
                             (x + 1.4, y2 + 0.025, z + 1.6)]])
        for y in np.arange(y1 + 1.0, y2 - 1.4, 2.6):
            windows.extend([[(x1 - 0.025, y + 1.4, z), (x1 - 0.025, y, z), (x1 - 0.025, y, z + 1.6),
                             (x1 - 0.025, y + 1.4, z + 1.6)],
                            [(x2 + 0.025, y, z), (x2 + 0.025, y + 1.4, z),
                             (x2 + 0.025, y + 1.4, z + 1.6), (x2 + 0.025, y, z + 1.6)]])
        belts.extend(boxes([[x1 - 0.045, y1 - 0.045, x2 + 0.045, y2 + 0.045]], z + 1.9, z + 2.0))
    mesh(parent, f'windows_{number}', windows, (0.24, 0.34, 0.41), gloss=56)
    mesh(parent, f'floor_bands_{number}', belts, (0.77, 0.77, 0.72))
    from metadrive.engine.asset_loader import AssetLoader
    from panda3d.core import Material
    center = np.array([(x1 + x2) / 2, (y1 + y2) / 2])
    toward = np.asarray(road_center) - center
    if abs(toward[0]) >= abs(toward[1]):
        front = np.array([x2 + 4.5 if toward[0] > 0 else x1 - 4.5, center[1]])
        along = np.array([0.0, 1.0])
        out = np.array([1.0 if toward[0] > 0 else -1.0, 0.0])
    else:
        front = np.array([center[0], y2 + 4.5 if toward[1] > 0 else y1 - 4.5])
        along = np.array([1.0, 0.0])
        out = np.array([0.0, 1.0 if toward[1] > 0 else -1.0])
    for offset in (-4.0, 4.0):
        (x, y) = front + along * offset
        mesh(parent, f'tree_trunk_{number}_{offset}',
             boxes([[x - 0.12, y - 0.12, x + 0.12, y + 0.12]], 0.0, 2.8), (0.32, 0.25, 0.18))
        crown = engine.loader.loadModel(AssetLoader.file_path('models', 'sphere.egg'))
        original = crown.getTightBounds()
        size = np.asarray(original[1]) - np.asarray(original[0])
        crown.reparentTo(parent)
        crown.setScale(*np.array([3.0, 3.0, 3.6]) / size)
        crown.setPos(float(x), float(y), 3.3)
        material = Material('urban_tree_foliage')
        material.setDiffuse((0.26, 0.39, 0.24, 1))
        material.setAmbient((0.26, 0.39, 0.24, 1))
        crown.setMaterial(material, 1)
        crown.setColor(1, 1, 1, 1)
    (x, y) = front
    mesh(parent, f'street_lamp_{number}', boxes([[x - 0.07, y - 0.07, x + 0.07, y + 0.07]], 0.0,
                                                6.0), (0.33, 0.36, 0.37))
    arm = front + out * 1.4
    mesh(
        parent, f'street_lamp_arm_{number}',
        boxes([[
            min(x, arm[0]) - 0.06,
            min(y, arm[1]) - 0.06,
            max(x, arm[0]) + 0.06,
            max(y, arm[1]) + 0.06
        ]], 5.8, 5.94), (0.33, 0.36, 0.37))
    mesh(parent, f'street_lamp_head_{number}',
         boxes([[arm[0] - 0.3, arm[1] - 0.18, arm[0] + 0.3, arm[1] + 0.18]], 5.7, 5.84),
         (0.82, 0.83, 0.78))


def attach_urban_road(engine, model, scenario=None, framing=None):
    root = engine.render.attachNewNode('urban_road_and_illustrative_city')
    (low, high) = model['grid']['bounds_m']
    mesh(root,
         'surrounding_grass',
         road_faces([[low[0] - 90, low[1] - 90, high[0] + 90, high[1] + 90]], -0.04),
         (0.82, 0.86, 0.8),
         texture(engine, 'grass'),
         tile=9)
    mesh(root,
         'textured_asphalt',
         road_faces(model['surface_rectangles_m'], 0.012), (1.0, 1.0, 1.0),
         texture(engine, 'asphalt'),
         tile=6)
    import cv2
    from app.reconstruction.road.geometry import pixels, rectangles
    from app.reconstruction.road.layout import disk
    grid = model['grid']
    (width, height) = grid['size_px']
    road = np.zeros((height, width), np.uint8)
    for (x1, y1, x2, y2) in model['surface_rectangles_m']:
        p = np.rint(pixels([[x1, y1], [x2, y2]], grid)).astype(int)
        cv2.rectangle(road, tuple(p.min(axis=0)), tuple(p.max(axis=0)), 255, -1)
    (count, labels, stats, _) = cv2.connectedComponentsWithStats(road)
    main = np.zeros_like(road)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] * grid['resolution_m']**2 > 150:
            main[labels == i] = 255
    curb = cv2.dilate(main, disk(0.25, grid))
    curb[road != 0] = 0
    pavement = cv2.dilate(main, disk(2.4, grid))
    pavement[road != 0] = 0
    mesh(root,
         'illustrative_continuous_sidewalk',
         road_faces(rectangles(pavement, grid), 0.09), (0.95, 0.95, 0.92),
         texture(engine, 'paving'),
         tile=4)
    mesh(root, 'illustrative_curb', boxes(rectangles(curb, grid), 0.01, 0.16), (0.68, 0.69, 0.66))
    for layer in model.get('layout', {}).get('context_layers', []):
        color = (0.95, 0.95, 0.91) if layer['kind'] != 'image_supported_green' else (0.8, 0.86, 0.8)
        name = 'grass' if layer['kind'] == 'image_supported_green' else 'paving'
        mesh(root,
             layer['kind'],
             road_faces(layer['rectangles_m'], layer['height_m'] + 0.012),
             color,
             texture(engine, name),
             tile=4)
    faces = [[(*p, 0.028) for p in m['polygon_world_m']] for m in model['markings']
             if m['color'] == 'yellow']
    mesh(root, 'yellow_paint', faces, (0.95, 0.76, 0.24))
    context = city_blocks(model)
    if scenario is not None:
        context = protect_camera_views(context, scenario, framing)
    context['continuous_pavement_is_illustrative'] = True
    context['pavement_overlaps_road'] = bool(np.any(pavement[road != 0]))
    for (i, block) in enumerate(context['buildings']):
        building(root, block, i, engine, np.mean(model['grid']['bounds_m'], axis=0))
    root.clearModelNodes()
    root.flattenStrong()
    return (root, context)
