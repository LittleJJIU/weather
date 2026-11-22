"""Weather video reconstruction: presentation.ground."""


def attach_surface(engine, image_path, bounds):
    from panda3d.core import CardMaker, TransparencyAttrib, Filename
    (low, high) = bounds
    maker = CardMaker('video_projected_reference_surface')
    maker.setFrame(float(low[0]), float(high[0]), float(low[1]), float(high[1]))
    ground = engine.render.attachNewNode(maker.generate())
    ground.setP(-90)
    ground.setZ(0.015)
    ground.setTwoSided(True)
    ground.setTransparency(TransparencyAttrib.MAlpha)
    ground.setTexture(engine.loader.loadTexture(Filename.fromOsSpecific(str(image_path))))
    ground.setLightOff()
    ground.setColor(1, 1, 1, 1)
    return ground
