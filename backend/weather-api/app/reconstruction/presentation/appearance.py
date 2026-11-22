"""Weather video reconstruction: presentation.appearance."""


def visual_kind(metadata, dimensions, urban):
    if urban and metadata.get('detected_class') == 'bus':
        return 'bus'
    if metadata.get('detected_class') in ('truck', 'bus'):
        return 'truck'
    return 'suv' if urban and dimensions[2] > 1.65 else 'car'


def bus_template():
    from panda3d.core import NodePath
    from app.reconstruction.presentation.materials import mesh, boxes
    root = NodePath('generic_city_bus')
    mesh(root, 'bus_body', boxes([[-1, -4, 1, 4]], 0, 2.7), (0.78, 0.82, 0.81))
    mesh(root, 'bus_roof', boxes([[-0.97, -3.9, 0.97, 3.9]], 2.7, 2.8), (0.93, 0.94, 0.91))
    windows = []
    for y in (-3.3, -2.0, -0.7, 0.6, 1.9):
        windows.extend([[(-1.01, y + 1, 1.2), (-1.01, y, 1.2), (-1.01, y, 2.45),
                         (-1.01, y + 1, 2.45)],
                        [(1.01, y, 1.2), (1.01, y + 1, 1.2), (1.01, y + 1, 2.45), (1.01, y, 2.45)]])
    windows.append([(-0.93, 4.01, 0.8), (0.93, 4.01, 0.8), (0.93, 4.01, 2.45), (-0.93, 4.01, 2.45)])
    mesh(root, 'bus_glazing', windows, (0.18, 0.27, 0.32), gloss=64)
    return root


def prepare_body(body, ident, kind):
    body.setColor(1, 1, 1, 1)
    if kind == 'car':
        choice = ('white', 'silver', 'blue', 'black')[int(ident) % 4]
        for node in body.findAllMatches('**/color_*'):
            node.hide()
            if node.getName().startswith('color_b_' + choice + '_'):
                node.show()
        from panda3d.core import Material
        palette = ((0.65, 0.68, 0.7), (0.88, 0.89, 0.87), (0.2, 0.23, 0.25), (0.24, 0.37, 0.49),
                   (0.58, 0.61, 0.64), (0.86, 0.87, 0.84), (0.48, 0.4, 0.32), (0.7, 0.72, 0.72))
        paint = palette[int(ident) % len(palette)]
        material = Material('generic_sedan_paint')
        material.setDiffuse((*paint, 1))
        material.setAmbient((*paint, 1))
        material.setSpecular((0.4, 0.4, 0.4, 1))
        material.setShininess(64)
        for pattern in ('**/body_body_0*', '**/body_body2_0*'):
            for node in body.findAllMatches(pattern):
                node.setMaterial(material, 1)
                node.setTextureOff(1)
