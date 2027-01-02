# SPDX-License-Identifier: GPL-3.0-or-later
"""What a map is made of, as package.py takes it. Everything is in Unreal space, which package.py describes."""
from dataclasses import dataclass, field

import numpy as np


# ------------------------------------------------------------------ materials of the engine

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


# ------------------------------------------------------------------ maps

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
    # Its collision as convex shapes, [(vertices, triangles)], or a sphere, (center, radius). Without: every triangle
    hulls: list = field(default_factory=list)
    sphere: tuple = None
    heavy: bool = False                 # for hulls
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
    values: dict                        # floats, (r, g, b, a) and (Game)Textures by parameter name


@dataclass
class GameMaterial:
    """One that comes with the game, so the map only refers to it."""
    kind: str                           # "Material" or "MaterialInstanceConstant"
    path: str                           # "Package.Group.Name"


@dataclass
class GameMesh:
    """The same for a static mesh."""
    path: str


@dataclass
class GameTexture:
    """The same for a texture."""
    path: str


@dataclass
class Surface:
    """A physical material."""
    name: str
    sticky: bool = False                # wheels hold on to it
    ground: bool = True                 # it can count as the ground
    ground_tolerance: float = 0.96      # if it's this level: the Z of its normal, so 1 is perfectly flat
    tire_friction: float = 1.0
    sound: str = ""                     # what it sounds like, as an AkSwitchValue
    friction: float = 0.7


@dataclass
class MeshActor:
    mesh: Mesh                          # or GameMesh
    location: tuple
    rotation: tuple = (0, 0, 0)
    scale: tuple = (1.0, 1.0, 1.0)
    surface: Surface = None
    materials: list = field(default_factory=list)       # (Game)Material or None for each of the mesh's sections
    channel: str = "RBCC_Default"       # a value of ERBCollisionChannel
    block_rigid_body: bool = True
    disable_all_rigid_body: bool = False
    ball_indicator: bool = True
    kind: str = "StaticMeshActor"       # or another key of MESH_ACTORS
    hidden: bool = False                # in the game
    # Not for KActors and DynamicMeshActors, which never cast shadows
    cast_shadow: bool = True            # any at all
    dynamic_shadow: bool = True
    static_shadow: bool = True
    self_shadow_only: bool = False
    precomputed_shadows: bool = None    # None: as the kind does it by default
    channels: tuple = None              # names from LIGHTING_CHANNELS, or None as above
    # Dropshot tiles
    team: int = 0
    max_damage: int = 2
    neighbors: list = field(default_factory=list)       # other MeshActors
    pieces: tuple = ()                  # Meshes: its collision, and an empty one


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
    channels: tuple = ("BSP", "Static", "Dynamic", "CompositeDynamic")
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
    moves: bool = False                 # Kismet can move it
    animated: bool = False              # a Matinee moves it


@dataclass
class Camera:
    location: tuple
    rotation: tuple                     # looks along its own +X
    angle: float = 90.0                 # how much it sees from left to right, in degrees


@dataclass
class CubeCapture:
    """Takes a picture of everything around it, for reflections."""
    location: tuple
    target: str                         # the full name of a TextureRenderTargetCube of the game
    post_process: str = ""              # and of a PostProcessChain, if any
    frame_rate: float = 0.0             # pictures per second, or 0 for only one
    max_time: float = 2.0               # seconds until it stops. With 0, the class default, there are no reflections
    near_plane: float = 10.0
    far_plane: float = 1000000.0


@dataclass
class Fog:
    """An ExponentialHeightFog. It covers the whole map, and gets thicker below its own height."""
    location: tuple
    enabled: bool = True
    density: float = 0.02
    falloff: float = 0.2                # how fast it thins out with height
    max_opacity: float = 1.0
    start_distance: float = 0.0         # from the camera
    # The second color is for the direction of the dominant directional light, or up without one. The angle is how
    # far from there both have the same share, in degrees
    angle: float = 45.0
    opposite_brightness: float = 0.2
    opposite_color: tuple = (177, 208, 255)
    brightness: float = 1.0
    color: tuple = (245, 212, 41)


@dataclass
class Emitter:
    """Plays one of the game's particle systems from the start."""
    template: str                       # its full name, like Package.Group.Name
    location: tuple
    rotation: tuple = (0, 0, 0)
    scale: tuple = (1.0, 1.0, 1.0)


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
    """A box, or another convex shape, that does something to what's inside."""
    kind: str                           # the class, such as "TriggerVolume"
    location: tuple                     # its center
    rotation: tuple
    extent: tuple                       # half its size
    settings: list = field(default_factory=list)        # as in KismetNode
    channel: str = None                 # a value of ERBCollisionChannel, if it isn't the usual one
    surface: Surface = None
    shape: tuple = None                 # if it isn't a box: (vertices, triangles), along its own axes
    animated: bool = False              # a Matinee moves it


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
    title: str = ""
    author: str = ""
    post_process: str = ""              # path of the game's PostProcessChain for the whole map, or "" for none
    bloom: bool = True
    bloom_scale: float = 1.0
    bloom_threshold: float = 1.0
    bloom_tint: tuple = (255, 255, 255)
    scene_high_lights: tuple = (1.0, 1.0, 1.0)
    scene_mid_tones: tuple = (1.0, 1.0, 1.0)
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
    animation: object = None            # of a Matinee's data: Animation


@dataclass
class AnimationGroup:
    """What a Matinee moves in the same way."""
    name: str                           # also of the Matinee's connector for it
    actors: list                        # anything that can move
    curves: list                        # [(seconds, value)] for location X, Y, Z in Unreal units, and for the
                                        # rotation around X, Y, Z in degrees: roll, pitch, yaw


@dataclass
class Animation:
    length: float                       # in seconds
    relative: bool                      # to where the actors are when it starts, and along their own axes
    groups: list = field(default_factory=list)


@dataclass
class Ball:
    """An archetype for a ball. It's in the package, but not in the level."""
    name: str
    base: str                           # the game's ball that it's based on, as Package.Group.Name
    mesh: Mesh                          # with hulls or a sphere
    materials: list                     # (Game)Material or None for each of the mesh's sections


@dataclass
class MeshAsset:
    """A mesh that's in the package, but not in the level."""
    name: str
    mesh: Mesh
    materials: list                     # (Game)Material or None for each of the mesh's sections


@dataclass
class Map:
    name: str
    pylon: Pylon                        # None, and no spawns, for a level that others stream
    spawns: list
    actors: list = field(default_factory=list)
    lights: list = field(default_factory=list)
    points: list = field(default_factory=list)
    goals: list = field(default_factory=list)
    boosts: list = field(default_factory=list)
    world: WorldSettings = field(default_factory=WorldSettings)
    volumes: list = field(default_factory=list)
    kismet: list = field(default_factory=list)          # KismetNodes, whose settings may refer to the objects above
    levels: list = field(default_factory=list)          # StreamedLevels
    cameras: list = field(default_factory=list)
    captures: list = field(default_factory=list)        # CubeCaptures
    fogs: list = field(default_factory=list)
    emitters: list = field(default_factory=list)
    balls: list = field(default_factory=list)
    assets: list = field(default_factory=list)          # MeshAssets
