# SPDX-License-Identifier: GPL-3.0-or-later
"""File > Export > RLMM Toolkit Map (.udk): turns the scene into a Map for udk/package.py.

Blender is right-handed and Unreal left-handed, both with Z up, so Y is negated throughout. That
also turns Blender's counter-clockwise front faces into the clockwise ones Unreal wants.
"""
import hashlib
import json
import math
import re
from dataclasses import dataclass, replace
from pathlib import Path

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper
from mathutils import Matrix, Vector

from .. import __package__ as base_package
from ..kismet import export as kismet
from ..objects import archetypes, materials, physical_materials, tiles
from ..objects.add import (BLOCKING_VOLUME, BOOST_MATERIALS, BOOST_PAD, BOOST_PILL, CUBE_CAPTURE, DROPSHOT_TILE,
                           DYNAMIC_TRIGGER_VOLUME, FOG, FORCE_VOLUME, GAME_MESH, GOAL, GRAVITY_VOLUME, PARTICLE_SYSTEM,
                           PATH_NODE, PLAYER_SPAWN, POINT_IN_SPACE, POST_PROCESS_VOLUME, PYLON, SKELETAL_MESH, SOUND,
                           SWAG_LIGHT, DROPSHOT_TILE_WIDTH, TRIGGER_VOLUME, TYPE_KEY)
from ..objects.settings import LOOKS
from ..udk import classes as udk, package
from ..udk.definitions import (LIGHTING_CHANNELS, MAX_TEXTURE_SIZE, MAX_UV_CHANNELS, MAX_VERTICES, PARENT_MATERIALS,
                               POST_PROCESS_SWITCHES, TEXTURE, UNITS_PER_METER)
from . import collision, copies, matinee, textures
from .progress import Progress

SPAWN_HEIGHT = 83.0             # Unreal places these by their middle, the markers stand on the ground
PYLON_HEIGHT = 53.0
# Heights of a boost's pickup, effects and mesh above the ground
BOOSTS = {BOOST_PAD: ("Pad", (60.0, 0.0, 0.0)), BOOST_PILL: ("Pill", (72.0, 0.0, 4.0))}
# Each light of a SwagLight: its settings, where it shines, how much it shows in reflections, if it has shadows
SWAG_LIGHTS = [("down", (0, 0, -1), 1.0, True), ("up", (0, 0, 1), 1.0, False),
               ("x_plus", (1, 0, 0), 0.1, False), ("x_minus", (-1, 0, 0), 0.1, False),
               ("y_plus", (0, 1, 0), 0.1, False), ("y_minus", (0, -1, 0), 0.1, False)]
SWAG_LIGHT_SPACING = 128.0      # only to tell them apart in UDK: where a sun is makes no difference
SWAG_LIGHT_ICON = 0.5           # DrawScale of those without shadows, also only for UDK
VOLUMES = {BLOCKING_VOLUME: "BlockingVolume", DYNAMIC_TRIGGER_VOLUME: "DynamicTriggerVolume",
           FORCE_VOLUME: "ForceVolume_TA", GRAVITY_VOLUME: "GravityVolume",
           POST_PROCESS_VOLUME: "PostProcessVolume", TRIGGER_VOLUME: "TriggerVolume"}
CAR_FLOOR_SCALE = 1.0625        # the floor for cars is a bit larger than the tile, to leave no gaps
MOVING_ACTORS = {'InterpActor', 'CarDemoActor_TA'}      # any other mesh is a StaticMeshActor
LIGHT_KINDS = {'POINT': "PointLight", 'SUN': "DirectionalLight", 'SPOT': "SpotLight"}
# What can be left out of an export: its name in code, label, icon, and what's in it
COMPONENTS = [
    ("meshes", "Meshes", 'MESH_DATA', "StaticMeshActors, and the DynamicMeshActors of their materials"),
    ("actors", "Actors", 'OBJECT_DATA', "InterpActors, CarDemoActors, Dropshot Tiles and Particle Systems"),
    ("materials", "Materials", 'MATERIAL', "Materials and their textures. Without them, exporting is a lot faster"),
    ("gameplay", "Gameplay", 'USER', "The Pylon and Player Spawns. Only leave them out for levels that others stream"),
    ("boosts", "Boosts", 'MESH_CAPSULE', "Boost Pads and Boost Pills"),
    ("volumes", "Volumes", 'MOD_WIREFRAME', "Goals, with the points they refer to, and all other volumes"),
    ("logic", "Logic", 'EMPTY_SINGLE_ARROW', "Points In Space and Dynamic PathNodes"),
    ("lights", "Lights", 'LIGHT', "Lights, SwagLights and Fog"),
    ("cameras", "Cameras", 'CAMERA_DATA', "CameraActors and SceneCaptureCubeMapActors"),
    ("kismet", "Kismet", 'NODETREE', "The Kismet trees. What Generate KActor needs is part of Actors"),
    ("archetypes", "Archetypes", 'SPHERE', "What's in the collection Archetypes, and a variable in the "
     "Kismet for each that has none yet"),
    ("levels", "Streamed Levels", 'WORLD', "The list of levels in the sidebar")]
EVERYTHING = frozenset(name for name, *_ in COMPONENTS)


@dataclass(frozen=True)
class Options:
    """What to export and how."""
    components: frozenset = EVERYTHING
    selected: bool = False              # only selected objects
    collection: bool = False            # only what's in the active collection
    resize_textures: bool = True        # to a power of two
    texture_limit: int = MAX_TEXTURE_SIZE


class ExportError(Exception):
    pass


# ------------------------------------------------------------------ coordinates

def _mirror(v):
    return Vector((v.x, -v.y, v.z))


def _rotator(forward, up):
    """The (pitch, yaw, roll) whose X axis is `forward` and Z axis is `up`, both in Unreal space."""
    return tuple(round(angle * 65536 / math.tau) for angle in matinee.angles(forward, up))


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
        uvs = [read(layer.uv, "vector", 2) for layer in layers[:MAX_UV_CHANNELS]]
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
    if len(np.unique(joined, axis=0)) > MAX_VERTICES:
        size = MAX_VERTICES // 3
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


def _part(mesh, chosen, name):
    """A udk.Mesh with only some of the sections of another. `chosen`: their numbers"""
    section = np.repeat(np.arange(len(mesh.sections)), mesh.sections)
    used, triangles = np.unique(mesh.triangles[np.isin(section, chosen)], return_inverse=True)
    return replace(
        mesh, name=name, positions=mesh.positions[used], normals=mesh.normals[used], tangents=mesh.tangents[used],
        binormal_signs=mesh.binormal_signs[used], uvs=[uv[used] for uv in mesh.uvs], triangles=triangles.reshape(-1, 3),
        hulls=[], sections=[mesh.sections[i] for i in chosen],
        colors=None if mesh.colors is None else mesh.colors[used])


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


def _plain_mesh(name, corners, faces):
    """A udk.Mesh of flat faces, for collision. Their corners go clockwise as seen from the front."""
    corners = np.array(corners, np.float64)
    positions = np.concatenate([corners[list(face)] for face in faces])
    normals, triangles, first = [], [], 0
    for face in faces:
        a, b, c = corners[list(face[:3])]
        normal = np.cross(c - a, b - a)
        normals += [normal / np.linalg.norm(normal)] * len(face)
        triangles += [(first, first + k, first + k + 1) for k in range(1, len(face) - 1)]
        first += len(face)
    normals, triangles = np.array(normals), np.array(triangles, np.int32)
    uv = np.zeros((len(positions), 2))
    tangents, signs = _tangents(positions, normals, uv, triangles)
    return udk.Mesh(name, positions.astype(np.float32), normals, tangents, signs, [uv], triangles, [len(triangles)])


def _tile_pieces(scale, taken):
    """What a Dropshot tile refers to besides its own mesh: its collision, and an empty mesh.

    A mesh can't be stored without any triangles, so the empty one has one that is too small to see."""
    side = DROPSHOT_TILE_WIDTH * scale / 2
    corner = 2 * side / math.sqrt(3)
    empty = _plain_mesh(_identifier("Empty", taken), [(0, 0, 0), (0, 0.1, 0), (0.1, 0, 0)], [(0, 1, 2)])
    empty.solid = False
    return _plain_mesh(_identifier("DropshotTileCollision", taken), [
        (-corner / 2, -side, 0), (-corner, 0, 0), (-corner / 2, side, 0), (corner / 2, side, 0), (corner, 0, 0),
        (corner / 2, -side, 0)], [range(6)]), empty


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
    known = set()                       # the names of their images

    def __init__(self, taken, options, progress):
        self.enabled = "materials" in options.components
        self.resize, self.limit = options.resize_textures, options.texture_limit
        self.taken, self.converted, self.plain, self.unusable = taken, {}, set(), set()
        self.textures, self.used, self.unreadable, self.resized = {}, {}, set(), set()
        self.unnamed, self.kept = set(), set()
        self.images, self.progress = set(), progress

    @staticmethod
    def shown(obj, sections):
        """For each (slot, the mesh's material there): the Blender material the object shows, or None."""
        slots = obj.material_slots
        return [slots[i].material.original if i < len(slots) and slots[i].link == 'OBJECT'
                and slots[i].material else material for i, material in sections]

    def of(self, obj, sections):
        """The same as udk.Materials."""
        if not self.enabled:
            return [None] * len(sections)
        shown = self.shown(obj, sections)
        self.plain.update(material.name for material in shown
                          if material and not self.convert(material) and not materials.is_dummy(material))
        return [self.convert(material) for material in shown]

    def of_boost(self, obj, marker):
        """The udk.Material or udk.GameMaterial of a boost. One without either looks as usual."""
        slots = obj.material_slots
        own = self.convert(slots[0].material.original) if self.enabled and slots and slots[0].material else None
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
                for name, parameter in PARENT_MATERIALS[parent].parameters.items():
                    if parameter.kind == TEXTURE and name in values:
                        values[name] = self.texture(values[name], normal=name.startswith("Normal"))
                self.converted[material] = udk.Material(_identifier(material.name, self.taken), parent, values)
        return self.converted[material]

    def texture(self, source, normal):
        """`source`: an image or a color."""
        if (source, normal) not in self.textures:
            reference = None if isinstance(source, tuple) else \
                materials.parse_reference(source.rlmm.dummy_asset, "Texture2D")
            if reference:
                self.textures[source, normal] = udk.GameTexture(reference.path)
                return self.textures[source, normal]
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
        key = hashlib.md5(np.ascontiguousarray(picture)).digest(), picture.shape, srgb, normal, mipmaps, \
            self.resize, self.limit
        result = self.encoded.get(key)
        if not result:
            self.progress.before(f"Encoding {image.name}")
            result = textures.texture("", picture, srgb, normal, mipmaps, self.resize, self.limit)
        self.images.add(image.name)
        self.progress.step(_encoding_time(image, self.limit))
        result = replace(result, name=_identifier(image.name.rpartition(".")[0] or image.name, self.taken))
        self.used[key] = result
        limited = self.limit < MAX_TEXTURE_SIZE and \
            (result.width, result.height) == tuple(min(side, self.limit) for side in image.size)
        if (result.width, result.height) != tuple(image.size) and not limited:      # that is no surprise
            self.resized.add(f"{image.name} ({image.size[0]} x {image.size[1]} to {result.width} x {result.height})")
        elif not limited and textures.texture_size(*image.size) != tuple(image.size):
            self.kept.add(f"{image.name} ({image.size[0]} x {image.size[1]})")
        return result

    def finish(self):
        """Keep the textures for the next export. Returns the warnings."""
        _Materials.encoded, _Materials.known = self.used, self.images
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
        if self.kept:
            yield "Images that aren't a power of two, exported without mipmaps: " + ", ".join(sorted(self.kept))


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
        "channels": tuple(name for name, on in zip(LIGHTING_CHANNELS, settings.lighting_channels) if on)}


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
                                icon_scale=1.0 if shadows else SWAG_LIGHT_ICON,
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


# ------------------------------------------------------------------ cameras and reflections

def _camera(obj, matrix, scale, scene):
    # The corners of the picture, one unit in front of a perspective camera. This takes the scene's format into account
    corners = obj.data.view_frame(scene=scene)
    width = max(corner.x for corner in corners) - min(corner.x for corner in corners)
    turn = matrix.to_3x3()
    return udk.Camera(
        tuple(_mirror(matrix.translation) * scale),
        _rotator(_mirror(turn @ Vector((0, 0, -1))), _mirror(turn @ Vector((0, 1, 0)))),
        math.degrees(2 * math.atan2(width / 2, -corners[0].z)) if obj.data.type == 'PERSP' else 90.0)


def _fog(settings, location, scale):
    return udk.Fog(
        tuple(location), settings.fog_enabled, settings.fog_density, settings.fog_falloff, settings.fog_max_opacity,
        settings.fog_start_distance * scale, round(math.degrees(settings.fog_angle), 4),
        settings.fog_opposite_brightness, _color(settings.fog_opposite_color),
        settings.fog_brightness, _color(settings.fog_color))


def _cube_capture(obj, location, scale):
    settings = obj.original.rlmm
    chain = settings.capture_post_process
    return udk.CubeCapture(tuple(location), settings.capture_target, "" if chain == 'NONE' else chain,
                           settings.capture_frame_rate, settings.capture_max_time, settings.capture_near_plane * scale,
                           settings.capture_far_plane * scale)


# ------------------------------------------------------------------ volumes, goals and boosts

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


def _box(obj, matrix, scale):
    """The object's bounding box: the middle of its front, which is towards its own -Y, and its center, rotation and
    half its size as Unreal has them."""
    corners = [Vector(corner) for corner in obj.bound_box]
    low, high = (Vector(pick(c[k] for c in corners) for k in range(3)) for pick in (min, max))
    center = (low + high) / 2
    return matrix @ Vector((center.x, low.y, center.z)), (
        tuple(_mirror(matrix @ center) * scale), _facing(matrix.to_3x3()),
        tuple(abs(s) * (b - a) / 2 * scale for s, a, b in zip(matrix.to_scale(), low, high)))


def _is_box(obj):
    """Whether the object's faces only use the corners of its bounding box."""
    corners = [Vector(corner) for corner in obj.bound_box]
    size = max((corners[0] - corners[6]).length, 1e-6)
    return all(min((obj.data.vertices[i].co - corner).length for corner in corners) < 1e-4 * size
               for polygon in obj.data.polygons for i in polygon.vertices)


def _volume_shape(obj, matrix, scale, location, rotation):
    """The convex shape around the object's faces: (vertices, triangles), for an actor that's placed like this."""
    points, _ = collision.geometry(obj.data)
    points = np.array([_mirror(matrix @ Vector(point)) * scale for point in points]) - np.array(location)
    (sp, cp), (sy, cy), (sr, cr) = ((math.sin(a), math.cos(a)) for a in (v * math.tau / 65536 for v in rotation))
    axes = np.array([(cp * cy, cp * sy, sp), (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp),
                     (-cr * sp * cy - sr * sy, sr * cy - cr * sp * sy, cr * cp)])
    return collision.hull(points @ axes.T)


def _volume(obj, marker, matrix, scale, surface):
    """The udk.Volume. Objects in its settings are Blender's."""
    settings, values = obj.original.rlmm, []
    solid = marker == BLOCKING_VOLUME
    if solid:
        pass                                                    # what it has belongs to the brush
    elif marker == DYNAMIC_TRIGGER_VOLUME:
        values = [("bEnabled", "bool", settings.trigger_enabled)]
    elif marker == GRAVITY_VOLUME:
        values = [("GravityZ", "float", settings.gravity_z)]
    elif marker == FORCE_VOLUME:
        custom = settings.force_direction == 'EFD_Custom'
        values = [("ForceDirection", {"enum": "EForceDirection"}, settings.force_direction),
                  ("ConstantForceMode", {"enum": "EForceMode"}, settings.constant_force_mode),
                  ("EnterForceMode", {"enum": "EForceMode"}, settings.enter_force_mode),
                  ("ConstantForce", "float", settings.constant_force), ("EnterForce", "float", settings.enter_force),
                  ("CustomForceDirection", {"object": "Actor"}, settings.custom_force_direction if custom else None)]
    elif marker == POST_PROCESS_VOLUME:
        changed = [(name, "float" if isinstance(default, float) else "vector", getattr(settings, own))
                   for own, name, _, _, default in LOOKS if getattr(settings, "use_" + own)]
        changed.append(("Scene_InterpolationDuration", "float", settings.look_duration))
        names = {name for name, *_ in changed}
        # Unreal changes most things unless told not to
        switches = [(f"bOverride_{name}", "bool", name in names) for name in POST_PROCESS_SWITCHES]
        values = [("Priority", "float", settings.look_priority),
                  ("bOverrideWorldPostProcessChain", "bool", settings.look_override_chain),
                  ("Settings", {"struct": "PostProcessSettings"}, [*switches, *changed]),
                  ("bEnabled", "bool", settings.look_enabled)]
    placing = _box(obj, matrix, scale)[1]
    return udk.Volume(VOLUMES[marker], *placing, values, settings.blocking_channel if solid else None,
                      surface if solid else None,
                      None if _is_box(obj) else _volume_shape(obj, matrix, scale, *placing[:2]))


def _goal(obj, matrix, scale, orientation, direction):
    """The object's bounding box. Its front, towards its own -Y, is where the ball comes in.

    For each point that is None, it gets one in the middle of that side. Returns the goal and the new points."""
    front, box = _box(obj, matrix, scale)
    turn = matrix.to_3x3()
    made = [] if orientation and direction else [_point(front, turn, scale)]
    settings = obj.original.rlmm
    goal = udk.Goal(
        *box, orientation or made[0], direction or made[0],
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


# ------------------------------------------------------------------ actors with meshes

def _surface(material, taken):
    """The udk.Surface for a physical material."""
    return udk.Surface(
        _identifier(material.name, taken), material.sticky_wheels, material.consider_for_ground,
        round(material.ground_tolerance_z, 6), round(material.tire_friction_scale, 6),
        material.ak_switch_value.strip() if material.ak_switch_value.isascii() else "", round(material.friction, 6))


def lighting_names(settings):
    """The settings with a default of their own for each kind of mesh: Cast Shadow, precomputed shadows and channels."""
    if tiles.is_tile(settings.id_data):
        return "tile_cast_shadow", "tile_precomputed_shadows", "tile_channels"
    kind = "dynamic" if settings.actor_type in MOVING_ACTORS else "static"
    return "cast_shadow", f"{kind}_precomputed_shadows", f"{kind}_channels"


def _mesh_lighting(settings):
    """What udk.MeshActor calls the settings for shadows and lighting channels."""
    cast_shadow, precomputed, channels = (getattr(settings, name) for name in lighting_names(settings))
    return {"cast_shadow": cast_shadow, "dynamic_shadow": settings.cast_dynamic_shadow,
            "static_shadow": settings.cast_static_shadow, "self_shadow_only": settings.self_shadow_only,
            "precomputed_shadows": precomputed,
            "channels": tuple(name for name, on in zip(LIGHTING_CHANNELS, channels) if on)}


def _mesh_actor(marker, settings, surface):
    """What udk.MeshActor calls the object's settings."""
    if marker == DROPSHOT_TILE:
        return {"kind": "BreakOutActor_Platform_TA", "team": settings.tile_team,
                "max_damage": settings.tile_max_damage, "ball_indicator": settings.show_ball_indicator,
                "hidden": settings.hidden_game, **_mesh_lighting(settings)}
    if settings.actor_type in MOVING_ACTORS:
        return {"kind": settings.actor_type, "hidden": settings.hidden_game, **_mesh_lighting(settings)}
    return {"surface": surface, "channel": settings.rb_channel,
            "block_rigid_body": settings.block_rigid_body, "disable_all_rigid_body": settings.disable_all_rigid_body,
            "ball_indicator": settings.show_ball_indicator, "hidden": settings.hidden_game,
            **_mesh_lighting(settings)}


def _ball_reactors(obj, mesh, sections, placing, looks, shared, taken):
    """The faces whose material reacts to the ball once more, as a udk.MeshActor. A list of one, or empty.

    That takes a DynamicMeshActor_TA, which can't be solid. So as map makers do, it goes exactly over the static mesh,
    which stays complete and has the collision."""
    chosen = [i for i, material in enumerate(looks.shown(obj, sections)) if materials.reacts_to_ball(material)]
    if not chosen or obj.original.rlmm.hidden_game:            # it's only there to be seen
        return []
    if len(chosen) < len(sections):
        key = id(mesh), tuple(chosen)
        if key not in shared:                                   # with the whole mesh, so that its id stays taken
            shared[key] = _part(mesh, chosen, _identifier(f"{mesh.name}_Dynamic", taken)), mesh
        mesh = shared[key][0]
    look, settings = looks.of(obj, sections), obj.original.rlmm
    # The same lights should reach it, but what's Static there is Dynamic here
    channels = {"Dynamic" if name == "Static" else name for name in _mesh_lighting(settings)["channels"]}
    return [udk.MeshActor(mesh, *placing, materials=[look[i] for i in chosen], kind="DynamicMeshActor_TA",
                          ball_indicator=settings.show_ball_indicator,
                          channels=tuple(name for name in LIGHTING_CHANNELS if name in channels))]


def _is_standard_tile(mesh, outline):
    """Whether a tile's mesh is flat and shaped like Dropshot's own. outline: the first of _tile_pieces()"""
    points, corners = np.asarray(mesh.positions), np.asarray(outline.positions)
    limit = 0.01 * np.abs(corners).max()
    return bool((np.abs(points).max(axis=0) <= np.abs(corners).max(axis=0) + limit).all()) and all(
        np.linalg.norm(points - corner, axis=1).min() < limit for corner in corners)


def _finish_tiles(made, scale, taken):
    """Give Dropshot tiles their pieces and neighbors. made: (udk.MeshActor, size, object, what it's an instance of)

    Returns warnings."""
    if not made:
        return []
    (standard, empty), warnings = _tile_pieces(scale, taken), []
    solids = {}                         # {id of a tile's mesh: what the ball collides with}
    arrays = (np.array([actor.location for actor, *_ in made]), np.array([size for _, size, *_ in made]),
              np.array([actor.team for actor, *_ in made]))
    actors = {}
    for actor, _, obj, source in made:
        actors.setdefault((source, obj), []).append(actor)
    for i, (actor, _, obj, source) in enumerate(made):
        mesh = actor.mesh
        if id(mesh) not in solids:
            solids[id(mesh)] = standard if _is_standard_tile(mesh, standard) else replace(
                mesh, name=_identifier(f"{mesh.name}_Collision", taken), hulls=[], solid=True)
        actor.pieces = solids[id(mesh)], empty
        if obj.rlmm.tile_neighbor_mode == 'AUTO':
            actor.neighbors = [made[k][0] for k in tiles.near(i, *arrays, DROPSHOT_TILE_WIDTH * scale)]
            continue
        # In an instance, preferably the tiles next to it in there
        chosen = [actors.get((source, item.object)) or actors.get((None, item.object))
                  for item in obj.rlmm.tile_neighbors]
        actor.neighbors = [other for others in chosen if others for other in others]
        if missing := sum(not others for others in chosen):
            warnings.append(f"{obj.name}: {missing} of its {len(chosen)} neighbors aren't in the map")
    return warnings


# ------------------------------------------------------------------ streamed levels

def _streamed_levels(levels, scale):
    """The udk.StreamedLevels, and warnings."""
    found, warnings = {}, []
    for i, level in enumerate(levels, 1):
        name = re.sub(r"\.(udk|upk|umap)$", "", level.name.strip(), flags=re.IGNORECASE)
        if not name:
            warnings.append(f"Streamed level {i} has no name, skipped")
        elif not name.isascii():
            warnings.append(f"The streamed level {name} is skipped: names can only have plain letters")
        elif name.lower() in found:
            warnings.append(f"The streamed level {name} is in the list more than once, used the first")
        else:
            turn = level.rotation.to_matrix()
            # Unreal's Y axis is Blender's -Y
            axes = [tuple(_mirror(turn @ Vector(axis))) for axis in ((1, 0, 0), (0, -1, 0), (0, 0, 1))]
            found[name.lower()] = udk.StreamedLevel(name, tuple(_mirror(level.offset) * scale), axes)
    return list(found.values()), warnings


# ------------------------------------------------------------------ scene

def _collide(ball, obj, matrix, mesh, pairs):
    """Give the mesh of a ball the collision that its settings ask for. Returns a warning, or None."""
    if ball.collision == 'SPHERE':
        mesh.sphere = collision.sphere(mesh.positions)
        return None
    if ball.collision == 'UCX' and obj in pairs.found:
        mesh.hulls = pairs.shapes(obj, matrix)
    if mesh.hulls:
        return None
    mesh.hulls = [collision.automatic(mesh.positions, len(mesh.triangles))]
    return f"{ball.name}: no usable {collision.PREFIX}{obj.name}, so its collision is Auto" \
        if ball.collision == 'UCX' else None


def _archetypes(context, scale, looks, taken, pairs):
    """({object: udk.Ball or udk.MeshAsset}, warnings)"""
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = {item.original for item in depsgraph.ids}
    balls, found, warnings, names = {}, {}, [], set()
    for ball in context.scene.rlmm.archetypes:
        if not ball.object:
            warnings.append(f"{ball.name}: this archetype has no object, left out")
        elif ball.object in balls:
            warnings.append(f"{ball.name}: shares its object with {balls[ball.object].name}, left out")
        else:
            balls[ball.object] = ball
    for obj in archetypes.objects_in(context.scene):
        if collision.is_collision(obj):
            continue
        if obj.type != 'MESH' or TYPE_KEY in obj:
            warnings.append(f"{obj.name}: only meshes can be archetypes, left out")
            continue
        ball = balls.get(obj)
        name = ball.name if ball else obj.name
        matrix = obj.matrix_world.to_3x3().to_4x4()             # only its own shape matters, not where it is
        if abs(matrix.determinant()) < 1e-12:
            warnings.append(f"{name}: scaled to nothing, left out")
            continue
        if obj.modifiers and obj not in evaluated:
            warnings.append(f"{name}: its object is disabled or not in the view layer, so its modifiers aren't used")
        meshes = _meshes(obj.evaluated_get(depsgraph), matrix, scale, obj.name, taken)
        if len(meshes) != 1:
            warnings.append(f"{name}: {'too many vertices' if meshes else 'no faces'}, left out")
            continue
        (mesh, sections), = meshes
        if ball:
            if warning := _collide(ball, obj, matrix, mesh, pairs):
                warnings.append(warning)
            found[obj] = udk.Ball(_identifier(name, names), ball.base_ball, mesh, looks.of(obj, sections))
        else:
            if owner := pairs.owner(obj):
                mesh.hulls = pairs.shapes(owner, matrix)
            found[obj] = udk.MeshAsset(mesh.name, mesh, looks.of(obj, sections))
    return found, warnings


def _game_mesh(obj, matrix, scale, settings, traits, looks, warnings):
    """A list with the udk.MeshActor for one of the game's own meshes, or an empty one. The object only tells where it
    is, and which materials it has."""
    mesh = materials.parse_reference(settings.dummy_asset, "StaticMesh")
    if not mesh:
        warnings.append(f"{obj.name}: its Asset isn't like StaticMesh'Package.Group.Name', skipped")
        return []
    place, rotation, size = matrix.decompose()                  # mirrored things have a negative size
    if min(abs(value) for value in size) < 1e-6:
        warnings.append(f"{obj.name}: scaled to nothing, skipped")
        return []
    if _sheared(matrix.to_3x3()):
        warnings.append(f"{obj.name}: can't be slanted, exported straight")
    sections = [(i, slot.material and slot.material.original) for i, slot in enumerate(obj.material_slots)]
    if any(materials.reacts_to_ball(material) for _, material in sections):
        warnings.append(f"{obj.name}: DynamicMeshActor in its material is ignored, because that needs your own mesh")
    axes = [_mirror(rotation @ Vector(axis)) for axis in ((1, 0, 0), (0, 0, 1))]
    return [udk.MeshActor(udk.GameMesh(mesh.path), tuple(_mirror(place) * scale), _rotator(*axes),
                          tuple(size * (scale / UNITS_PER_METER)), materials=looks.of(obj, sections), **traits)]


def _component(obj, marker):
    """Which of the COMPONENTS an object belongs to. None for what isn't exported."""
    if marker and marker != GAME_MESH:
        return "gameplay" if marker in (PLAYER_SPAWN, PYLON) else "boosts" if marker in BOOSTS else \
            "volumes" if marker in (GOAL, *VOLUMES) else {
                POINT_IN_SPACE: "logic", PATH_NODE: "logic", SWAG_LIGHT: "lights", FOG: "lights",
                CUBE_CAPTURE: "cameras", DROPSHOT_TILE: "actors", PARTICLE_SYSTEM: "actors",
                SKELETAL_MESH: "actors", SOUND: "actors"}.get(marker)
    if obj.type == 'MESH':                                      # curves, text and such come up as meshes too
        return "actors" if obj.original.rlmm.actor_type in {'InterpActor', 'CarDemoActor_TA'} else "meshes"
    return {'LIGHT': "lights", 'CAMERA': "cameras"}.get(obj.type)


def _within_limits(context, options):
    """A function that tells whether an object instance is part of what the options limit the export to."""
    layer = context.view_layer
    if options.selected and not layer.objects.selected:
        raise ExportError("Nothing is selected, and Limit To Selected Objects is on")
    members = set(layer.active_layer_collection.collection.all_objects) if options.collection else ()

    def check(instance):
        obj = (instance.parent if instance.is_instance else instance.object).original
        return (not options.selected or obj.select_get(view_layer=layer)) and \
            (not options.collection or obj in members)
    return check


# About how many seconds things take. Only for the progress bar, so just their proportions matter
_READ_TRIANGLE, _WRITE_TRIANGLE, _ENCODE_PIXEL, _EACH = 4e-6, 18e-6, 7e-7, 1e-3


def _encoding_time(image, limit):
    if image.name in _Materials.known:
        return _EACH
    width, height = (min(side, limit) for side in image.size)
    return _ENCODE_PIXEL * width * height


def _reading_time(mesh):
    return _EACH + _READ_TRIANGLE * (len(mesh.loops) - 2 * len(mesh.polygons))


def _writing_time(mesh):
    return _EACH + _WRITE_TRIANGLE * len(mesh.triangles)


def _estimate(depsgraph, within_limits, options):
    """About how long it takes to read everything, and to write it. Meshes and images only count once."""
    meshes, used = {}, set()
    for instance in depsgraph.object_instances:
        obj = instance.object
        if obj.type == 'MESH' and within_limits(instance) and obj.data.as_pointer() not in meshes:
            triangles = len(obj.data.loops) - 2 * len(obj.data.polygons)
            meshes[obj.data.as_pointer()] = _reading_time(obj.data), _EACH + _WRITE_TRIANGLE * triangles
            used.update(slot.material.original for slot in obj.material_slots if slot.material)
    images = {node.image for material in used if materials.surface_group(material)
              for node in material.node_tree.nodes if node.type == 'TEX_IMAGE' and node.image}
    reading, writing = (sum(times) for times in zip(*meshes.values())) if meshes else (0.0, 0.0)
    if "materials" in options.components:
        reading += sum(_encoding_time(image, options.texture_limit) for image in images)
    return reading, writing


def _instances(depsgraph, places):
    """What's in the scene: (instance, its matrix, number of the copy, where that is in the object's own space).
    places: {object: [the Matrix of each of its copies]}, for those that have any. The last value is None for others."""
    made = {}                                                   # {object: how many of its instances there were}
    for instance in depsgraph.object_instances:
        obj, matrix = instance.object.original, instance.matrix_world.copy()
        own = instance.is_instance and instance.parent.original == obj          # made by geometry nodes
        if own and obj.get(TYPE_KEY):                           # its places are known already
            continue
        if own:
            made[obj] = made.get(obj, 0) + 1
            yield instance, matrix, made[obj] - 1, instance.parent.matrix_world.inverted_safe() @ matrix
        elif obj in places:
            for number, place in enumerate(places[obj]):
                yield instance, matrix @ place, number, place
        else:
            yield instance, matrix, 0, None


def scene_to_map(context, name, options=Options(), progress=Progress()):
    """Everything visible in the view layer that the options ask for. Returns (udk.Map, warnings)."""
    for obj in context.objects_in_mode:
        obj.update_from_editmode()
    with copies.found(context, archetypes.objects_in(context.scene)) as (places, warnings):
        return _to_map(context, name, options, progress, places, warnings)


def _to_map(context, name, options, progress, places, warnings):
    components, within_limits = options.components, _within_limits(context, options)
    materials.apply_choices()
    physical_materials.upgrade()
    units = context.scene.unit_settings
    scale = UNITS_PER_METER * (units.scale_length if units.system != 'NONE' else 1.0)
    actors, lights, spawns, pylons, goals, boosts, volumes = [], [], [], [], [], [], []
    cameras, captures, fogs, emitters = [], [], [], []
    tiles_made = []                     # (udk.MeshActor, size, object, what it's an instance of)
    placed = {}                         # {object: what it is in the map}, for Kismet
    repeats = {}                        # {object: what its other copies are in the map}, if modifiers made some
    bodies = {}                         # {object: [(matrix, place in the object, all that a copy is in the map)]}
    floor_actors = []                   # what cars drive on when a tile is gone
    kactors = []                        # (udk.MeshActor, the one it follows): the collision of InterpActors
    spare = set()                       # the ids of points that are only exported if a goal needs them
    points, goal_objects = {}, []       # points by what the object is an instance of, itself, and which copy
    spots = {}                          # {the same: its matrix}
    shared, taken = {}, {"theworld", "brush", "archetypes"}
    surfaces = {None: None}             # {physical material: udk.Surface}
    looks = _Materials(taken, options, progress)

    not_in_level = set(archetypes.objects_in(context.scene))
    pairs = collision.Pairs(context, scale)

    depsgraph = context.evaluated_depsgraph_get()
    reading, writing = _estimate(depsgraph, within_limits, options)
    progress.stage("Reading objects", reading / (reading + writing or 1.0), reading)
    for instance, matrix, number, place in _instances(depsgraph, places):
        obj = instance.object
        if not instance.show_self or (instance.parent if instance.is_instance else obj).original in not_in_level:
            continue
        if collision.is_collision(obj.original):                # comes with the mesh it's for
            continue
        marker = obj.original.get(TYPE_KEY)
        component = _component(obj, marker)
        wanted = component in components and within_limits(instance)
        if not wanted and component != "logic":
            continue
        location = _mirror(matrix.translation) * scale
        turn = matrix.to_3x3()
        settings = obj.original.rlmm
        source = instance.parent.original if instance.is_instance else None
        if source == obj.original:                              # geometry nodes made it, so it's still the object
            source = None
        if (physical := settings.physical_material) not in surfaces:
            surfaces[physical] = _surface(physical, taken)
            if not physical.ak_switch_value.isascii():
                warnings.append(f"{physical.name}: an Ak Switch Value can only have plain letters, left out")
        surface = surfaces[physical]
        before = spawns, pylons, boosts, lights, volumes, actors, cameras, captures, fogs, emitters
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
        elif marker in (POINT_IN_SPACE, PATH_NODE):
            point = points[source, obj.original, number] = _point(matrix.translation, turn, scale)
            spots[source, obj.original, number] = matrix
            point.moves = marker == PATH_NODE
            if not wanted:
                spare.add(id(point))
        elif marker in (GOAL, *BOOSTS, *VOLUMES):
            if min(abs(s) for s in matrix.to_scale()) < 1e-6:
                warnings.append(f"{obj.name}: scaled to nothing, skipped")
                continue
            if _sheared(turn) and (marker not in VOLUMES or _is_box(obj)):
                warnings.append(f"{obj.name}: can't be slanted, exported straight")
            if marker == GOAL:
                goal_objects.append((obj.original, matrix, source, number, place))      # until all points are known
                if not _is_box(obj):
                    warnings.append(f"{obj.name}: goals are always boxes, exported as the box around it")
            elif marker in VOLUMES:
                volumes.append(_volume(obj, marker, matrix, scale, surface))
                if not collision.is_convex(*collision.geometry(obj.data)):
                    warnings.append(f"{obj.name}: volumes can't be hollow or have dents, exported as the convex shape "
                                    "around it")
            else:
                boosts.append(_boost(obj, marker, matrix, scale, looks.of_boost(obj, marker)))
        elif marker == SWAG_LIGHT:
            lights += _swag_light(obj, matrix, scale)
        elif marker == CUBE_CAPTURE:
            captures.append(_cube_capture(obj, location, scale))
        elif marker == FOG:
            fogs.append(_fog(settings, location, scale))
        elif marker == PARTICLE_SYSTEM:
            if template := materials.parse_reference(settings.particle_system, "ParticleSystem"):
                _, rotation, size = matrix.decompose()
                axes = [_mirror(rotation @ Vector(axis)) for axis in ((1, 0, 0), (0, 0, 1))]
                emitters.append(udk.Emitter(template.path, tuple(location), _rotator(*axes), tuple(size)))
            else:
                warnings.append(f"{obj.name}: its Asset isn't like ParticleSystem'Package.Group.Name', skipped")
        elif marker == GAME_MESH:
            traits = _mesh_actor(marker, settings, surface)
            made = _game_mesh(obj, matrix, scale, settings, traits, looks, warnings)
            actors += made
            if traits.get("kind") == "InterpActor" and settings.generate_kactor:
                kactors += [(replace(actor, materials=[], kind="KActor", hidden=True, surface=surface), actor)
                            for actor in made]
        elif marker in (SKELETAL_MESH, SOUND):
            kind = "Skeletal meshes" if marker == SKELETAL_MESH else "Sounds"
            warnings.append(f"{obj.name}: {kind} can't be exported yet, skipped")
        elif obj.type == 'CAMERA':
            if settings.camera_actor:
                cameras.append(_camera(obj, matrix, scale, context.scene))
                if obj.data.type != 'PERSP':
                    warnings.append(f"{obj.name}: the game's cameras always have perspective, exported with a field "
                                    "of view of 90 degrees")
        elif obj.type == 'LIGHT':
            if obj.data.type not in LIGHT_KINDS:
                warnings.append(f"{obj.name}: {obj.data.type.title()} lights have no Unreal equivalent, skipped")
            elif light := _light(obj, matrix, scale):
                lights.append(light)
        elif obj.type == 'MESH':
            traits = _mesh_actor(marker, settings, surface)
            follow = traits.get("kind") == "InterpActor" and settings.generate_kactor
            solid = "heavy" if follow else "convex" if marker else ""
            shape = settings.kactor_collision if follow else 'UCX'
            owner = None if marker or shape != 'UCX' else pairs.owner(obj.original)
            # With instances of the mesh and of its collision, the first one gets all of that
            together = bool(owner and place and pairs.is_arranged(owner))
            bare = together and number > 0
            _, rotation, size = matrix.decompose()
            straight = min(size) > 1e-6 and all(
                abs(a - b) < 1e-4 * max(size) for made, row in
                zip(rotation.to_matrix() @ Matrix.Diagonal(size), turn) for a, b in zip(made, row))
            if straight:
                # Unreal can place this itself, so objects with the same geometry share one mesh
                stretch = None
                if shape == 'SPHERE':                           # Unreal leaves spheres out if they're stretched
                    if max(size) - min(size) > 1e-4 * max(size):
                        stretch, size = tuple(size), Vector((1, 1, 1))
                    size = Vector((size.x,) * 3)
                key = obj.data.as_pointer(), solid, owner, shape, stretch, bare
                if key not in shared:
                    shared[key] = _meshes(obj, Matrix.Diagonal((*(stretch or (1, 1, 1)), 1)), scale,
                                          obj.data.name, taken)
                    progress.step(_reading_time(obj.data))
                meshes = shared[key]
                axes = [_mirror(turn @ Vector(axis)) for axis in ((1, 0, 0), (0, 0, 1))]
                placing = tuple(location), _rotator(*axes), tuple(size)
            else:
                # Sheared, mirrored or flattened: only the geometry itself can hold that
                if abs(turn.determinant()) < 1e-12:
                    warnings.append(f"{obj.name}: scaled to nothing, skipped")
                    continue
                meshes, placing = _meshes(obj, matrix, scale, obj.name, taken), (tuple(location),)
                progress.step(_reading_time(obj.data))
            for i, (mesh, _) in enumerate(meshes):
                if mesh.hulls or mesh.sphere or not mesh.solid:     # shared, and done already
                    continue
                if owner:
                    # If the mesh had to be split, the first part has all of it
                    mesh.solid = not i and not bare
                    if mesh.solid:
                        mesh.hulls = pairs.shapes(owner, Matrix() if straight else matrix,
                                                  place if together else Matrix())
                elif shape == 'SPHERE':
                    mesh.solid = not i                          # the same goes for this
                    if mesh.solid:
                        mesh.sphere = collision.sphere(np.concatenate([part.positions for part, _ in meshes]))
                if solid and mesh.solid and not mesh.hulls and not mesh.sphere:
                    mesh.hulls = [collision.automatic(mesh.positions, len(mesh.triangles))]
                mesh.heavy = solid == "heavy"
            made = [udk.MeshActor(mesh, *placing, materials=looks.of(obj, sections), **traits)
                    for mesh, sections in meshes]
            reactors = [actor for mesh, sections in meshes
                        for actor in _ball_reactors(obj, mesh, sections, placing, looks, shared, taken)] \
                if looks.enabled else []
            if "kind" not in traits:
                made += reactors
            elif reactors:
                warnings.append(f"{obj.name}: DynamicMeshActor in its material is ignored, because that needs a "
                                "StaticMeshActor")
            actors += made
            if follow:
                kactors += [(udk.MeshActor(actor.mesh, *placing, kind="KActor", hidden=True,
                                           surface=surface), actor) for actor in made]
            if marker == DROPSHOT_TILE:
                tiles_made += [(actor, max(size), obj.original, source) for actor in made]
                if settings.tile_car_collision:
                    # Its own copy, because the tile's is only as solid as its convex shape
                    kept = key if straight else (obj.name, *map(tuple, turn))
                    floors = shared.setdefault((kept, "floor"), [
                        replace(mesh, name=_identifier(f"{mesh.name}_CarCollision", taken), hulls=[])
                        for mesh, _ in meshes])
                    x, y, z = placing[2] if straight else (1.0, 1.0, 1.0)
                    floor_scale = x * CAR_FLOOR_SCALE, y * CAR_FLOOR_SCALE, z
                    floor_actors += [udk.MeshActor(
                        mesh, placing[0], placing[1] if straight else (0, 0, 0), floor_scale, hidden=True,
                        channel="RBCC_VehicleBlocker") for mesh in floors]
        if not source:
            made = [item for items, count in zip(before, counts) for item in items[count:]]
            made += [points[None, obj.original, number]] if marker in (POINT_IN_SPACE, PATH_NODE) else []
            if made:
                if obj.original in placed:
                    repeats.setdefault(obj.original, []).append(made[0])
                placed.setdefault(obj.original, made[0])
                bodies.setdefault(obj.original, []).append((matrix, place, made))

    made_points, moved, used = [], {}, {}
    for obj, matrix, source, number, place in goal_objects:
        chosen = []
        for target in (obj.rlmm.goal_orientation, obj.rlmm.goal_direction):
            keys = [(origin, target, copy) for origin in (source, None) for copy in (number, 0)]
            key = next((key for key in keys if key in points), None)
            point = points.get(key)
            if point and place and key[2] == 0 and place != Matrix():           # each copy has its own, moved along
                if (key, obj, source, number) not in moved:
                    spot = matrix @ (matrix @ place.inverted_safe()).inverted_safe() @ spots[key]
                    moved[key, obj, source, number] = _point(spot.translation, spot.to_3x3(), scale)
                    made_points.append(moved[key, obj, source, number])
                point = moved[key, obj, source, number]
            if target and not point:
                warnings.append(f"{obj.name}: its {target.name} is hidden or deleted, used the middle of the front")
            if point and used.setdefault(id(point), obj) != obj:
                warnings.append(f"{obj.name}: shares its {target.name} with {used[id(point)].name}")
            chosen.append(point)
        goal, new_points = _goal(obj.evaluated_get(depsgraph), matrix, scale, *chosen)
        goals.append(goal)
        if not source:
            if obj in placed:
                repeats.setdefault(obj, []).append(goal)
            placed.setdefault(obj, goal)
        made_points += new_points

    spare -= {id(point) for goal in goals for point in (goal.orientation, goal.direction)}
    placed = {obj: item for obj, item in placed.items() if id(item) not in spare}
    repeats = {id(placed[obj]): items for obj, items in repeats.items() if obj in placed}

    in_package = {}                     # {object: udk.Ball or udk.MeshAsset}
    if "archetypes" in components:
        in_package, archetype_warnings = _archetypes(context, scale, looks, taken, pairs)
        placed.update(in_package)
        warnings += archetype_warnings

    warnings += _finish_tiles(tiles_made, scale, taken)
    for volume in volumes:
        for i, (name, kind, value) in enumerate(volume.settings):
            if isinstance(value, bpy.types.Object):
                if value not in placed:
                    warnings.append(f"The force of a volume goes by {value.name}, which isn't in the map")
                volume.settings[i] = name, kind, placed.get(value)

    playable = "gameplay" in components
    advice = ". For a level that others stream, switch off Gameplay" if options.selected or options.collection else ""
    if playable and len(pylons) != 1:
        raise ExportError(f"A map needs exactly one Pylon, this {'export' if advice else 'scene'} has {len(pylons)} "
                          f"(Add > RLMM Toolkit > Gameplay > Pylon){advice}")
    if playable and not spawns:
        raise ExportError(f"A map needs a Player Spawn (Add > RLMM Toolkit > Gameplay > Player Spawn){advice}")
    warnings += [*looks.finish(), *pairs.warnings]
    animations = {}
    if "kismet" in components:
        bodies = {obj: body for obj, body in bodies.items() if obj in placed}
        animations, matinee_warnings = matinee.animations(context, kismet.tracks(), bodies, scale, _identifier)
        warnings += matinee_warnings
    nodes, kismet_warnings = kismet.to_udk(
        placed, kactors, "kismet" in components, in_package, animations, repeats)
    warnings += kismet_warnings
    if playable and "meshes" in components and not any(
            actor.kind == "StaticMeshActor" for actor in (*actors, *floor_actors)):
        warnings.append("There are no meshes to drive on")
    if playable and "lights" in components and not lights:
        warnings.append("There are no lights, the map will be dark")
    world = context.scene.rlmm
    all_points = [*(point for point in points.values() if id(point) not in spare), *made_points]
    levels, level_warnings = _streamed_levels(world.streamed_levels if "levels" in components else (), scale)
    warnings += level_warnings
    actors += [kactor for kactor, _ in kactors] + floor_actors
    chain = world.world_post_process_chain
    world_settings = udk.WorldSettings(
        title=world.title.strip(), author=world.author.strip(), post_process="" if chain == 'NONE' else chain,
        bloom=world.enable_bloom, bloom_scale=world.bloom_scale, bloom_threshold=world.bloom_threshold,
        bloom_tint=_color(world.bloom_tint), scene_high_lights=tuple(world.scene_high_lights),
        scene_mid_tones=tuple(world.scene_mid_tones), scene_shadows=tuple(world.scene_shadows),
        mirror_type=world.mirror_field_type, mirror_rotation=world.mirror_field_xy_rotation,
        kill_z=world.kill_z * scale, soft_kill=world.soft_kill * scale, can_mirror_training=world.can_mirror_training)
    balls, assets = ([item for item in in_package.values() if isinstance(item, kind)]
                     for kind in (udk.Ball, udk.MeshAsset))
    return udk.Map(name, pylons[0] if pylons else None, spawns, actors, lights, all_points, goals, boosts,
                   world_settings, volumes, nodes, levels, cameras, captures, fogs, emitters, balls, assets), warnings


def last_export(scene):
    """The path and options of the scene's last export, or None."""
    try:
        options = json.loads(scene.rlmm.last_export)
        path = Path(options.pop("path"))
    except (ValueError, TypeError, AttributeError, KeyError):
        return None
    return (path, options) if path.suffix.lower() == ".udk" else None


class _ExportOptions:
    """The settings of an export as properties of an operator, and the export itself."""
    use_selection: BoolProperty(
        name="Selected Objects", description="Only export selected objects", default=False)
    use_active_collection: BoolProperty(
        name="Active Collection", description="Only export objects in the active collection and the ones inside it. "
        "With Gameplay off, each collection can be a level of its own", default=False)
    resize_textures: BoolProperty(
        name="Resize Non-Power-of-2 Textures", description="Change each side of a texture to the nearest power of two. "
        "Otherwise such textures keep their size, but have no mipmaps", default=True)
    max_texture_size: EnumProperty(
        name="Maximum Size", description="Larger textures are made smaller, which makes test maps faster to export",
        items=[(str(size), str(size), "") for size in (512, 1024, 2048, 4096)], default=str(MAX_TEXTURE_SIZE))
    __annotations__.update({f"export_{name}": BoolProperty(name=label, description=what, default=True)
                            for name, label, _, what in COMPONENTS})
    option_names = tuple(__annotations__)

    def export(self, context, path):
        options = Options(frozenset(name for name in EVERYTHING if getattr(self, f"export_{name}")),
                          self.use_selection, self.use_active_collection, self.resize_textures,
                          int(self.max_texture_size))
        try:
            with Progress(context) as progress:
                scene_map, warnings = scene_to_map(context, _identifier(path.stem, set()), options, progress)
                meshes = {id(mesh): mesh for actor in scene_map.actors for mesh in (actor.mesh, *actor.pieces)
                          if not isinstance(mesh, udk.GameMesh)}
                progress.stage("Writing meshes", 1.0, sum(map(_writing_time, meshes.values())))
                data = package.write_map(scene_map, lambda mesh: progress.step(_writing_time(mesh)))
                progress.stage("Saving", 1.0, 0)
                path.write_bytes(data)
        except (ExportError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        summary = f"Exported {path.name}"
        limits = ["the selection"] * options.selected + ["the active collection"] * options.collection
        if limits:
            summary += f". Limited to {' and '.join(limits)}"
        if left_out := [label for name, label, *_ in COMPONENTS if name not in options.components]:
            summary += f". Left out: {', '.join(left_out)}"
        if folder := context.preferences.addons[base_package].preferences.copy_folder:
            copy = Path(bpy.path.abspath(folder), path.name)
            try:
                if copy.resolve() != path.resolve():
                    copy.write_bytes(data)
                    summary += f". Copied to {copy.parent}"
            except OSError as error:
                warnings.append(f"The map was exported, but couldn't be copied: {error}")
        for warning in dict.fromkeys(warnings):                 # each once
            self.report({'WARNING'}, warning)
        self.report({'INFO'}, summary)
        context.scene.rlmm.last_export = json.dumps(
            {"path": str(path)} | {name: getattr(self, name) for name in self.option_names})
        return {'FINISHED'}


class RLMM_OT_export_udk(_ExportOptions, bpy.types.Operator, ExportHelper):
    """Export what's visible as a Rocket League map"""
    bl_idname = "rlmm.export_udk"
    bl_label = "Export UDK"
    bl_options = {'UNDO', 'PRESET'}     # undo, because the scene remembers the export

    filename_ext = ".udk"
    filter_glob: StringProperty(default="*.udk", options={'HIDDEN'})
    # ExportHelper's own would become part of presets
    filepath: StringProperty(name="File Path", subtype='FILE_PATH', maxlen=1024, options={'HIDDEN', 'SKIP_PRESET'})

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        header, body = layout.panel("rlmm_export_include")
        header.label(text="Include")
        if body:
            column = body.column(heading="Limit To")
            column.prop(self, "use_selection")
            column.prop(self, "use_active_collection")
        header, body = layout.panel("rlmm_export_components")
        header.label(text="Components")
        if body:
            body.use_property_split = False
            grid = body.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
            for name, _, icon, _ in COMPONENTS:
                grid.prop(self, f"export_{name}", toggle=True, icon=icon)
        header, body = layout.panel("rlmm_export_textures")
        header.label(text="Textures")
        if body:
            column = body.column()
            column.use_property_split = False
            column.prop(self, "resize_textures")
            body.prop(self, "max_texture_size")
        if folder := context.preferences.addons[base_package].preferences.copy_folder:
            layout.label(text=f"Also copied to {folder}", icon='DUPLICATE')

    def execute(self, context):
        return self.export(context, Path(bpy.path.abspath(self.filepath)))


class RLMM_OT_export_again(_ExportOptions, bpy.types.Operator):
    """Export to the same file as last time, with the same options"""
    bl_idname = "rlmm.export_again"
    bl_label = "Export Again"

    @classmethod
    def poll(cls, context):
        if last_export(context.scene):
            return True
        cls.poll_message_set("This scene hasn't been exported yet")
        return False

    @classmethod
    def description(cls, context, properties):
        last = last_export(context.scene)
        return f"{cls.__doc__}" + (f":\n{last[0]}" if last else "")

    def execute(self, context):
        path, options = last_export(context.scene)
        for name in self.option_names:
            self.properties.property_unset(name)
            try:
                setattr(self, name, options[name])
            except (KeyError, TypeError):                       # from another version: keep the default
                pass
        return self.export(context, path)


_PRESETS = str(Path(__file__).parents[1] / "assets")                 # Blender looks for a folder "presets" in it


def _draw_menu_item(self, context):
    self.layout.operator(RLMM_OT_export_udk.bl_idname, text="RLMM Toolkit Map (.udk)")


def register():
    bpy.utils.register_class(RLMM_OT_export_udk)
    bpy.utils.register_class(RLMM_OT_export_again)
    bpy.utils.register_preset_path(_PRESETS)
    bpy.types.TOPBAR_MT_file_export.append(_draw_menu_item)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_draw_menu_item)
    bpy.utils.unregister_preset_path(_PRESETS)
    bpy.utils.unregister_class(RLMM_OT_export_again)
    bpy.utils.unregister_class(RLMM_OT_export_udk)
