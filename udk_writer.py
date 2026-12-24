# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes Rocket League maps as uncompressed UE3 packages (version 868, what UDK 2015 saves).

Knows nothing about Blender. Everything here is in Unreal space: left-handed, Z up, 1 unit = 1 cm,
rotators as (pitch, yaw, roll) with 65536 to a full turn.

A package is a list of names, a list of imports (objects in other packages, referred to by name)
and a list of exports (objects stored here). References are 0 for none, +N for export N and -N for
import N. An object is its NetIndex, its properties that differ from the class defaults, and then
native data whose layout depends on the class.
"""
import hashlib
import struct
from dataclasses import dataclass, field

import numpy as np

pack = struct.pack

# Object flags, as UDK sets them
ACTOR = 0x0207000100000000              # has a script state frame
INNER = 0x0007000100000000
STREAMED = 0x0007000000000000
EDITOR_ACTOR = 0x0234000100000000       # not loaded by the game
EDITOR_INNER = 0x0004000100000000
ASSET = 0x0007000400000000              # public, so it can be used from outside its parent
MATERIAL = 0x0007000500000000

MAX_VERTICES = 65535                    # index buffers are 16-bit
MAX_UV_CHANNELS = 4
MAX_LEAF_TRIANGLES = 5
MAX_TEXTURE_SIZE = 4096
PHYSX_DATA_VERSION = 34079889
STICKY_WALLS = "StickyWalls"


# ------------------------------------------------------------------ the engine's materials

SCALAR, VECTOR, TEXTURE = "Scalar", "Vector", "Texture"


@dataclass
class Parameter:
    """Something a material instance can change. The guid is that of the expression it belongs to."""
    kind: str
    guid: str
    default: object = None


@dataclass
class ParentMaterial:
    """A material in the engine's EngineDebugMaterials package, by its name there."""
    guid: str
    parameters: dict


_VERTEX_PAINT = {
    "SpecularMultValue": Parameter(SCALAR, "D4D65423-43D76084-49B12DA4-677A6609", 1.0),
    "SpecPower": Parameter(SCALAR, "E3E1940B-48CEEE17-CD632B90-B149EB05", 15.0),
    "Emissive": Parameter(TEXTURE, "83DB6666-4F336C5B-EBC60AB4-2F4AB045"),
    "EmissiveMultiply": Parameter(SCALAR, "FF470B90-42E67F6D-5E28CDBB-473F5F87", 10.0),
    "NormalMultiply": Parameter(VECTOR, "4BA727E8-48652F4E-2683C5B9-7C0822D1", (1.0, 1.0, 1.0, 1.0))}

PARENT_MATERIALS = {
    # Diffuse2 to Diffuse by the vertices' alpha, times their color
    "VertexPaint_2Tex_Color": ParentMaterial("905D5BA8-4836D1C5-FA121184-76FB3087", {
        "Diffuse": Parameter(TEXTURE, "58E49976-497C1059-FBF50696-4A94CA86"),
        "Diffuse2": Parameter(TEXTURE, "968C694F-41E7A9D0-B05477AF-CEC75175"),
        "Normal": Parameter(TEXTURE, "5C3956C4-4C358858-AF034E91-6C9C27DA"),
        "Normal2": Parameter(TEXTURE, "48D402D7-4E60FE46-4A4D569D-1A544867"),
        "Spec": Parameter(TEXTURE, "3900E298-406195EE-947190A7-F5CA9242"), **_VERTEX_PAINT}),
    # The sum of the four, times the vertices' red, green, blue and alpha
    "VertexPaint_4Tex": ParentMaterial("9AD24AA6-454BDF74-16B867B9-7ACB5F10", {
        "Diffuse": Parameter(TEXTURE, "F7031B51-4F96FCED-15BBE5A9-A38214D0"),
        "Diffuse2": Parameter(TEXTURE, "91B61AC3-4A3EF175-2E66869E-9CEBAD08"),
        "Diffuse3": Parameter(TEXTURE, "082438DD-4333E431-EB8AE9AB-4F505974"),
        "Diffuse4": Parameter(TEXTURE, "5E0302EC-4FD1240B-D15CED9F-D80D23FE"),
        "Normal": Parameter(TEXTURE, "02824343-4121F8C2-BA5273AA-6971CCFD"),
        "Normal2": Parameter(TEXTURE, "F0157DF5-4188AD64-B8193281-D8799F34"),
        "Normal3": Parameter(TEXTURE, "12F7829B-4F283F10-BCAD75B3-FA4E32EF"),
        "Normal4": Parameter(TEXTURE, "86147938-4FF5C9B7-79A7F7B2-36982D58"),
        "Spec": Parameter(TEXTURE, "3900E298-406195EE-947190A7-F5CA9242"), **_VERTEX_PAINT}),
    "LevelColorationLitMaterial": ParentMaterial("666A8337-498B0A5F-8D7A0BBA-39A2D709", {
        "Color": Parameter(VECTOR, "5222EDDE-4926B482-8A0D60A2-FC49F05B", (0.5, 0.5, 0.5, 0.0))}),
    "LevelColorationUnlitMaterial": ParentMaterial("B7A32600-4C5C25D9-F0C1199C-89C84A94", {
        "Color": Parameter(VECTOR, "5F85042F-4E921373-782FB1A2-7CF4356E", (1.0, 0.0, 0.0, 0.0))}),
}


# ------------------------------------------------------------------ what a map is made of

@dataclass
class Mesh:
    """Triangles are clockwise seen from the front."""
    name: str
    positions: np.ndarray               # (vertices, 3)
    normals: np.ndarray                 # (vertices, 3)
    tangents: np.ndarray                # (vertices, 3)
    binormal_signs: np.ndarray          # (vertices,) of -1 or 1
    uvs: list                           # one (vertices, 2) array per channel, at least one
    triangles: np.ndarray               # (triangles, 3)
    sections: list                      # how many triangles have each material, in order
    colors: np.ndarray = None           # (vertices, 4) of uint8 as blue, green, red, alpha, or none
    hull: tuple = None                  # its collision as a convex shape: (vertices, triangles). None: every triangle
    heavy: bool = False                 # for the hull
    solid: bool = True                  # False: it never collides


@dataclass
class Texture:
    name: str
    width: int
    height: int
    format: str                         # a value of EPixelFormat
    mips: list                          # (width, height, data), largest first
    srgb: bool = True
    normal: bool = False                # a normal map
    mipmaps: bool = True                # False is UDK's TMGS_NoMipmaps


@dataclass
class Material:
    """An instance of one of the PARENT_MATERIALS."""
    name: str
    parent: str
    values: dict                        # floats, (r, g, b, a) and Textures by parameter name


@dataclass
class GameMaterial:
    """One that comes with the game, so the map only refers to it."""
    kind: str                           # "Material" or "MaterialInstanceConstant"
    path: str                           # "Package.Group.Name"


@dataclass
class MeshActor:
    mesh: Mesh
    location: tuple
    rotation: tuple = (0, 0, 0)
    scale: tuple = (1.0, 1.0, 1.0)
    sticky: bool = False                # wheels hold on to it
    materials: list = field(default_factory=list)       # (Game)Material or None for each of the mesh's sections
    channel: str = "RBCC_Default"       # a value of ERBCollisionChannel
    block_rigid_body: bool = True
    disable_all_rigid_body: bool = False
    ball_indicator: bool = True
    kind: str = "StaticMeshActor"       # or another key of _MESH_ACTORS
    hidden: bool = False                # in the game
    # Dropshot tiles
    team: int = 0
    max_damage: int = 2
    neighbors: list = field(default_factory=list)       # other MeshActors
    pieces: tuple = ()                  # Meshes: its collision, and an empty one


# What light and objects can have in common: a light only reaches objects that share a channel with it
LIGHTING_CHANNELS = ("BSP", "Static", "Dynamic", "CompositeDynamic", "Skybox", *(f"Unnamed_{i}" for i in range(1, 7)))
LIGHT_CHANNELS = LIGHTING_CHANNELS[:4]  # the ones a light normally has


@dataclass
class Light:
    kind: str                           # "PointLight", "SpotLight" or "DirectionalLight"
    location: tuple
    rotation: tuple                     # shines along its own +X
    color: tuple                        # (r, g, b), 0 to 255
    brightness: float
    shadows: bool = True                # any at all
    static_shadows: bool = True
    dynamic_shadows: bool = True
    shadow_quality: str = "SFQ_High"    # a value of EShadowFilterQuality
    shadow_color: tuple = (0.342697,) * 3       # what shadows are multiplied by
    channels: tuple = LIGHT_CHANNELS
    radius: float = 1024.0              # point and spot
    inner_angle: float = 0.0            # spot, degrees from the axis
    outer_angle: float = 44.0
    specular: float = None              # how much it shows in reflections. None leaves that to the game
    icon_scale: float = 1.0             # of its icon in UDK


@dataclass
class Spawn:
    location: tuple
    rotation: tuple
    team: int = 1
    primary: bool = True


@dataclass
class Pylon:
    location: tuple                     # the ball spawns here
    field_size: tuple = (20000.0, 20000.0, 20000.0)
    field_extent: tuple = (20000.0, 20000.0, 200.0)


@dataclass
class Point:
    """A place and a direction that other objects can refer to."""
    location: tuple
    rotation: tuple


@dataclass
class Goal:
    location: tuple                     # center of the box a ball has to be in to score
    rotation: tuple
    extent: tuple                       # half its size
    orientation: Point                  # in the opening, looking onto the field. Has to be in Map.points
    direction: Point                    # normally the same
    team: int = 0
    points: int = 1
    enabled: bool = True
    indicator: bool = True
    only_from_direction: bool = False


@dataclass
class Volume:
    """A box that does something to what's inside."""
    kind: str                           # the class, such as "TriggerVolume"
    location: tuple                     # its center
    rotation: tuple
    extent: tuple                       # half its size
    settings: list = field(default_factory=list)        # as in KismetNode
    channel: str = None                 # a value of ERBCollisionChannel, if it isn't the usual one


# Every bOverride_ in PostProcessSettings that is on by default, and the others that Volume.settings may use
POST_PROCESS_SWITCHES = (
    "EnableBloom", "EnableDOF", "EnableMotionBlur", "EnableSceneEffect", "AllowAmbientOcclusion",
    "OverrideRimShaderColor", "Bloom_Scale", "Bloom_Threshold", "Bloom_Tint", "Bloom_ScreenBlendThreshold",
    "Bloom_InterpolationDuration", "DOF_FalloffExponent", "DOF_BlurKernelSize", "DOF_BlurBloomKernelSize",
    "DOF_MaxNearBlurAmount", "DOF_MaxFarBlurAmount", "DOF_FocusType", "DOF_FocusInnerRadius",
    "DOF_FocusDistance", "DOF_FocusPosition", "DOF_InterpolationDuration", "Scene_Desaturation",
    "Scene_HighLights", "Scene_MidTones", "Scene_Shadows", "Scene_InterpolationDuration", "RimShader_Color",
    "RimShader_InterpolationDuration", "Scene_Colorize", "Scene_ImageGrainScale")


@dataclass
class Boost:
    """A boost pickup, its effects, and the game's own mesh underneath."""
    kind: str                           # "Pad" or "Pill"
    pickup: tuple                       # locations
    effects: tuple
    mesh: tuple
    rotation: tuple
    amount: float                       # 1 is a full tank
    scale: tuple = (1.0, 1.0, 1.0)
    material: object = None             # a (Game)Material for the mesh, or None for the mesh's own


@dataclass
class WorldSettings:
    scene_shadows: tuple = (0.04, 0.04, 0.04)
    mirror_type: str = "MFT_XY"         # a value of the game's EMirrorFieldType
    mirror_rotation: int = 180
    kill_z: float = -2500.0
    soft_kill: float = -2000.0
    can_mirror_training: bool = False


@dataclass
class StreamedLevel:
    """Another level that the game loads together with this one."""
    name: str                           # its file name without the extension
    offset: tuple = (0.0, 0.0, 0.0)
    axes: list = None                   # where its X, Y and Z axes point. None: not turned


@dataclass
class Reference:
    """Something outside the map, such as SoundCue'Package.Group.Name'."""
    package: str                        # of the class
    kind: str                           # the class
    path: str


@dataclass
class KismetImpulse:
    """An input or output that sets off others."""
    name: str
    delay: float = 0.0
    disabled: bool = False
    hidden: bool = False
    links: list = field(default_factory=list)           # for outputs: (KismetNode, which of its inputs)
    inside: object = None               # for sequences: the KismetNode inside that this stands for


@dataclass
class KismetVariable:
    """A connector for variables."""
    name: str
    kind: str                           # the class of variables that fit
    kind_package: str = "Engine"
    links: list = field(default_factory=list)           # KismetNodes
    setting: str = ""                   # what the variables replace
    writes: bool = False
    never_read: bool = False
    modifies: bool = False
    any_kind: bool = False
    hidden: bool = False
    least: int = 1
    most: int = 255
    inside: object = None               # as above


@dataclass
class KismetNode:
    """`settings`: (name, type, value) of those that aren't at their default, with types as in kismet_nodes.json."""
    kind: str
    package: str = "Engine"
    version: int = 1
    title: str = ""
    location: tuple = (0, 0)
    settings: list = field(default_factory=list)
    inputs: list = field(default_factory=list)          # KismetImpulse
    outputs: list = field(default_factory=list)         # KismetImpulse
    variables: list = field(default_factory=list)       # KismetVariable
    events: list = field(default_factory=list)          # (name, [KismetNode])
    nodes: list = field(default_factory=list)           # of a sequence: what's in it
    is_matinee: bool = False


@dataclass
class Map:
    name: str
    pylon: Pylon
    spawns: list                        # at least one
    actors: list = field(default_factory=list)
    lights: list = field(default_factory=list)
    points: list = field(default_factory=list)
    goals: list = field(default_factory=list)
    boosts: list = field(default_factory=list)
    world: WorldSettings = field(default_factory=WorldSettings)
    volumes: list = field(default_factory=list)
    kismet: list = field(default_factory=list)          # KismetNodes, whose settings may refer to the objects above
    levels: list = field(default_factory=list)          # StreamedLevels


# ------------------------------------------------------------------ package

def _fstring(text):
    return pack("<i", len(text) + 1) + text.encode("latin-1") + b"\0" if text else pack("<i", 0)


class _Package:
    def __init__(self):
        self._names, self._imports, self._import_refs, self._exports = {}, [], {}, []
        self._guid_count = 0
        self.levels = []                                                # names of the packages of streamed levels

    # -- names

    def name(self, text):
        """A name is an index and a number: Wall_2 is stored as ("Wall", 3)."""
        base, _, tail = text.rpartition("_")
        number = 0
        if base and tail.isdigit() and str(int(tail)) == tail and len(tail) < 9:
            text, number = base, int(tail) + 1
        return pack("<2i", self._names.setdefault(text, len(self._names)), number)

    # -- objects

    def import_(self, *path):
        """path: (class package, class, name) from the outermost package inwards. Returns a reference."""
        outer = 0
        for class_package, class_name, name in path:
            key = (outer, class_name, name)
            if key not in self._import_refs:
                self._imports.append(self.name(class_package) + self.name(class_name)
                                     + pack("<i", outer) + self.name(name))
                self._import_refs[key] = -len(self._imports)
            outer = self._import_refs[key]
        return outer

    def class_(self, package, name):
        return self.import_(("Core", "Package", package), ("Core", "Class", name))

    def default(self, package, owner, component_class, component, component_package="Engine"):
        """A component in a class's defaults, which placed components inherit from."""
        return self.import_(("Core", "Package", package), (package, owner, f"Default__{owner}"),
                            (component_package, component_class, component))

    def asset(self, path, *objects):
        """Something in one of the game's packages. path: "Package.Group.Subgroup", objects: as in import_."""
        return self.import_(*(("Core", "Package", part) for part in path.split(".")), *objects)

    def name_of(self, ref):
        """The name that an object was exported with."""
        return self._exports[ref - 1]["text"]

    def export(self, class_ref, outer, name, flags, archetype=0):
        """Reserve an object, so others can refer to it before its contents are known."""
        self._exports.append({"class": class_ref, "outer": outer, "name": self.name(name), "text": name, "flags": flags,
                              "archetype": archetype, "body": None, "net_index": 0, "bulk": []})
        return len(self._exports)

    def _fill(self, ref, prefix, props, native, bulk=()):
        body = prefix + pack("<i", 0) + b"".join(props) + self.name("None")
        self._exports[ref - 1].update(body=body + native, net_index=len(prefix),
                                      bulk=[len(body) + at for at in bulk])

    def fill_object(self, ref, props=(), native=b"", bulk=()):
        """`bulk`: where in `native` the bulk data headers are; their file offsets are filled in later."""
        self._fill(ref, b"", props, native, bulk)

    def fill_component(self, ref, props=(), native=b""):
        self._fill(ref, pack("<i", 0), props, native)

    def fill_actor(self, ref, props=(), native=b""):
        cls = self._exports[ref - 1]["class"]
        #            node, state node, probe mask, latent action, state stack, offset
        self._fill(ref, pack("<2iIHii", cls, cls, 0xFFFFFFFF, 0, 0, -1), props, native)

    # -- properties

    def value(self, kind, value, refer):
        """(property type, its extra data, the value as bytes) for a type of kismet_nodes.json."""
        if isinstance(kind, dict):
            if "array" in kind:
                encoded = [self.value(kind["array"], item, refer) for item in value]
                return "ArrayProperty", b"", pack("<i", len(encoded)) + b"".join(data for _, _, data in encoded)
            if "struct" in kind:
                data = b"".join(self.setting(*item, refer) for item in value) + self.name("None")
                return "StructProperty", self.name(kind["struct"]), data
            if "enum" in kind:
                return "ByteProperty", self.name(kind["enum"]), self.name(value)
            return "ObjectProperty", b"", pack("<i", refer(value))
        if kind == "bool":
            return "BoolProperty", pack("<B", value), b""                       # the value is in the tag
        if kind == "byte":
            return "ByteProperty", self.name("None"), pack("<B", value)
        if kind in ("int", "float"):
            return kind.title() + "Property", b"", pack("<i" if kind == "int" else "<f", value)
        if kind == "string":
            return "StrProperty", b"", _fstring(value)
        if kind == "name":
            return "NameProperty", b"", self.name(value or "None")
        if kind == "color":
            r, g, b, a = (min(max(round(c * 255), 0), 255) for c in value)
            return "StructProperty", self.name("Color"), bytes((b, g, r, a))
        if kind == "rotator":                                                   # degrees
            return "StructProperty", self.name("Rotator"), pack("<3i", *(round(c * 65536 / 360) for c in value))
        struct_name = {"vector": "Vector", "vector2d": "Vector2D", "linearcolor": "LinearColor"}[kind]
        return "StructProperty", self.name(struct_name), pack(f"<{len(value)}f", *value)

    def setting(self, name, kind, value, refer):
        kind, extra, data = self.value(kind, value, refer)
        return self._tag(name, kind, data, extra)

    def _tag(self, name, kind, value, extra=b"", index=0):
        return self.name(name) + self.name(kind) + pack("<2i", len(value), index) + extra + value

    def bool(self, name, value):
        return self._tag(name, "BoolProperty", b"", pack("<B", bool(value)))    # the value is in the tag

    def byte(self, name, value):
        return self._tag(name, "ByteProperty", pack("<B", value), self.name("None"))

    def enum(self, name, kind, value):
        return self._tag(name, "ByteProperty", self.name(value), self.name(kind))

    def int(self, name, value):
        return self._tag(name, "IntProperty", pack("<i", value))

    def float(self, name, value, index=0):
        return self._tag(name, "FloatProperty", pack("<f", value), index=index)

    def object(self, name, ref):
        return self._tag(name, "ObjectProperty", pack("<i", ref))

    def objects(self, name, refs):
        return self.array(name, len(refs), pack(f"<{len(refs)}i", *refs))

    def array(self, name, count, data):
        return self._tag(name, "ArrayProperty", pack("<i", count) + data)

    def string(self, name, value):
        return self._tag(name, "StrProperty", _fstring(value))

    def name_(self, name, value):
        return self._tag(name, "NameProperty", self.name(value))

    def struct(self, name, kind, value):
        """`value`: packed bytes for the simple structs, a list of properties for the others."""
        if not isinstance(value, bytes):
            value = b"".join(value) + self.name("None")
        return self._tag(name, "StructProperty", value, self.name(kind))

    def vector(self, name, value):
        return self.struct(name, "Vector", pack("<3f", *value))

    def rotator(self, name, value):
        return self.struct(name, "Rotator", pack("<3i", *value))

    def guid(self, name):
        return self.struct(name, "Guid", self.new_guid())

    def lighting_channels(self, *names):
        return self.struct("LightingChannels", "LightingChannelContainer",
                           [self.bool(n, True) for n in ("bInitialized", *names)])

    def known_guid(self, name, text):
        return self.struct(name, "Guid", pack("<4I", *(int(part, 16) for part in text.split("-"))))

    def new_guid(self):
        """Unique within the map, but the same every time the same map is written."""
        self._guid_count += 1
        return hashlib.md5(b"%d %d" % (self._guid_count, len(self._names))).digest()

    # -- file

    def _summary(self, size, offsets, guid):
        names, imports, exports, depends = offsets
        return b"".join([
            pack("<I2Hi", 0x9E2A83C1, 868, 0, size), _fstring("None"),
            pack("<I", 0x00020001),                                     # allow download, contains map
            pack("<7i", len(self._names), names, len(self._exports), exports,
                 len(self._imports), imports, depends),
            pack("<4i", size, 0, 0, 0),                                 # guid tables and thumbnails: none
            guid, pack("<4i", 1, len(self._exports), len(self._names), len(self._exports)),
            pack("<2i", 12791, 0), pack("<2i", 0, 0),                   # engine, cooker; not compressed
            guid[:4], pack("<i", len(self.levels)), *map(_fstring, self.levels), pack("<i", 0)])

    def to_bytes(self):
        names = b"".join(_fstring(n) + pack("<Q", 0x0007001000000000) for n in self._names)
        imports = b"".join(self._imports)
        start = len(self._summary(0, (0, 0, 0, 0), bytes(16)))
        at_imports = start + len(names)
        at_exports = at_imports + len(imports)
        at_depends = at_exports + 68 * len(self._exports)
        depends = pack("<i", 0) * len(self._exports)
        size = at_depends + len(depends)

        table, bodies, offset = [], [], size
        for index, e in enumerate(self._exports):
            body = bytearray(e["body"])
            struct.pack_into("<i", body, e["net_index"], index)
            for at in e["bulk"]:
                struct.pack_into("<i", body, at + 12, offset + at + 16)     # the payload's file offset
            table.append(pack("<3i", e["class"], 0, e["outer"]) + e["name"]
                         + pack("<iQ2iIi", e["archetype"], e["flags"], len(body), offset, 0, 0) + bytes(20))
            bodies.append(bytes(body))
            offset += len(body)
        rest = b"".join([names, imports, *table, depends, *bodies])
        guid = hashlib.md5(rest).digest()
        return self._summary(size, (start, at_imports, at_exports, at_depends), guid) + rest


# ------------------------------------------------------------------ static meshes

def _bulk_array(element_size, data):
    return pack("<2i", element_size, len(data) // element_size) + data


def _packed_normals(vectors, w):
    out = np.empty((len(vectors), 4), np.uint8)
    out[:, :3] = np.clip(vectors * 127.5 + 127.5, 0, 255)               # truncated, as UDK does
    out[:, 3] = w
    return out


def _collision_tree(positions, triangles):
    """Compact kDOP tree: returns (nodes, the triangles' indices in leaf order).

    A complete binary tree that halves the triangles, along the axis they spread most on, until a
    leaf holds at most 5. Leaves aren't stored. A node has one byte per side of its box (3 mins, 3
    maxs): at most one child is inset there, 128+q for the first and 127-q for the second, by q/127
    of the box's size. Rounding down keeps boxes slightly too big. A zeroed spare ends the array.
    """
    corners = positions[triangles].astype(np.float64)
    low, high, centers = corners.min(axis=1), corners.max(axis=1), corners.mean(axis=1)
    leaves = 1
    while leaves * MAX_LEAF_TRIANGLES < len(triangles):
        leaves *= 2
    nodes = np.zeros((leaves, 6), np.uint8)
    order = []

    def visit(node, ids, box):
        if node >= leaves - 1:
            order.append(ids)
            return
        spread = centers[ids]
        axis = int(np.argmax(spread.max(axis=0) - spread.min(axis=0)))
        ids = ids[np.argsort(spread[:, axis], kind="stable")]
        half = (len(ids) + 1) // 2
        halves = ids[:half], ids[half:]
        exact = [(low[h].min(axis=0), high[h].max(axis=0)) for h in halves]
        children = [[box[0].copy(), box[1].copy()] for _ in halves]
        for k in range(3):
            size = box[1][k] - box[0][k]
            for side in (0, 1):
                if size <= 0:
                    nodes[node, side * 3 + k] = 1                       # flat: any inset is zero
                    continue
                insets = [abs(e[side][k] - box[side][k]) for e in exact]
                child = 0 if insets[0] >= insets[1] else 1
                q = max(0, int(insets[child] / size * 127) - 1)
                nodes[node, side * 3 + k] = 128 + q if child == 0 else 127 - q
                children[child][side][k] += (1 - 2 * side) * size * q / 127
        for c in (0, 1):
            visit(2 * node + 1 + c, halves[c], children[c])

    visit(0, np.arange(len(triangles)), (low.min(axis=0), high.max(axis=0)))
    return nodes, np.concatenate(order)


def _streaming_factor(positions, uv, triangles):
    """World units per unit of UV, the way UDK picks it: the lower quartile over all triangles."""
    corners, coords = positions[triangles].astype(np.float64), uv[triangles].astype(np.float64)
    world = np.linalg.norm(corners[:, 1:] - corners[:, :1], axis=2)     # the two edges at the first corner
    texture = np.linalg.norm(coords[:, 1:] - coords[:, :1], axis=2)
    mapped = texture.prod(axis=1) > 1e-16
    if not mapped.any():
        return 0.0
    ratios = np.sort((world[mapped] / texture[mapped]).max(axis=1))[::-1]
    return float(ratios[int(len(ratios) * 0.75)])


# FStaticMeshTriangle: the source geometry, which UDK rebuilds the mesh from
_RAW_TRIANGLE = np.dtype([
    ("positions", "<f4", (3, 3)), ("uvs", "<f4", (3, 8, 2)), ("colors", "u1", 12),
    ("material", "<i4"), ("fragment", "<i4"), ("smoothing", "<u4"), ("num_uvs", "<i4"),
    ("tangent_x", "<f4", (3, 3)), ("tangent_y", "<f4", (3, 3)), ("tangent_z", "<f4", (3, 3)),
    ("override_basis", "<i4"), ("explicit_normals", "<i4")])


def _static_mesh(mesh, guid, body=0):
    """Native data of a StaticMesh, and where in it the bulk data header is."""
    positions, triangles = mesh.positions.astype("<f4"), mesh.triangles
    count, uvs = len(positions), mesh.uvs[:MAX_UV_CHANNELS]
    low, high = positions.min(axis=0), positions.max(axis=0)
    center = (low + high) / 2
    radius = float(np.linalg.norm(positions - center, axis=1).max())
    materials = np.repeat(np.arange(len(mesh.sections)), mesh.sections)
    nodes, order = _collision_tree(positions, triangles)
    tree = np.column_stack([triangles, materials])[order].astype("<u2")

    raw = np.zeros(len(triangles), _RAW_TRIANGLE)
    raw["positions"] = positions[triangles]
    for channel, uv in enumerate(uvs):
        raw["uvs"][:, :, channel] = uv[triangles]
    raw["colors"] = 255 if mesh.colors is None else mesh.colors[triangles].reshape(-1, 12)
    raw["num_uvs"], raw["explicit_normals"] = len(uvs), 1
    raw["tangent_z"], raw["material"] = mesh.normals[triangles], materials
    raw = raw.tobytes()

    out = [
        pack("<7f", *center, *((high - low) / 2), radius),
        pack("<i", body),                                               # none if it collides per triangle
        pack("<6f", *low, *high), _bulk_array(6, nodes.tobytes()), _bulk_array(8, tree.tobytes()),
        pack("<i", 18), bytes(16),                                      # version, unused
        pack("<i", 1)]                                                  # one level of detail
    bulk_at = sum(map(len, out))
    out += [pack("<I3i", 0, len(triangles), len(raw), 0), raw, pack("<i", len(mesh.sections))]
    first = 0
    for index, size in enumerate(mesh.sections):
        used = triangles[first:first + size]
        # material (left to the components), collision x2, shadows, first index, triangles, vertex range, index
        out.append(pack("<9i", 0, 1, 1, 1, first * 3, size, used.min(), used.max(), index))
        out.append(pack("<3iB", 1, first * 3, size, 0))                 # one fragment: all of it
        first += size

    stride = 8 + 4 * len(uvs)
    vertices = np.empty((count, stride), np.uint8)
    vertices[:, 0:4] = _packed_normals(mesh.tangents, 128)
    vertices[:, 4:8] = _packed_normals(mesh.normals, np.where(mesh.binormal_signs > 0, 255, 0))
    for channel, uv in enumerate(uvs):
        halves = np.ascontiguousarray(uv.astype("<f2"))
        vertices[:, 8 + 4 * channel:12 + 4 * channel] = halves.view(np.uint8).reshape(count, 4)
    colors = pack("<2i", 0, 0) if mesh.colors is None else (
        pack("<2i", 4, count) + _bulk_array(4, mesh.colors.astype(np.uint8).tobytes()))
    out += [pack("<2i", 12, count), _bulk_array(12, positions.tobytes()),
            pack("<4i", len(uvs), stride, count, 0), _bulk_array(stride, vertices.tobytes()),
            colors, pack("<i", count)]

    edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    edges = np.unique(np.sort(edges, axis=1), axis=0)
    # Only used by tessellated materials: corners, edges, corners again.
    adjacency = triangles[:, [0, 1, 2, 0, 1, 1, 2, 2, 0, 0, 1, 2]]
    out += [_bulk_array(2, i.astype("<u2").tobytes()) for i in (triangles, edges, adjacency)]

    factors = [_streaming_factor(positions, uv, triangles) for uv in uvs]
    out += [pack("<i", 1), bytes(24), guid, pack("<2i", 3, 4),
            pack("<4f", *(factors + [0.0] * 4)[:4]), pack("<3i", 1, 0, 0)]
    return b"".join(out), bulk_at


# ------------------------------------------------------------------ the map

def _empty_model(ref, polys, linked, guid):
    """Native data of a BSP model with nothing in it. Linked is set on the builder brush only."""
    return b"".join([
        bytes(28), pack("<6i", 12, 0, 12, 0, 64, 0), pack("<4i", ref, 0, 24, 0), pack("<3i", 4, 0, polys),
        pack("<4i", 4, 0, 4, 0), pack("<2i", 1, linked), pack("<2i", 4, 0), pack("<3i", 0, 36, 0),
        guid, pack("<i", 0)])


# A box brush the way UDK's cube builder makes it: corners by the sign of (x, y, z), sides by corner
_CORNERS = np.array([(1, -1, -1), (1, -1, 1), (-1, -1, 1), (-1, -1, -1),
                     (-1, 1, 1), (-1, 1, -1), (1, 1, 1), (1, 1, -1)])
_SIDES = [(0, 1, 2, 3), (3, 2, 4, 5), (5, 4, 6, 7), (7, 6, 1, 0), (2, 1, 6, 4), (0, 3, 5, 7)]
_DIRECTIONS = np.array([(0, -1, 0), (-1, 0, 0), (0, 0, -1), (0, 1, 0), (1, 0, 0), (0, 0, 1)])
_SIDE_AXES = [(0, 1, 2), (1, 3, 2), (3, 4, 2), (4, 0, 2), (5, 3, 1), (2, 3, 4)]     # normal, texture U and V
_VOLUME_FLAGS = 3584
_LIGHTMASS = pack("<2if i 5f".replace(" ", ""), 0, 0, 1.0, 0, 2.0, 0.0, 1.0, 1.0, 1.0)


def _box_model(ref, polys, extent, guid):
    """Native data of the Model of a box, and of its Polys. `extent` is half the box's size."""
    corners = _CORNERS * np.array(extent, np.float64)
    vectors = lambda values: np.asarray(values, "<f4").tobytes()
    normals = [_DIRECTIONS[axes[0]] for axes in _SIDE_AXES]
    distances = [float(np.abs(normal) @ np.array(extent)) for normal in normals]

    nodes = b"".join(
        pack("<4f3i2Hi4i4B2i", *normal, distance, 4 * i, i, 0, 0, 0, 0, i + 1 if i < 5 else -1, -1, -1, -1,
             0, 0, 4, 0, -1, -1) for i, (normal, distance) in enumerate(zip(normals, distances)))
    surfaces = b"".join(
        pack("<iI6i4ff2i", 0, _VOLUME_FLAGS, side[0], *axes, -1, 0, *normal, distance, 32.0, 3, 0)
        for side, axes, normal, distance in zip(_SIDES, _SIDE_AXES, normals, distances))
    vertices = b"".join(pack("<2i4f", corner, -1, 0, 0, 0, 0) for side in _SIDES for corner in side)
    hull = pack("<7i", 0, 1, 2, 3, 4, 5, -1) + vectors([-np.array(extent), extent])
    model = b"".join([
        pack("<7f", 0, 0, 0, *extent, float(np.linalg.norm(extent))),
        _bulk_array(12, vectors(_DIRECTIONS)), _bulk_array(12, vectors(corners)), _bulk_array(64, nodes),
        pack("<2i", ref, 6), surfaces, _bulk_array(24, vertices), pack("<3i", 4, 0, polys),
        _bulk_array(4, hull), pack("<2i", 4, 0), pack("<2i", 1, 0), pack("<2i", 4, 0), pack("<3i", 8, 36, 0),
        guid, pack("<i", 1), _LIGHTMASS])

    def polygons(none):
        """`none`: the name None, which only the package can encode."""
        return pack("<3i", 6, 6, polys) + b"".join(b"".join([
            vectors(corners[side[0]]), vectors(_DIRECTIONS[list(axes)]), pack("<i", 4), vectors(corners[list(side)]),
            pack("<Ii", _VOLUME_FLAGS, 0), none, pack("<3i", 0, i, -1), pack("<fi", 32.0, 3), _LIGHTMASS, none])
            for i, (side, axes) in enumerate(zip(_SIDES, _SIDE_AXES)))
    return model, polygons


def _box_collision(p, extent):
    """The BrushAggGeom property for the same box: one convex shape, with what PhysX and Unreal look up in it."""
    corners = _CORNERS[[1, 7, 6, 2, 3, 5, 4, 0]] * np.array(extent, np.float64)
    triangles = [7, 2, 1, 7, 0, 2, 3, 7, 4, 3, 0, 7, 3, 2, 0, 3, 6, 2,
                 5, 3, 4, 5, 6, 3, 6, 1, 2, 6, 5, 1, 5, 7, 1, 5, 4, 7]
    # Planes are stored W first. Here they hold the corners' coordinates, 4 corners at a time.
    grouped = corners.reshape(2, 4, 3).transpose(0, 2, 1)[:, :, [3, 0, 1, 2]]
    faces = np.array([(1, 0, 0), (0, -1, 0), (0, 0, 1), (-1, 0, 0), (0, 1, 0), (0, 0, -1)], np.float64)
    planes = np.column_stack([np.abs(faces) @ np.array(extent), faces])
    floats = lambda name, values: p.array(name, len(values), np.asarray(values, "<f4").tobytes())
    shape = b"".join([
        floats("VertexData", corners), floats("PermutedVertexData", grouped.reshape(6, 4)),
        p.array("FaceTriData", 36, pack("<36i", *triangles)),
        floats("EdgeDirections", [(0, 0, 1), (0, 1, 0), (1, 0, 0)]), floats("FaceNormalDirections", faces[:3]),
        floats("FacePlaneData", planes),
        p.struct("ElemBox", "Box", pack("<6fB", *(-e for e in extent), *extent, 1)), p.name("None")])
    return p.struct("BrushAggGeom", "KAggregateGeom", [p.array("ConvexElems", 1, shape)])


def _distinct(directions, signed):
    """Without those that are the same, or opposite if not `signed`."""
    kept = np.empty((0, 3))
    for direction in directions:
        along = kept @ direction
        if not np.any((along if signed else np.abs(along)) > 1 - 1e-5):
            kept = np.vstack([kept, direction])
    return kept


def _convex_shape(p, vertices, triangles):
    """An element of ConvexElems. `triangles` may face either way."""
    vertices = np.asarray(vertices, np.float64)
    a, b, c = (vertices[triangles[:, k]] for k in range(3))
    normals = np.cross(b - a, c - a)
    size = np.linalg.norm(normals, axis=1)
    inwards = np.einsum("ij,ij->i", normals, a - vertices.mean(axis=0)) < 0
    triangles = np.where(inwards[:, None], triangles, triangles[:, ::-1])       # UDK has them face inwards
    normals = np.where(inwards[:, None], -normals, normals) / np.maximum(size, 1e-12)[:, None]
    solid = size > 1e-3
    faces = _distinct(normals[solid], signed=True)

    sides = {}                                                  # {edge: the normals beside it}
    for triangle, normal in zip(triangles[solid], normals[solid]):
        for k in range(3):
            sides.setdefault(tuple(sorted((triangle[k], triangle[k - 1]))), []).append(normal)
    edges = np.array([vertices[one] - vertices[other] for (one, other), beside in sides.items()
                      if len(beside) != 2 or beside[0] @ beside[1] < 1 - 1e-5])
    edges /= np.linalg.norm(edges, axis=1)[:, None]

    # Planes are stored W first. Here they hold the vertices' coordinates, 4 vertices at a time.
    padded = np.vstack([vertices, np.repeat(vertices[-1:], -len(vertices) % 4, axis=0)])
    grouped = padded.reshape(-1, 4, 3).transpose(0, 2, 1)[:, :, [3, 0, 1, 2]].reshape(-1, 4)
    planes = np.column_stack([(vertices @ faces.T).max(axis=0), faces])
    floats = lambda name, values: p.array(name, len(values), np.asarray(values, "<f4").tobytes())
    return b"".join([
        floats("VertexData", vertices), floats("PermutedVertexData", grouped),
        p.array("FaceTriData", triangles.size, triangles.astype("<i4").tobytes()),
        floats("EdgeDirections", _distinct(edges, signed=False)),
        floats("FaceNormalDirections", _distinct(faces, signed=False)), floats("FacePlaneData", planes),
        p.struct("ElemBox", "Box", pack("<6fB", *vertices.min(axis=0), *vertices.max(axis=0), 1)), p.name("None")])


def _body_setup(p, mesh, mesh_ref):
    """The simple collision of a mesh, for what can't collide per triangle."""
    ref = p.export(p.class_("Engine", "RB_BodySetup"), mesh_ref, "RB_BodySetup_0", INNER)
    heavy = [p.bool("bEnableContinuousCollisionDetection", True), p.float("MassScale", 5000.0)] if mesh.heavy else []
    p.fill_object(ref, [
        *heavy, p.int("PreCachedPhysDataVersion", PHYSX_DATA_VERSION),
        p.struct("AggGeom", "KAggregateGeom", [p.array("ConvexElems", 1, _convex_shape(p, *mesh.hull))])],
        pack("<i", 0))                                          # cooked PhysX data: none
    return ref


def _points(p, level, points):
    actors = []
    for i, point in enumerate(points):
        actors.append(p.export(p.class_("tagame", "PointInSpace_TA"), level, f"PointInSpace_TA_{i}", ACTOR))
        p.fill_actor(actors[-1], [p.vector("Location", point.location), p.rotator("Rotation", point.rotation),
                                  p.name_("Tag", "PointInSpace_TA")])
    return actors


def _brush(p, volume, i, component, extent, *settings):
    """Fill the BrushComponent of a volume, and make its Model, a box. Returns the Model."""
    model = p.export(p.class_("Engine", "Model"), volume, f"Model_{i}", INNER)
    polys = p.export(p.class_("Engine", "Polys"), model, f"Polys_{i}", INNER)
    native, polygons = _box_model(model, polys, extent, p.new_guid())
    p.fill_object(model, native=native)
    p.fill_object(polys, native=polygons(p.name("None")))
    p.fill_component(component, [p.object("Brush", model), _box_collision(p, extent),
                                 p.object("ReplacementPrimitive", 0), *settings], pack("<i", 0))
    return model


def _volumes(p, level, volumes, first):
    """Reserve the volumes. Returns their references, and a function that fills them, for when `refer` knows
    everything that their settings refer to. `first`: the number of brushes so far."""
    package = lambda volume: "tagame" if volume.kind.endswith("_TA") else "Engine"
    refs = [p.export(p.class_(package(volume), volume.kind), level, f"{volume.kind}_{i}", ACTOR)
            for i, volume in enumerate(volumes)]

    def fill(refer):
        for i, (volume, ref) in enumerate(zip(volumes, refs), first):
            component = p.export(p.class_("Engine", "BrushComponent"), ref, f"BrushComponent_{i}", INNER,
                                 p.default(package(volume), volume.kind, "BrushComponent", "BrushComponent0"))
            channel = [p.enum("RBChannel", "ERBCollisionChannel", volume.channel)] if volume.channel else []
            model = _brush(p, ref, i, component, volume.extent, *channel)
            p.fill_actor(ref, [
                *(p.setting(*setting, refer) for setting in volume.settings), p.object("Brush", model),
                p.object("BrushComponent", component), p.vector("Location", volume.location),
                p.rotator("Rotation", volume.rotation), p.name_("Tag", volume.kind),
                p.object("CollisionComponent", component)])
    return refs, fill


def _goals(p, level, goals, points):
    """A goal is a volume, with settings that refer to points. `points`: the reference for each Point, by id."""
    actors = []
    for i, goal in enumerate(goals):
        volume = p.export(p.class_("tagame", "GoalVolume_TA"), level, f"GoalVolume_TA_{i}", ACTOR)
        settings = p.export(p.class_("tagame", "Goal_TA"), volume, f"Goal_TA_{i}", INNER,
                            p.default("tagame", "GoalVolume_TA", "Goal_TA", "DefaultGoal", "tagame"))
        component = p.export(p.class_("Engine", "BrushComponent"), volume, f"BrushComponent_{i}", INNER,
                             p.default("tagame", "GoalVolume_TA", "BrushComponent", "BrushComponent0"))
        model = _brush(p, volume, i, component, goal.extent)

        p.fill_actor(volume, [
            p.object("Goal", settings), p.object("Brush", model), p.object("BrushComponent", component),
            p.vector("Location", goal.location), p.rotator("Rotation", goal.rotation),
            p.name_("Tag", "GoalVolume_TA"), p.object("CollisionComponent", component)])
        p.fill_component(settings, [
            p.object("GoalOrientation", points[id(goal.orientation)]), p.byte("TeamNum", goal.team),
            # The game crashes on a goal if it's missing
            p.string("GoalIndicatorArchetype", "GoalIndicator_TA'gameinfo_soccar_SF.archetypes.Misc.GoalIndicator'"),
            p.bool("bNoGoalIndicator", not goal.indicator),
            p.bool("bOnlyGoalsFromDirection", goal.only_from_direction), p.bool("bEnabled", goal.enabled),
            p.object("GoalDirection", points[id(goal.direction)]), p.int("PointsToAward", goal.points)])
        actors.append(volume)
    return actors


# What the game calls things, and how long a boost takes to come back
_BOOSTS = {"Pad": ("BoostType_Pad", 4.0, "BoostPad_Small"), "Pill": ("BoostType_Pill", 10.0, "BoostPad_Large")}


def _boosts(p, level, boosts, materials):
    """A pickup, which refers to the actor with its effects, and a mesh that is only there for show."""
    actors = []
    for i, boost in enumerate(boosts):
        boost_type, delay, mesh = _BOOSTS[boost.kind]
        archetypes, archetype = "HoopsStadium_P.archetypes.vehiclepickup", f"VehiclePickup_Boost{boost.kind}"
        pickup_archetype = ("tagame", "VehiclePickup_Boost_TA", archetype)
        placed = [p.rotator("Rotation", boost.rotation)]
        if any(abs(s - 1) > 1e-6 for s in boost.scale):
            placed.append(p.vector("DrawScale3D", boost.scale))

        effects = p.export(p.class_("tagame", "FXActor_TA"), level, f"FXActor_TA_{i}", ACTOR, p.asset(
            "Park_P.pickup_boost", ("tagame", "FXActor_TA", f"Boost{boost.kind}_FXActor")))
        no_delete = [p.bool("bNoDelete", True)] if boost.kind == "Pad" else []      # as in UDK's maps
        p.fill_actor(effects, [p.vector("Location", boost.effects), *placed, *no_delete,
                               p.name_("Tag", "FXActor_TA")])

        pickup = p.export(p.class_("tagame", "VehiclePickup_Boost_TA"), level, f"VehiclePickup_Boost_TA_{i}", ACTOR,
                          p.asset(archetypes, pickup_archetype))
        # Maps saved by UDK have both: the archetype's cylinder to collide with, and a plain one
        cylinders = [p.export(p.class_("Engine", "CylinderComponent"), pickup, f"CylinderComponent_{n}", INNER, parent)
                     for n, parent in enumerate((p.asset(archetypes, pickup_archetype, (
                         "Engine", "CylinderComponent", "DefaultCollisionCylinder")), 0))]
        for cylinder in cylinders:
            p.fill_component(cylinder, [p.object("ReplacementPrimitive", 0), p.lighting_channels("Dynamic")])
        p.fill_actor(pickup, [
            p.float("BoostAmount", boost.amount), p.enum("BoostType", "EBoostType", boost_type),
            p.float("RespawnDelay", delay), p.object("FXActor", effects), p.object("CylinderComponent", cylinders[1]),
            p.vector("Location", boost.pickup), *placed, p.name_("Tag", "VehiclePickup_Boost_TA"),
            p.object("CollisionComponent", cylinders[0])])

        base = p.export(p.class_("Engine", "StaticMeshActor"), level, f"BoostBase_{i}", ACTOR)
        component = p.export(p.class_("Engine", "StaticMeshComponent"), base, "StaticMeshComponent_0", INNER,
                             p.default("Engine", "StaticMeshActor", "StaticMeshComponent", "StaticMeshComponent0"))
        p.fill_actor(base, [p.object("StaticMeshComponent", component), p.vector("Location", boost.mesh), *placed,
                            p.name_("Tag", "StaticMeshActor"), p.object("CollisionComponent", component)])
        p.fill_component(component, [
            p.object("StaticMesh", p.asset("HoopsStadium_P.pickup_boost", ("Engine", "StaticMesh", mesh))),
            *([p.objects("Materials", [materials[id(boost.material)]])] if boost.material else []),
            p.object("ReplacementPrimitive", 0), p.bool("bAcceptsDynamicDecals", True),
            p.lighting_channels("Static", "Dynamic")], pack("<i", 0))
        actors += [pickup, effects, base]
    return actors


# The package of each kind of MeshActor
_MESH_ACTORS = {"StaticMeshActor": "Engine", "InterpActor": "Engine", "KActor": "Engine", "CarDemoActor_TA": "tagame",
                "DynamicMeshActor_TA": "tagame", "BreakOutActor_Platform_TA": "tagame"}
STICKY, HEAVY = "Sticky", "Heavy"       # what a physical material can be


def _mesh_actors(p, level, actors, materials):
    """Meshes and what's placed with them. Returns the actors' references."""
    stored, surfaces = {}, {}

    def store(mesh):
        """Each mesh once, however often it's placed."""
        if id(mesh) not in stored:
            ref = stored[id(mesh)] = p.export(p.class_("Engine", "StaticMesh"), 0, mesh.name, ASSET)
            body = _body_setup(p, mesh, ref) if mesh.hull else 0
            native, bulk_at = _static_mesh(mesh, p.new_guid(), body)
            # With simple collision but no shape for it, nothing collides
            p.fill_object(ref, [p.object("BodySetup", body)] if body else [p.bool(name, False) for name in (
                "UseSimpleRigidBodyCollision", "UseSimpleBoxCollision", "UseSimpleLineCollision") if mesh.solid],
                native, [bulk_at])
        return stored[id(mesh)]

    def surface(*traits):
        """A physical material. What makes walls drivable is a second object inside it."""
        if traits not in surfaces:
            name = STICKY_WALLS if traits == (STICKY,) else "KActor_" + "_".join(traits)
            ref = surfaces[traits] = p.export(p.class_("Engine", "PhysicalMaterial"), 0, name, ASSET)
            wheels = p.export(p.class_("tagame", "PhysicalMaterialProperty_TA"), ref,
                              "PhysicalMaterialProperty_TA_0", ASSET)
            weight = [p.float("Friction", 0.1), *(p.float(n, 1e11) for n in (
                "Density", "AngularDamping", "LinearDamping"))] if HEAVY in traits else []
            p.fill_object(ref, [*weight, p.object("PhysicalMaterialProperty", wheels)])
            p.fill_object(wheels, [p.bool("bStickyWheels", STICKY in traits)])
        return surfaces[traits]

    refs = [p.export(p.class_(_MESH_ACTORS[placed.kind], placed.kind), level, f"{placed.kind}_{i}", ACTOR)
            for i, placed in enumerate(actors)]
    by_id = {id(placed): ref for placed, ref in zip(actors, refs)}

    for i, (placed, ref) in enumerate(zip(actors, refs)):
        kind = placed.kind
        is_static, is_kactor, is_tile = (kind == name for name in (
            "StaticMeshActor", "KActor", "BreakOutActor_Platform_TA"))
        component = p.export(p.class_("Engine", "StaticMeshComponent"), ref, f"StaticMeshComponent_{i}", INNER,
                             p.default(_MESH_ACTORS[kind], kind, "StaticMeshComponent", "StaticMeshComponent0"))
        light = []
        if is_kactor or is_tile:
            environment = p.export(
                p.class_("Engine", "DynamicLightEnvironmentComponent"), ref, f"DynamicLightEnvironmentComponent_{i}",
                INNER, p.default("Engine", "KActor", "DynamicLightEnvironmentComponent", "MyLightEnvironment")
                if is_kactor else 0)
            p.fill_component(environment, [p.bool("bCastShadows" if is_kactor else "bEnabled", False)])
            light = [p.object("LightEnvironment", environment)]

        # The actor
        props = []
        if is_kactor:
            # So slow and heavy that only Kismet moves it
            props += [p.bool("bWakeOnLevelStart", True), p.bool("bLimitMaxPhysicsVelocity", True),
                      p.float("MaxPhysicsVelocity", 0.001)]
        if is_tile:
            collision, empty = (store(mesh) for mesh in placed.pieces)
            props += [
                p.bool("bHalfSize", False), p.int("TeamIndex", placed.team), p.int("MaxDamage", placed.max_damage),
                p.object("FXArchetype", p.asset("ShatterShot_VFX.breakout_fx.archetypes", (
                    "tagame", "FXActor_BreakoutPlatform_TA", "BreakOut_Tile"))),
                p.objects("Neighbors", [by_id[id(other)] for other in placed.neighbors]),
                p.object("ConnectedCollisionMesh", collision), p.object("ConnectedCollisionMesh_HalfSize", empty),
                p.object("DisconnectedCollisionMesh", empty), p.object("DisconnectedCollisionMesh_HalfSize", empty)]
        props += [p.object("StaticMeshComponent", component), *light, p.vector("Location", placed.location)]
        if any(placed.rotation):
            props.append(p.rotator("Rotation", placed.rotation))
        if any(abs(s - 1) > 1e-6 for s in placed.scale):
            props.append(p.vector("DrawScale3D", placed.scale))
        if is_kactor:
            props += [p.bool("bCollideComplex", True), p.bool("bBlockActors", False)]
        p.fill_actor(ref, [*props, p.name_("Tag", kind), p.object("CollisionComponent", component)])

        # Its mesh
        look = [materials[id(material)] for material in placed.materials]
        props = [p.object("StaticMesh", store(placed.mesh)), p.int("VertexPositionVersionNumber", 3),
                 *([p.objects("Materials", look)] if any(look) else []), p.object("ReplacementPrimitive", 0), *light]
        if is_static:
            # Always written, because placed meshes ignore cars and the ball unless told otherwise
            props += [p.bool("bAcceptsDynamicDecals", placed.ball_indicator),
                      p.bool("BlockRigidBody", placed.block_rigid_body),
                      p.bool("bDisableAllRigidBody", placed.disable_all_rigid_body)]
        if kind == "DynamicMeshActor_TA":                               # only there to be seen
            props += [p.bool("bUsePrecomputedShadows", False), p.bool("bAcceptsDynamicDecals", placed.ball_indicator),
                      p.bool("BlockRigidBody", False), p.bool("bDisableAllRigidBody", True), *(
                          p.bool(name, False) for name in ("CastShadow", "bCastDynamicShadow", "bCastStaticShadow"))]
        if is_kactor:
            props += [p.bool("BlockActors", False), p.struct(
                "RBCollideWithChannels", "RBCollisionChannelContainer", [p.bool(name, on) for name, on in (
                    ("Default", False), ("Vehicle", True), ("GameplayPhysics", False),
                    ("EffectPhysics", False), ("Ball", True), ("BlockingVolume", False))])]
        if is_tile:
            props.append(p.bool("bUsePrecomputedShadows", True))
        if is_kactor or is_tile:
            props += [p.bool(name, False) for name in (
                "BlockZeroExtent", "CastShadow", "bCastDynamicShadow", "bCastStaticShadow")]
        channel = "RBCC_Vehicle" if is_kactor else "RBCC_BallBlocker" if is_tile else placed.channel
        if channel != "RBCC_Default":
            props.append(p.enum("RBChannel", "ERBCollisionChannel", channel))
        if placed.hidden:
            props.append(p.bool("HiddenGame", True))
        if traits := [STICKY] * placed.sticky + [HEAVY] * is_kactor:
            props.append(p.object("PhysMaterialOverride", surface(*traits)))
        channels = ["Static"] if is_static else ["Static", "Dynamic"] if kind == "CarDemoActor_TA" else ["Dynamic"]
        p.fill_component(component, [*props, p.lighting_channels(*channels)], pack("<i", 0))
    return refs


def _texture(p, texture):
    props = [p.int("SizeX", texture.width), p.int("SizeY", texture.height),
             p.int("OriginalSizeX", texture.width), p.int("OriginalSizeY", texture.height),
             p.enum("Format", "EPixelFormat", texture.format), p.int("MipTailBaseIdx", len(texture.mips) - 1),
             p.bool("SRGB", texture.srgb),
             # Always in full size. For anything else the level would need to say where each texture is used.
             p.bool("NeverStream", True)]
    if texture.normal:
        props += [p.float("UnpackMin", -1.0, i) for i in range(3)]
        props += [p.enum("CompressionSettings", "TextureCompressionSettings", "TC_Normalmap"),
                  p.enum("LODGroup", "TextureGroup", "TEXTUREGROUP_WorldNormalMap")]
    if not texture.mipmaps:
        props.append(p.enum("MipGenSettings", "TextureMipGenSettings", "TMGS_NoMipmaps"))
    props.append(p.guid("LightingGuid"))

    native, size, bulk = [], 0, []

    def add(data):
        nonlocal size
        native.append(data)
        size += len(data)

    def add_bulk(data):
        bulk.append(size)
        add(pack("<I3i", 0, len(data), len(data), 0))
        add(data)

    add_bulk(b"")                                                       # the source picture: left out
    add(pack("<i", len(texture.mips)))
    for width, height, data in texture.mips:
        add_bulk(data)
        add(pack("<2i", width, height))
    add(p.new_guid() + pack("<3i", 0, 0, 0))                            # cache id, no mips for mobile devices
    add_bulk(b"")
    add(pack("<i", 0))
    ref = p.export(p.class_("Engine", "Texture2D"), 0, texture.name, ASSET)
    p.fill_object(ref, props, b"".join(native), bulk)
    return ref


def _materials(p, materials):
    """Material instances and their textures, each stored once. Returns the instances' references by id."""
    refs, textures = {id(None): 0}, {}
    for material in materials:
        for value in material.values.values() if isinstance(material, Material) else ():
            if isinstance(value, Texture) and id(value) not in textures:
                textures[id(value)] = _texture(p, value)
    for material in materials:
        if id(material) in refs:
            continue
        if isinstance(material, GameMaterial):
            path, _, name = material.path.rpartition(".")
            refs[id(material)] = p.asset(path, ("Engine", material.kind, name))
            continue
        parent = PARENT_MATERIALS[material.parent]
        ref = refs[id(material)] = p.export(p.class_("Engine", "MaterialInstanceConstant"), 0, material.name, MATERIAL)
        props = []
        for kind, write in ((SCALAR, p.float), (TEXTURE, lambda n, v: p.object(n, textures[id(v)])),
                            (VECTOR, lambda n, v: p.struct(n, "LinearColor", pack("<4f", *v)))):
            entries = [p.name_("ParameterName", name) + write("ParameterValue", material.values[name])
                       + p.known_guid("ExpressionGUID", parameter.guid) + p.name("None")
                       for name, parameter in parent.parameters.items()
                       if parameter.kind == kind and name in material.values]
            if entries:
                props.append(p.array(f"{kind}ParameterValues", len(entries), b"".join(entries)))
        p.fill_object(ref, [
            *props, p.object("Parent", p.asset("EngineDebugMaterials", ("Engine", "Material", material.parent))),
            p.known_guid("ParentLightingGuid", parent.guid), p.guid("LightingGuid")])
    return refs


def _streamed_levels(p, world, levels):
    """Levels that are always loaded. Returns their references."""
    p.levels = [level.name for level in levels]
    refs = []
    for i, level in enumerate(levels):
        ref = p.export(p.class_("Engine", "LevelStreamingAlwaysLoaded"), world, f"LevelStreamingAlwaysLoaded_{i}",
                       STREAMED)
        axes = level.axes or np.identity(3)
        props = [p.name_("PackageName", level.name)]
        if any(level.offset) or not np.allclose(axes, np.identity(3), atol=1e-6):
            # A matrix is four planes, each with its W first. The class also has an Offset, but this can do both
            props.append(p.struct("LevelTransform", "Matrix", b"".join(
                pack("<4f", w, *row) for w, row in zip((0, 0, 0, 1), (*axes, level.offset)))))
        p.fill_object(ref, props)
        refs.append(ref)
    return refs


# ------------------------------------------------------------------ Kismet

def _spread(count, most):
    """How far down UDK draws each of `count` connectors on a side, if the longer side has `most`."""
    step = 22 * most / max(count, 1)
    return [round(step * (i + 0.5)) + 3 for i in range(count)]


def _connector(p, y, delta, hidden, *props, axis="DrawY"):
    """What all kinds of connectors have in common, as elements of an array."""
    return b"".join([*props, p.int(axis, y + delta), p.bool("bHidden", hidden), p.bool("bClampedMax", False),
                     p.bool("bClampedMin", False), p.int("OverrideDelta", delta), p.name("None")])


def _impulses(p, property_name, impulses, most, y, refs):
    data = []
    for impulse, delta in zip(impulses, _spread(len(impulses), most)):
        props = [p.string("LinkDesc", impulse.name), p.bool("bHasImpulse", False)]
        if property_name == "InputLinks":
            props.append(p.int("QueuedActivations", 0))
        else:
            links = [b"".join([p.object("LinkedOp", refs[id(node)]), p.int("InputLinkIdx", i), p.name("None")])
                     for node, i in impulse.links]
            props.insert(0, p.array("Links", len(links), b"".join(links)))
        props += [p.bool("bDisabled", impulse.disabled), p.bool("bDisabledPIE", False),
                  p.object("LinkedOp", refs[id(impulse.inside)] if impulse.inside else 0),
                  p.float("ActivateDelay", impulse.delay)]
        data.append(_connector(p, y + 23, delta, impulse.hidden, *props))
    return p.array(property_name, len(data), b"".join(data))


def _kismet(p, outer, nodes, names, refer, refs):
    """Write the nodes of a sequence, and return their references. `names`: how many of each class it has so far."""
    own = []
    for node in nodes:
        number = names[node.kind] = names.get(node.kind, -1) + 1
        ref = p.export(p.class_(node.package, node.kind), outer, f"{node.kind}_{number}", INNER)
        refs[id(node)] = ref
        own.append(ref)
    for node, ref in zip(nodes, own):
        inside = _kismet(p, ref, node.nodes, {}, refer, refs)
        (x, y), most = node.location, max(len(node.inputs), len(node.outputs), 1)
        props = [p.setting(*setting, refer) for setting in node.settings]
        if node.title:
            props.append(p.string("ObjName", node.title))
        if node.inputs:
            props.append(_impulses(p, "InputLinks", node.inputs, most, y, refs))
        if node.outputs:
            props.append(_impulses(p, "OutputLinks", node.outputs, most, y, refs))
        at, connectors = 0, []
        for variable in node.variables:
            width = 7 * len(variable.name) + 15
            connectors.append(_connector(
                p, x + 15, at + width // 2, variable.hidden,
                p.object("ExpectedType", p.class_(variable.kind_package, variable.kind)),
                p.objects("LinkedVariables", [refs[id(linked)] for linked in variable.links]),
                p.string("LinkDesc", variable.name),
                p.name_("LinkVar", p.name_of(refs[id(variable.inside)]) if variable.inside else "None"),
                p.name_("PropertyName", variable.setting or "None"), p.bool("bWriteable", variable.writes),
                p.bool("bSequenceNeverReadsOnlyWritesToThisVar", variable.never_read),
                p.bool("bModifiesLinkedObject", variable.modifies), p.int("MinVars", variable.least),
                p.int("MaxVars", variable.most), p.bool("bAllowAnyType", variable.any_kind), axis="DrawX"))
            at += width
        if connectors:
            props.append(p.array("VariableLinks", len(connectors), b"".join(connectors)))
        connectors = []
        for name, events in node.events:
            connectors.append(_connector(
                p, x + 15, at + 25, False, p.object("ExpectedType", p.class_("Engine", "SequenceEvent")),
                p.objects("LinkedEvents", [refs[id(event)] for event in events]), p.string("LinkDesc", name),
                axis="DrawX"))
            at += 50
        if connectors:
            props.append(p.array("EventLinks", len(connectors), b"".join(connectors)))
        if inside:
            props.append(p.objects("SequenceObjects", inside))
        props += [p.int("ObjInstanceVersion", node.version), p.object("ParentSequence", outer),
                  p.int("ObjPosX", x), p.int("ObjPosY", y)]
        if node.kind != "SequenceFrame":
            props += [p.int("DrawWidth", max(at + 30, 32)), p.int("DrawHeight", 22 * most + 40)]
        # A Matinee also keeps where things were before it moved them: nowhere yet
        p.fill_object(ref, props, pack("<i", 0) if node.is_matinee else b"")
    return own


def write_map(m):
    """The bytes of a .udk file."""
    p = _Package()
    engine, game = (lambda n: p.class_("Engine", n)), (lambda n: p.class_("tagame", n))
    channels = p.lighting_channels

    world = p.export(engine("World"), 0, "TheWorld", INNER)
    level = p.export(engine("Level"), world, "PersistentLevel", INNER)
    info = p.export(engine("WorldInfo"), level, "WorldInfo_0", ACTOR)
    sequence = p.export(engine("Sequence"), level, "Main_Sequence", INNER)

    # The level's BSP and the editor's builder brush, both empty. UDK expects both to exist.
    models = []
    for model_name, outer in (("Model_0", level), ("Brush", 0)):
        model = p.export(engine("Model"), outer, model_name, INNER)
        polys = p.export(engine("Polys"), outer, f"Polys_{len(models)}", INNER)
        p.fill_object(model, native=_empty_model(model, polys, outer == 0, p.new_guid()))
        p.fill_object(polys, native=pack("<3i", 0, 0, polys))
        models.append(model)
    brush = p.export(engine("Brush"), level, "Brush_0", EDITOR_ACTOR)
    brush_component = p.export(engine("BrushComponent"), brush, "BrushComponent_0", EDITOR_INNER,
                               p.default("Engine", "Brush", "BrushComponent", "BrushComponent0"))
    p.fill_actor(brush, [p.object("Brush", models[1]), p.object("BrushComponent", brush_component),
                         p.name_("Tag", "Brush"), p.object("CollisionComponent", brush_component)])
    p.fill_component(brush_component, [p.object("Brush", models[1]), p.object("ReplacementPrimitive", 0),
                                       channels("Dynamic")], pack("<i", 0))

    # Player spawns, linked in a chain that ends at the pylon
    def helper(owner, owner_class, cls, name, default, flags, *props):
        ref = p.export(engine(cls), owner, name, flags, p.default("tagame", owner_class, cls, default))
        p.fill_component(ref, [*props, p.object("ReplacementPrimitive", 0), channels("Dynamic")])
        return ref

    spawns = [p.export(game("PlayerStart_TA"), level, f"PlayerStart_TA_{i}", ACTOR) for i in range(len(m.spawns))]
    pylon = p.export(game("Pylon_Soccar_TA"), level, "Pylon_Soccar_TA_0", ACTOR)
    for i, (spawn, placed) in enumerate(zip(spawns, m.spawns)):
        cylinder = helper(spawn, "PlayerStart_TA", "CylinderComponent", f"CylinderComponent_{i}",
                          "CollisionCylinder", INNER)
        p.fill_actor(spawn, [
            p.bool("bPrimaryStart", placed.primary), p.int("TeamIndex", placed.team),
            p.bool("bPathsChanged", True), p.object("nextNavigationPoint", [*spawns, pylon][i + 1]),
            p.object("CylinderComponent", cylinder), p.guid("NavGuid"),
            p.vector("Location", placed.location), p.rotator("Rotation", placed.rotation),
            p.name_("Tag", "PlayerStart_TA"), p.object("CollisionComponent", cylinder)])

    cylinder = helper(pylon, "Pylon_Soccar_TA", "CylinderComponent", f"CylinderComponent_{len(spawns)}",
                      "CollisionCylinder", INNER)
    preview = helper(pylon, "Pylon_Soccar_TA", "DrawPylonRadiusComponent", "DrawPylonRadiusComponent_0",
                     "DrawPylonRadius0", EDITOR_INNER, p.float("SphereRadius", 2048.0))
    rendering = helper(pylon, "Pylon_Soccar_TA", "NavMeshRenderingComponent", "NavMeshRenderingComponent_0",
                       "NavMeshRenderer", EDITOR_INNER)
    x, y, z = m.pylon.location
    p.fill_actor(pylon, [
        # Orientation and center as in maps that are known to work
        p.rotator("FieldOrientation", (0, 16384, 0)), p.vector("FieldSize", m.pylon.field_size),
        p.vector("FieldExtent", m.pylon.field_extent), p.vector("FieldCenter", (x, y, z + 47.0)),
        p.objects("SpawnPoints", spawns), p.object("PylonRadiusPreview", preview),
        p.object("RenderingComp", rendering), p.byte("NavMeshGenerator", 1), p.bool("bPathsChanged", True),
        p.object("CylinderComponent", cylinder), p.guid("NavGuid"), p.vector("Location", m.pylon.location),
        p.vector("DrawScale3D", (4.883315, 4.919111, 1.305626)),
        p.name_("Tag", "Pylon_Soccar_TA"), p.object("CollisionComponent", cylinder)],
        pack("<2i", 0, 0))                                              # no navigation mesh

    # Lights
    lights = []
    for i, light in enumerate(m.lights):
        kind = f"{light.kind}Component"
        actor = p.export(engine(light.kind), level, f"{light.kind}_{i}", ACTOR)
        component = p.export(engine(kind), actor, f"{kind}_{i}", INNER,
                             p.default("Engine", light.kind, kind, f"{kind}0"))
        size = [p.float("DrawScale", light.icon_scale)] if light.icon_scale != 1 else []
        p.fill_actor(actor, [p.object("LightComponent", component), p.vector("Location", light.location),
                             p.rotator("Rotation", light.rotation), *size, p.name_("Tag", light.kind)])
        props = [p.guid("LightGuid"), p.guid("LightmapGuid"), p.float("Brightness", light.brightness),
                 p.struct("LightColor", "Color", bytes([*reversed(light.color), 0])),     # B, G, R, A
                 p.bool("CastShadows", light.shadows),
                 p.bool("CastStaticShadows", light.shadows and light.static_shadows),
                 p.bool("CastDynamicShadows", light.shadows and light.dynamic_shadows),
                 p.enum("ShadowFilterQuality", "EShadowFilterQuality", light.shadow_quality),
                 p.struct("ModShadowColor", "LinearColor", pack(
                     "<4f", *(light.shadow_color if light.shadows else (1.0,) * 3), 1.0)),
                 p.struct("LightingChannels", "LightingChannelContainer", [
                     p.bool("bInitialized", True), *(p.bool(n, n in light.channels) for n in LIGHTING_CHANNELS)])]
        if not light.shadows:                                           # moving objects have another kind, too
            props += [p.bool("bCastCompositeShadow", False), p.bool("bAffectCompositeShadowDirection", False)]
        if light.kind != "DirectionalLight":
            props.append(p.float("Radius", light.radius))
        if light.kind == "SpotLight":
            props += [p.float("InnerConeAngle", light.inner_angle), p.float("OuterConeAngle", light.outer_angle)]
        if light.specular is not None:                                  # one of a set, as in UDK's template maps
            props += [
                p.struct("LightmassSettings", "LightmassDirectionalLightSettings", [p.float("LightSourceAngle", 1.0)]),
                p.enum("LightAffectsClassification", "ELightAffectsClassification", "LAC_USER_SELECTED"),
                p.float("ReflectionSpecularBrightness", light.specular)]
        p.fill_component(component, props)
        lights.append(actor)

    materials = _materials(p, [material for placed in m.actors for material in placed.materials]
                           + [boost.material for boost in m.boosts])

    mesh_actors = _mesh_actors(p, level, m.actors, materials)
    points = _points(p, level, m.points)
    goals = _goals(p, level, m.goals, {id(point): ref for point, ref in zip(m.points, points)})
    boosts = _boosts(p, level, m.boosts, materials)
    volumes, fill_volumes = _volumes(p, level, m.volumes, len(m.goals))

    levels = _streamed_levels(p, world, m.levels)
    world_settings = m.world
    map_info = p.export(game("MapInfo_TA"), info, "MapInfo_TA_0", INNER)
    p.fill_object(map_info, [p.enum("MirrorFieldType", "EMirrorFieldType", world_settings.mirror_type),
                             p.int("MirrorFieldXYRotation", world_settings.mirror_rotation),
                             p.bool("bCanMirrorTraining", world_settings.can_mirror_training)])
    p.fill_actor(info, [
        p.struct("DefaultPostProcessSettings", "PostProcessSettings",
                 [p.vector("Scene_Shadows", world_settings.scene_shadows)]),
        p.bool("bMapNeedsLightingFullyRebuilt", True), p.bool("bPathsRebuilt", True),
        *([p.objects("StreamingLevels", levels)] if levels else []),
        p.object("MyMapInfo", map_info), p.float("KillZ", world_settings.kill_z),
        p.float("SoftKill", world_settings.soft_kill), p.bool("bSoftKillZ", True), p.name_("Tag", "WorldInfo")])
    # Kismet comes last, because it refers to all of the above
    placed = {id(item): ref for items, refs in (
        (m.spawns, spawns), ([m.pylon], [pylon]), (m.lights, lights), (m.actors, mesh_actors),
        (m.points, points), (m.goals, goals), (m.boosts, boosts[0::3]), (m.volumes, volumes))
        for item, ref in zip(items, refs)}

    def refer(value):
        if isinstance(value, Reference):
            path, _, object_name = value.path.rpartition(".")
            return p.asset(path, (value.package, value.kind, object_name))
        return placed[id(value)] if value else 0
    fill_volumes(refer)
    nodes = _kismet(p, sequence, m.kismet, {}, refer, {})
    p.fill_object(sequence, [p.objects("SequenceObjects", nodes), p.float("DefaultViewZoom", 1.0)] if nodes else ())
    actors = [info, brush, *spawns, pylon, *points, *goals, *volumes, *boosts, *lights,
              *mesh_actors]                                             # the first two have fixed places
    p.fill_object(level, native=b"".join([
        pack(f"<{len(actors) + 2}i", level, len(actors), *actors),
        _fstring("unreal"), _fstring(""), _fstring(m.name), _fstring(""), pack("<3i", 0, 7777, 1),      # URL
        pack("<4i", models[0], 0, 1, sequence),
        pack("<2i", 0, 0), pack("<5i", 16, 0, 0, 12, 0),                # texture streaming, unknown: empty
        # Cooked PhysX collision: empty, the game builds it from the meshes when the map loads
        pack("<2i", 1, 0), pack("<4i", 0, 0, 0, 0), pack("<2i", 0, PHYSX_DATA_VERSION), pack("<3i", 0, 0, 0),
        pack("<6i", spawns[0], pylon, 0, 0, pylon, pylon),              # navigation, cover and pylon lists
        bytes(16), bytes(4), bytes(73)]))                               # cross-level links, baked lighting: none
    p.fill_object(world, native=pack("<2i", level, 0) + pack("<3f3if", 0, 0, 1000, 0, 0, 0, 10000) * 4 + bytes(8))
    return p.to_bytes()
