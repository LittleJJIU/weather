"""Weather video reconstruction: road.render."""


def attach_road(engine, model):
    from panda3d.core import GeomVertexData, GeomVertexFormat, GeomVertexWriter, GeomTriangles, Geom, GeomNode
    root = engine.render.attachNewNode('automatic_neutral_road')

    def mesh(name, polygons, z, color):
        data = GeomVertexData(name, GeomVertexFormat.getV3(), Geom.UHStatic)
        data.setNumRows(4 * len(polygons))
        vertex = GeomVertexWriter(data, 'vertex')
        triangles = GeomTriangles(Geom.UHStatic)
        for (i, polygon) in enumerate(polygons):
            for point in polygon:
                vertex.addData3f(*(point if z is None else (*point, z)))
            j = i * 4
            triangles.addVertices(j, j + 1, j + 2)
            triangles.addVertices(j, j + 2, j + 3)
        geometry = Geom(data)
        geometry.addPrimitive(triangles)
        node = GeomNode(name)
        node.addGeom(geometry)
        surface = root.attachNewNode(node)
        surface.setColor(*color, 1)
        surface.setLightOff()
        surface.setTwoSided(True)
        return surface

    (low, high) = model['grid']['bounds_m']

    def quads(rectangles):
        return [[(x1, y1), (x2, y1), (x2, y2), (x1, y2)] for (x1, y1, x2, y2) in rectangles]

    context = model.get('layout')
    background_color = (0.36, 0.4, 0.38) if context else (0.29, 0.31, 0.33)
    mesh('neutral_surroundings', quads([[low[0] - 30, low[1] - 30, high[0] + 30, high[1] + 30]]),
         -0.025, background_color)
    mesh('observed_traffic_envelope_not_curbs', quads(model['surface_rectangles_m']), 0.0,
         (0.26, 0.28, 0.3))
    if context:
        colors = {
            'schematic_paving': (0.59, 0.6, 0.57),
            'schematic_edge': (0.73, 0.74, 0.7),
            'image_supported_green': (0.33, 0.44, 0.35)
        }
        for layer in context['context_layers']:
            color = colors[layer['kind']]
            height = layer['height_m']
            mesh(layer['kind'], quads(layer['rectangles_m']), height, color)
            walls = []
            for contour in layer['boundary_polylines_m']:
                for (i, point) in enumerate(contour):
                    following = contour[(i + 1) % len(contour)]
                    walls.append([(*point, 0.0), (*following, 0.0), (*following, height),
                                  (*point, height)])
            if walls:
                mesh(layer['kind'] + '_vertical_edges', walls, None, tuple(
                    (c * 0.78 for c in color)))
        (trunks, foliage_a, foliage_b) = ([], [], [])
        import math
        for plant in context['vegetation']:
            (x, y) = plant['position_m']
            (height, radius) = (plant['height_m'], plant['radius_m'])
            for i in range(8):
                (a, b) = (i * math.pi / 4, (i + 1) * math.pi / 4)
                p = (x + 0.1 * math.cos(a), y + 0.1 * math.sin(a))
                q = (x + 0.1 * math.cos(b), y + 0.1 * math.sin(b))
                trunks.append([(*p, 0.0), (*q, 0.0), (*q, height * 0.6), (*p, height * 0.6)])
                p = (x + radius * math.cos(a), y + radius * math.sin(a), height * 0.45)
                q = (x + radius * math.cos(b), y + radius * math.sin(b), height * 0.45)
                apex = (x, y, height)
                (foliage_a if i % 2 else foliage_b).append([p, q, apex, apex])
        if trunks:
            mesh('symbolic_vegetation_trunks', trunks, None, (0.37, 0.31, 0.24))
            mesh('symbolic_vegetation_a', foliage_a, None, (0.31, 0.46, 0.34))
            mesh('symbolic_vegetation_b', foliage_b, None, (0.36, 0.51, 0.39))
    strips = [m['polygon_world_m'] for m in model['markings'] if m['color'] == 'yellow']
    if strips:
        mesh('observed_yellow_paint', strips, 0.006, (0.86, 0.72, 0.27))
    return root
