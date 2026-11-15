"""Weather video reconstruction: presentation.materials."""
import numpy as np


def texture(engine, name):
    from panda3d.core import Texture
    from metadrive.engine.asset_loader import AssetLoader
    names = {
        'asphalt': ('asphalt', 'diff_2k.png'),
        'paving': ('sidewalk', 'color.png'),
        'grass': ('grass1', 'GroundGrassGreen002_COL_1K.jpg')
    }
    value = engine.loader.loadTexture(AssetLoader.file_path('textures', *names[name]))
    value.setWrapU(Texture.WM_repeat)
    value.setWrapV(Texture.WM_repeat)
    value.setMinfilter(Texture.FT_linear_mipmap_linear)
    value.setMagfilter(Texture.FT_linear)
    value.setAnisotropicDegree(8)
    return value


def mesh(parent, name, faces, color, tex=None, tile=4.0, gloss=8):
    from panda3d.core import GeomVertexData, GeomVertexFormat, GeomVertexWriter, GeomTriangles, Geom, GeomNode, Material
    if not faces:
        return None
    data = GeomVertexData(name, GeomVertexFormat.getV3n3t2(), Geom.UHStatic)
    data.setNumRows(len(faces) * 4)
    (vertex, normal,
     uv) = [GeomVertexWriter(data, field) for field in ('vertex', 'normal', 'texcoord')]
    triangles = GeomTriangles(Geom.UHStatic)
    for (i, face) in enumerate(faces):
        points = np.asarray(face, float)
        n = np.cross(points[1] - points[0], points[2] - points[0])
        norm = np.linalg.norm(n)
        n = n / norm if norm > 1e-09 else np.array([0.0, 0.0, 1.0])
        axes = (0, 1) if abs(n[2]) > 0.5 else (0, 2) if abs(n[1]) > 0.5 else (1, 2)
        for point in points:
            vertex.addData3f(*point)
            normal.addData3f(*n)
            uv.addData2f(point[axes[0]] / tile, point[axes[1]] / tile)
        j = 4 * i
        triangles.addVertices(j, j + 1, j + 2)
        triangles.addVertices(j, j + 2, j + 3)
    geometry = Geom(data)
    geometry.addPrimitive(triangles)
    node = GeomNode(name)
    node.addGeom(geometry)
    result = parent.attachNewNode(node)
    material = Material(name)
    material.setDiffuse((*color, 1))
    material.setAmbient((*color, 1))
    material.setSpecular((0.12, 0.12, 0.12, 1))
    material.setShininess(gloss)
    result.setMaterial(material, 1)
    result.setColor(1, 1, 1, 1)
    if tex is not None:
        result.setTexture(tex, 1)
    return result


def boxes(rectangles, bottom, top):
    faces = []
    for (x1, y1, x2, y2) in rectangles:
        faces.extend([[(x1, y1, top), (x2, y1, top), (x2, y2, top), (x1, y2, top)],
                      [(x1, y1, bottom), (x2, y1, bottom), (x2, y1, top), (x1, y1, top)],
                      [(x2, y2, bottom), (x1, y2, bottom), (x1, y2, top), (x2, y2, top)],
                      [(x1, y2, bottom), (x1, y1, bottom), (x1, y1, top), (x1, y2, top)],
                      [(x2, y1, bottom), (x2, y2, bottom), (x2, y2, top), (x2, y1, top)]])
    return faces


def lighting(engine, bounds):
    from panda3d.core import AmbientLight, DirectionalLight, Fog, DepthOffsetAttrib
    root = engine.render
    root.clearShader()
    root.setShaderAuto()
    root.clearLight()
    if getattr(engine, 'terrain', None) is not None:
        engine.terrain.origin.hide()
    ambient = AmbientLight('urban_skylight')
    ambient.setColor((0.42, 0.46, 0.53, 1))
    root.setLight(root.attachNewNode(ambient))
    light = DirectionalLight('urban_sun')
    light.setColor((0.86, 0.81, 0.72, 1))
    light.setShadowCaster(True, 2048, 2048)
    light.setInitialState(light.getInitialState().addAttrib(DepthOffsetAttrib.make(-2)))
    lens = light.getLens()
    lens.setFilmSize(220, 220)
    lens.setNearFar(1, 450)
    sun = root.attachNewNode(light)
    center = np.mean(bounds, axis=0)
    sun.setPos(float(center[0] - 70), float(center[1] - 80), 145)
    sun.lookAt(float(center[0]), float(center[1]), 0)
    root.setLight(sun)
    fog = Fog('urban_distance_haze')
    fog.setColor(0.68, 0.76, 0.81)
    fog.setLinearRange(130, 450)
    root.setFog(fog)
    return sun
