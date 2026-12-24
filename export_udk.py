# SPDX-License-Identifier: GPL-3.0-or-later
"""File > Export > RLMM Toolkit Map (.udk): turns the scene into a Map for udk_writer.

Blender is right-handed and Unreal left-handed, both with Z up, so Y is negated throughout. That
also turns Blender's counter-clockwise front faces into the clockwise ones Unreal wants.
"""
import hashlib
import math
import re
from dataclasses import replace
from pathlib import Path

import bpy
import numpy as np
from bpy.props import StringProperty
from bpy_extras.io_utils import ExportHelper
from mathutils import Matrix, Vector

from . import kismet, materials, textures, udk_writer as udk
from .add_objects import (BOOST_MATERIALS, BOOST_PAD, BOOST_PILL, GOAL, PLAYER_SPAWN, POINT_IN_SPACE, PYLON, SWAG_LIGHT,
                          TYPE_KEY)

UNITS_PER_METER = 100.0
SPAWN_HEIGHT = 83.0             # Unreal places these by their middle, the markers stand on the ground
PYLON_HEIGHT = 53.0
# Heights of a boost's pickup, effects and mesh above the ground
BOOSTS = {BOOST_PAD: ("Pad", (60.0, 0.0, 0.0)), BOOST_PILL: ("Pill", (72.0, 0.0, 4.0))}
# Each light of a SwagLight: its settings, where it shines, how much it shows in reflections, if it has shadows
SWAG_LIGHTS = [("down", (0, 0, -1), 1.0, True), ("up", (0, 0, 1), 1.0, False),
               ("x_plus", (1, 0, 0), 0.1, False), ("x_minus", (-1, 0, 0), 0.1, False),
               ("y_plus", (0, 1, 0), 0.1, False), ("y_minus", (0, -1, 0), 0.1, False)]
SWAG_LIGHT_SPACING = 512.0      # only to tell them apart in UDK: where a sun is makes no difference
LIGHT_KINDS = {'POINT': "PointLight", 'SUN': "DirectionalLight", 'SPOT': "SpotLight"}


class ExportError(Exception):
    pass


# ------------------------------------------------------------------ coordinates

def _mirror(v):
    return Vector((v.x, -v.y, v.z))


def _rotator(forward, up):
    """The (pitch, yaw, roll) whose X axis is `forward` and Z axis is `up`, both in Unreal space."""
    x = forward.normalized()
    z = (up - x * up.dot(x)).normalized()
    y = z.cross(x)
    flat = math.hypot(x.x, x.y)
    pitch = math.atan2(x.z, flat)
    yaw = math.atan2(x.y, x.x) if flat > 1e-6 else 0.0
    level_y = Vector((-math.sin(yaw), math.cos(yaw), 0.0))      # the Y axis if there were no roll
    roll = math.atan2(z.dot(level_y), y.dot(level_y))
    return tuple(round(angle * 65536 / math.tau) for angle in (pitch, yaw, roll))


def _identifier(text, taken):
    """`text` as an Unreal object name that isn't in `taken` (which ignores case)."""
    base = re.sub(r"[^A-Za-z0-9_]", "_", text)[:50].strip("_") or "Object"
    name, number = base, 1
    while name.lower() in taken:
        name, number = f"{base}_{number}", number + 1
    taken.add(name.lower())
    return name


# ------------------------------------------------------------------ meshes

def _meshes(obj, transform, scale, name, taken):
    """The evaluated object's geometry with `transform` applied, as a list of pairs: a udk.Mesh, and for
    each of its sections the index and the material of the slot.

    More than one when it has too many vertices for 16-bit indices."""
    mesh = obj.to_mesh()
    try:
        if mesh is None:
            return []
        mesh.calc_loop_triangles()
        count = len(mesh.loop_triangles)
        if not count:
            return []

        def read(collection, attribute, width, kind=np.float32):
            values = np.empty(len(collection) * width, kind)
            collection.foreach_get(attribute, values)
            return values.reshape(-1, width)

        positions = read(mesh.vertices, "co", 3).astype(np.float64)
        normals = read(mesh.corner_normals, "vector", 3).astype(np.float64)
        corners = read(mesh.loop_triangles, "loops", 3, np.int32)
        corner_vertex = read(mesh.loops, "vertex_index", 1, np.int32)[:, 0]
        slot_materials = [material and material.original for material in mesh.materials] or [None]
        slots = np.clip(read(mesh.loop_triangles, "material_index", 1, np.int32)[:, 0], 0, len(slot_materials) - 1)
        # Textures go by the first one, which in Blender is the one marked for rendering
        layers = sorted(mesh.uv_layers, key=lambda layer: not layer.active_render)
        uvs = [read(layer.uv, "vector", 2) for layer in layers[:udk.MAX_UV_CHANNELS]]
        colors = np.zeros((len(corner_vertex), 0), np.uint8)
        if 0 <= mesh.color_attributes.render_color_index < len(mesh.color_attributes):
            attribute = mesh.color_attributes[mesh.color_attributes.render_color_index]
            colors = textures.to_bytes(read(attribute.data, "color", 4))[:, [2, 1, 0, 3]]
            if attribute.domain == 'POINT':
                colors = colors[corner_vertex]
    finally:
        obj.to_mesh_clear()

    matrix = np.array(transform.to_3x3(), np.float64)
    flip = np.array([1.0, -1.0, 1.0])
    positions = (positions @ matrix.T * flip * scale).astype(np.float32)
    normals = normals @ np.linalg.inv(matrix) * flip            # inverse transpose
    normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-12)[:, None]
    uvs = [uv * (1, -1) + (0, 1) for uv in uvs] or [np.zeros((len(normals), 2))]
    if np.linalg.det(matrix) < 0:
        corners = corners[:, ::-1]                              # a mirrored object shows its faces inside out

    # Triangles without area have no direction to push things out in
    a, b, c = (positions[corner_vertex[corners[:, k]]].astype(np.float64) for k in range(3))
    solid = np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-6
    corners, slots = corners[solid], slots[solid]
    if not len(corners):
        return []
    order = np.argsort(slots, kind="stable")                    # Unreal wants the triangles grouped by material
    corners, slots = corners[order], slots[order]

    # One vertex for each distinct mix of material, position, normal, UVs and color
    keys = np.concatenate([corner_vertex[:, None], np.round(normals * 127), *(np.round(uv * 4096) for uv in uvs),
                           colors], axis=1).astype(np.int64)
    batches = [slice(None)]
    joined = np.column_stack([np.repeat(slots, 3), keys[corners.ravel()]])
    if len(np.unique(joined, axis=0)) > udk.MAX_VERTICES:
        size = udk.MAX_VERTICES // 3
        batches = [slice(i, i + size) for i in range(0, len(corners), size)]
    result = []
    for batch in batches:
        batch_keys = joined.reshape(len(corners), 3, -1)[batch].reshape(-1, joined.shape[1])
        _, first, index = np.unique(batch_keys, axis=0, return_index=True, return_inverse=True)
        chosen, triangles = corners[batch].ravel()[first], index.reshape(-1, 3)
        own = positions[corner_vertex[chosen]], normals[chosen], [uv[chosen] for uv in uvs]
        tangents, signs = _tangents(own[0], own[1], own[2][0], triangles)
        numbers, sizes = np.unique(slots[batch], return_counts=True)
        result.append((udk.Mesh(_identifier(name, taken), own[0], own[1], tangents, signs, own[2], triangles,
                                sizes.tolist(), colors[chosen] if colors.shape[1] else None),
                       [(int(i), slot_materials[i]) for i in numbers]))
    return result


def _tangents(positions, normals, uv, triangles):
    """Per vertex: the direction U grows in, and the sign of the direction V grows in."""
    a, b, c = (positions[triangles[:, k]].astype(np.float64) for k in range(3))
    p, q, r = (uv[triangles[:, k]] for k in range(3))
    (e1, e2), (d1, d2) = (b - a, c - a), (q - p, r - p)
    area = (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])[:, None]
    sign = np.where(area < 0, -1.0, 1.0)
    along_u = (e1 * d2[:, 1:] - e2 * d1[:, 1:]) * sign
    along_v = (e2 * d1[:, :1] - e1 * d2[:, :1]) * sign
    sums = np.zeros((2, len(positions), 3))
    for k in range(3):
        np.add.at(sums[0], triangles[:, k], along_u)
        np.add.at(sums[1], triangles[:, k], along_v)
    tangents = sums[0] - normals * np.sum(sums[0] * normals, axis=1)[:, None]
    length = np.linalg.norm(tangents, axis=1)
    lost = length < 1e-9                                        # no usable UVs: any direction across will do
    if lost.any():
        axis = np.where(np.abs(normals[lost][:, :1]) < 0.9, [[1.0, 0.0, 0.0]], [[0.0, 1.0, 0.0]])
        tangents[lost] = np.cross(normals[lost], axis)
        length[lost] = np.linalg.norm(tangents[lost], axis=1)
    tangents /= length[:, None]
    signs = np.where(np.sum(np.cross(normals, tangents) * sums[1], axis=1) < 0, -1.0, 1.0)
    return tangents, signs


# ------------------------------------------------------------------ materials

def _picture(image):
    """An image as rows of 8-bit colors from the top, and if they are sRGB. None if it can't be read."""
    width, height = image.size
    if not width or not height or image.source not in {'FILE', 'GENERATED'}:
        return None
    pixels = np.empty(width * height * image.channels, np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(height, width, image.channels)[::-1]
    pixels = pixels[:, :, :3] if image.channels >= 3 else pixels[:, :, [0, 0, 0]]
    srgb = not image.colorspace_settings.is_data
    return textures.to_bytes(pixels, srgb and image.is_float), srgb         # floats are in linear light


class _Materials:
    """Converts Blender materials, each once, and remembers what couldn't be exported."""
    encoded = {}                        # the textures of the last export, by what they were made from

    def __init__(self, taken):
        self.taken, self.converted, self.plain, self.unusable = taken, {}, set(), set()
        self.textures, self.used, self.unreadable, self.resized = {}, {}, set(), set()
        self.unnamed = set()

    def of(self, obj, sections):
        """For each (slot, the mesh's material there): the udk.Material the object shows, or None."""
        slots = obj.material_slots
        shown = [slots[i].material.original if i < len(slots) and slots[i].link == 'OBJECT'
                 and slots[i].material else material for i, material in sections]
        self.plain.update(material.name for material in shown
                          if material and not self.convert(material) and not materials.is_dummy(material))
        return [self.convert(material) for material in shown]

    def of_boost(self, obj, marker):
        """The udk.Material or udk.GameMaterial of a boost. One without either looks as usual."""
        slots = obj.material_slots
        own = self.convert(slots[0].material.original) if slots and slots[0].material else None
        return own or materials.parse_reference(BOOST_MATERIALS[marker])

    def convert(self, material):
        if material is None:
            return None
        if material not in self.converted:
            node = materials.surface_group(material)
            if node is None:
                self.converted[material] = materials.game_material(material)
                if not self.converted[material] and materials.is_dummy(material):
                    self.unnamed.add(material.name)
            else:
                values, unusable = materials.read_parameters(node)
                parent = node.node_tree[materials.GROUP_KEY]
                self.unusable.update(f"{material.name}: {name}" for name in unusable)
                for name, parameter in udk.PARENT_MATERIALS[parent].parameters.items():
                    if parameter.kind == udk.TEXTURE and name in values:
                        values[name] = self.texture(values[name], normal=name.startswith("Normal"))
                self.converted[material] = udk.Material(_identifier(material.name, self.taken), parent, values)
        return self.converted[material]

    def texture(self, source, normal):
        """`source`: an image or a color."""
        if (source, normal) not in self.textures:
            self.textures[source, normal] = (self.plain_texture if isinstance(source, tuple) else self.from_image)(
                source, normal)
        return self.textures[source, normal]

    def plain_texture(self, color, normal):
        color = textures.to_bytes(np.array(color), srgb=not normal)
        if normal:
            color[1] = 255 - color[1]
        name = "Plain_" + "Normal_" * normal + "".join(f"{value:02X}" for value in color)
        return textures.plain_texture(_identifier(name, self.taken), color, not normal, normal)

    def from_image(self, image, normal):
        read = _picture(image)
        if read is None:
            self.unreadable.add(image.name)
            return self.texture((0.5, 0.5, 1.0) if normal else (0.5, 0.5, 0.5), normal)
        picture, srgb = read
        if normal:                                              # Unreal's point down where Blender's point up
            picture, srgb = picture.copy(), False
            picture[:, :, 1] = 255 - picture[:, :, 1]
        mipmaps = not image.rlmm.no_mipmaps
        key = hashlib.md5(np.ascontiguousarray(picture)).digest(), picture.shape, srgb, normal, mipmaps
        result = self.encoded.get(key) or textures.texture("", picture, srgb, normal, mipmaps)
        result = replace(result, name=_identifier(image.name.rpartition(".")[0] or image.name, self.taken))
        self.used[key] = result
        if (result.width, result.height) != tuple(image.size):
            self.resized.add(f"{image.name} ({image.size[0]} x {image.size[1]} to {result.width} x {result.height})")
        return result

    def finish(self):
        """Keep the textures for the next export. Returns the warnings."""
        _Materials.encoded = self.used
        return list(self._warnings())

    def _warnings(self):
        if self.plain:
            yield "No RLMM Toolkit surface, so exported without a material: " + ", ".join(sorted(self.plain))
        if self.unnamed:
            yield "Dummy Assets without a full name like Material'Package.Group.Name', ignored: " \
                + ", ".join(sorted(self.unnamed))
        if self.unusable:
            yield "Linked to nodes that can't be exported, used the value: " + ", ".join(sorted(self.unusable))
        if self.unreadable:
            yield "Images that can't be read, exported as a plain color: " + ", ".join(sorted(self.unreadable))
        if self.resized:
            yield "Images resized to a power of two: " + ", ".join(sorted(self.resized))


# ------------------------------------------------------------------ lights

def _color(linear):
    return tuple(round(255 * c ** (1 / 2.2)) for c in linear)


def _shadows_and_channels(settings):
    """What udk.Light calls the settings that every light has, except for whether it casts shadows."""
    return {
        "static_shadows": settings.cast_static_shadows, "dynamic_shadows": settings.cast_dynamic_shadows,
        "shadow_quality": settings.shadow_filter_quality,
        # Half a step more, because UDK rounds down when it shows a color
        "shadow_color": tuple(min((value * 255 + 0.5) / 255, 1.0) ** 2.2 for value in settings.mod_shadow_color),
        "channels": tuple(name for name, on in zip(udk.LIGHTING_CHANNELS, settings.lighting_channels) if on)}


def _swag_light(obj, matrix, scale):
    settings, turn = obj.original.rlmm, matrix.to_3x3().normalized()
    lights = []
    for name, direction, specular, shadows in SWAG_LIGHTS:
        source = "x_plus" if settings.uniform_horizontal and direction[2] == 0 else name
        intensity, color = getattr(settings, source + "_intensity"), getattr(settings, source + "_color")
        if intensity <= 0 or max(color) <= 0:
            continue
        shines = _mirror(turn @ Vector(direction))
        up = _mirror(turn @ Vector((0, 0, 1) if direction[2] == 0 else (0, 1, 0)))
        location = _mirror(matrix.translation) * scale + (Vector() if shadows else shines * SWAG_LIGHT_SPACING)
        lights.append(udk.Light("DirectionalLight", tuple(location), _rotator(shines, up), _color(color), intensity,
                                shadows and settings.cast_shadows, specular=specular,
                                **_shadows_and_channels(settings)))
    return lights


def _light(obj, matrix, scale):
    """A sun's strength is its brightness in Unreal.

    Point and spot lights can only be close, because Blender's fade with the square of the distance
    and Unreal's to nothing at a set radius: they get a brightness of 1 and reach 4 times as far as
    Blender's light would show a white surface as white."""
    light = obj.data
    color = Vector(light.color)
    if light.use_temperature:
        color = Vector(a * b for a, b in zip(color, light.temperature_color))
    if max(color) <= 0 or light.energy <= 0:
        return None
    peak = max(1.0, *color)                                     # temperatures can go beyond what fits in a color
    energy = light.energy * 2 ** light.exposure * peak
    turn = matrix.to_3x3()
    result = udk.Light(
        LIGHT_KINDS[light.type], tuple(_mirror(matrix.translation) * scale),
        _rotator(_mirror(turn @ Vector((0, 0, -1))), _mirror(turn @ Vector((0, 1, 0)))),
        _color(color / peak), 1.0, light.use_shadow, **_shadows_and_channels(obj.original.rlmm))
    if light.type == 'SUN':
        result.brightness = energy
    else:
        result.radius = 4 * math.sqrt(energy) / math.tau * scale
    if light.type == 'SPOT':
        result.outer_angle = math.degrees(light.spot_size) / 2
        result.inner_angle = result.outer_angle * (1 - light.spot_blend)
    return result


# ------------------------------------------------------------------ goals and boosts

def _sheared(turn):
    x, y, z = (column.normalized() for column in turn.col)
    return max(abs(x.dot(y)), abs(y.dot(z)), abs(z.dot(x))) > 1e-3


def _facing(turn):
    """The rotator of an object whose own axes should still match after going to Unreal."""
    return _rotator(_mirror(turn @ Vector((1, 0, 0))), _mirror(turn @ Vector((0, 0, 1))))


def _point(location, turn, scale):
    """Looks towards the object's own -Y, as goals and player spawns do."""
    return udk.Point(tuple(_mirror(location) * scale),
                     _rotator(_mirror(turn @ Vector((0, -1, 0))), _mirror(turn @ Vector((0, 0, 1)))))


def _goal(obj, matrix, scale, orientation, direction):
    """The object's bounding box. Its front, towards its own -Y, is where the ball comes in.

    For each point that is None, it gets one in the middle of that side. Returns the goal and the new points."""
    corners = [Vector(corner) for corner in obj.bound_box]
    low, high = (Vector(pick(c[k] for c in corners) for k in range(3)) for pick in (min, max))
    turn, size = matrix.to_3x3(), matrix.to_scale()
    center = (low + high) / 2
    front = matrix @ Vector((center.x, low.y, center.z))
    made = [] if orientation and direction else [_point(front, turn, scale)]
    settings = obj.original.rlmm
    goal = udk.Goal(
        tuple(_mirror(matrix @ center) * scale), _facing(turn),
        tuple(abs(s) * (b - a) / 2 * scale for s, a, b in zip(size, low, high)),
        orientation or made[0], direction or made[0],
        settings.team_num, settings.points_to_award, settings.goal_enabled, not settings.no_goal_indicator,
        settings.only_goals_from_direction)
    return goal, made


def _boost(obj, marker, matrix, scale, material):
    kind, heights = BOOSTS[marker]
    places = [tuple(_mirror(matrix @ Vector((0, 0, height / scale))) * scale) for height in heights]
    settings = obj.original.rlmm
    percent = settings.pad_boost_amount if marker == BOOST_PAD else settings.pill_boost_amount
    return udk.Boost(kind, *places, _facing(matrix.to_3x3()), percent / 100,
                     tuple(abs(s) for s in matrix.to_scale()), material)


# ------------------------------------------------------------------ scene

def scene_to_map(context, name):
    """Everything visible in the view layer. Returns (udk.Map, warnings)."""
    for obj in context.objects_in_mode:
        obj.update_from_editmode()
    materials.apply_choices()
    units = context.scene.unit_settings
    scale = UNITS_PER_METER * (units.scale_length if units.system != 'NONE' else 1.0)
    actors, lights, spawns, pylons, goals, boosts, warnings = [], [], [], [], [], [], []
    placed = {}                         # {object: what it is in the map}, for Kismet
    points, goal_objects = {}, []       # points by the object and, if that is an instance, what it comes from
    shared, taken = {}, {"theworld", "brush", udk.STICKY_WALLS.lower()}
    looks = _Materials(taken)

    depsgraph = context.evaluated_depsgraph_get()
    for instance in depsgraph.object_instances:
        obj, matrix = instance.object, instance.matrix_world.copy()
        if not instance.show_self:
            continue
        marker = obj.original.get(TYPE_KEY)
        location = _mirror(matrix.translation) * scale
        turn = matrix.to_3x3()
        settings = obj.original.rlmm
        source = instance.parent.original if instance.is_instance else None
        before = spawns, pylons, boosts, lights, actors
        counts = [len(items) for items in before]
        if marker == PLAYER_SPAWN:                              # the car's nose points along -Y
            spawns.append(udk.Spawn(
                tuple(location + Vector((0, 0, SPAWN_HEIGHT))),
                _rotator(_mirror(turn @ Vector((0, -1, 0))), _mirror(turn @ Vector((0, 0, 1)))),
                settings.team_index, settings.primary_start))
        elif marker == PYLON:
            pylons.append(udk.Pylon(tuple(location + Vector((0, 0, PYLON_HEIGHT))),
                                    tuple(v * scale for v in settings.field_size),
                                    tuple(v * scale for v in settings.field_extent)))
        elif marker == POINT_IN_SPACE:
            points[source, obj.original] = _point(matrix.translation, turn, scale)
        elif marker in (GOAL, *BOOSTS):
            if min(abs(s) for s in matrix.to_scale()) < 1e-6:
                warnings.append(f"{obj.name}: scaled to nothing, skipped")
                continue
            if _sheared(turn):
                warnings.append(f"{obj.name}: can't be slanted, exported straight")
            if marker == GOAL:
                goal_objects.append((obj.original, matrix, source))         # until all points are known
            else:
                boosts.append(_boost(obj, marker, matrix, scale, looks.of_boost(obj, marker)))
        elif marker == SWAG_LIGHT:
            lights += _swag_light(obj, matrix, scale)
        elif obj.type == 'LIGHT':
            if obj.data.type not in LIGHT_KINDS:
                warnings.append(f"{obj.name}: {obj.data.type.title()} lights have no Unreal equivalent, skipped")
            elif light := _light(obj, matrix, scale):
                lights.append(light)
        elif obj.type == 'MESH':                                # curves, text and such come up as meshes too
            _, rotation, size = matrix.decompose()
            straight = min(size) > 1e-6 and all(
                abs(a - b) < 1e-4 * max(size) for made, row in
                zip(rotation.to_matrix() @ Matrix.Diagonal(size), turn) for a, b in zip(made, row))
            if straight:
                # Unreal can place this itself, so objects with the same geometry share one mesh
                key = obj.data.as_pointer()
                if key not in shared:
                    shared[key] = _meshes(obj, Matrix(), scale, obj.data.name, taken)
                meshes = shared[key]
                axes = [_mirror(turn @ Vector(axis)) for axis in ((1, 0, 0), (0, 0, 1))]
                placing = tuple(location), _rotator(*axes), tuple(size)
            else:
                # Sheared, mirrored or flattened: only the geometry itself can hold that
                if abs(turn.determinant()) < 1e-12:
                    warnings.append(f"{obj.name}: scaled to nothing, skipped")
                    continue
                meshes, placing = _meshes(obj, matrix, scale, obj.name, taken), (tuple(location),)
            actors += [udk.MeshActor(
                mesh, *placing, sticky=settings.sticky_wheels, materials=looks.of(obj, sections),
                channel=settings.rb_channel, block_rigid_body=settings.block_rigid_body,
                disable_all_rigid_body=settings.disable_all_rigid_body, ball_indicator=settings.show_ball_indicator)
                for mesh, sections in meshes]
        if not source:
            made = [items[count] for items, count in zip(before, counts) if len(items) > count]
            made += [points[None, obj.original]] if marker == POINT_IN_SPACE else []
            placed.update({obj.original: item for item in made})

    made_points, used = [], {}
    for obj, matrix, source in goal_objects:
        chosen = []
        for target in (obj.rlmm.goal_orientation, obj.rlmm.goal_direction):
            point = target and (points.get((source, target)) or points.get((None, target)))
            if target and not point:
                warnings.append(f"{obj.name}: its {target.name} is hidden or deleted, used the middle of the front")
            if point and used.setdefault(id(point), obj) != obj:
                warnings.append(f"{obj.name}: shares its {target.name} with {used[id(point)].name}")
            chosen.append(point)
        goal, made = _goal(obj.evaluated_get(depsgraph), matrix, scale, *chosen)
        goals.append(goal)
        if not source:
            placed[obj] = goal
        made_points += made

    if len(pylons) != 1:
        raise ExportError(f"A map needs exactly one Pylon, this scene has {len(pylons)} (Add > RLMM Toolkit > Pylon)")
    if not spawns:
        raise ExportError("A map needs a Player Spawn (Add > RLMM Toolkit > Player Spawn)")
    warnings += looks.finish()
    nodes, kismet_warnings = kismet.to_udk(placed)
    warnings += kismet_warnings
    if not actors:
        warnings.append("There are no meshes to drive on")
    if not lights:
        warnings.append("There are no lights, the map will be dark")
    world = context.scene.rlmm
    all_points = [*points.values(), *made_points]
    return udk.Map(name, pylons[0], spawns, actors, lights, all_points, goals, boosts, udk.WorldSettings(
        tuple(world.scene_shadows), world.mirror_field_type, world.mirror_field_xy_rotation,
        world.kill_z * scale, world.soft_kill * scale, world.can_mirror_training), nodes), warnings


class RLMM_OT_export_udk(bpy.types.Operator, ExportHelper):
    """Export everything visible as a Rocket League map"""
    bl_idname = "rlmm.export_udk"
    bl_label = "Export UDK"

    filename_ext = ".udk"
    filter_glob: StringProperty(default="*.udk", options={'HIDDEN'})

    def execute(self, context):
        path = Path(bpy.path.abspath(self.filepath))
        try:
            scene_map, warnings = scene_to_map(context, _identifier(path.stem, set()))
            data = udk.write_map(scene_map)
            path.write_bytes(data)
        except (ExportError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        for warning in dict.fromkeys(warnings):                 # each once
            self.report({'WARNING'}, warning)
        self.report({'INFO'}, f"Exported {len(scene_map.actors)} meshes, {len(scene_map.lights)} lights, "
                              f"{len(scene_map.spawns)} player spawns, {len(scene_map.goals)} goals and "
                              f"{len(scene_map.boosts)} boosts to {path.name}")
        return {'FINISHED'}


def _draw_menu_item(self, context):
    self.layout.operator(RLMM_OT_export_udk.bl_idname, text="RLMM Toolkit Map (.udk)")


def register():
    bpy.utils.register_class(RLMM_OT_export_udk)
    bpy.types.TOPBAR_MT_file_export.append(_draw_menu_item)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_draw_menu_item)
    bpy.utils.unregister_class(RLMM_OT_export_udk)
