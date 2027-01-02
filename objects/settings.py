# SPDX-License-Identifier: GPL-3.0-or-later
"""What the user can set: scene.rlmm for the whole map, object.rlmm for each object.

Lengths are in Blender units, like everything else in the scene. The exporter converts them.
"""
import math
import os
from pathlib import Path

import bpy
from bpy.props import (BoolProperty, BoolVectorProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, PointerProperty, StringProperty)

from .. import __package__ as base_package
from .. import toolkit
from ..udk.definitions import LIGHT_CHANNELS, LIGHTING_CHANNELS
from . import archetypes, tiles
from .add import DROPSHOT_TILE, PATH_NODE, POINT_IN_SPACE, TYPE_KEY, mark
from .physical_materials import is_physical_material


def _is_point(self, obj):
    return obj.get(TYPE_KEY) in {POINT_IN_SPACE, PATH_NODE}


def _intensity(direction, default):
    return FloatProperty(name="Intensity", description=f"Brightness of the light that shines {direction}",
                         min=0.0, soft_max=5.0, step=5, precision=2, default=default)


def _color(direction, *default):
    """`default`: red, green and blue as UDK shows them, from 0 to 255."""
    return FloatVectorProperty(name="Color", description=f"Color of the light that shines {direction}",
                               subtype='COLOR', size=3, min=0.0, max=1.0,
                               default=[(value / 255) ** 2.2 for value in default])


def _precomputed_shadows(default):
    return BoolProperty(name="Use Precomputed Shadows", description="Use baked lighting and shadows", default=default)


def _mesh_channels(default):
    return BoolVectorProperty(
        name="Lighting Channels", description="Only lit by lights sharing these channels",
        size=len(LIGHTING_CHANNELS), default=[name == default for name in LIGHTING_CHANNELS])


def _force_mode(name, when, default):
    return EnumProperty(name=name, description=when, items=[
        (f"ForceMode_{mode}", label, "") for mode, label in (
            ("Force", "Force"), ("Impulse", "Impulse"), ("Velocity", "Velocity"), ("SmoothImpulse", "Smooth Impulse"),
            ("SmoothVelocity", "Smooth Velocity"), ("Acceleration", "Acceleration"))], default=default)


# What a Post Process Volume can change: the setting, UDK's name, label, description, default
LOOKS = [
    ("bloom_scale", "Bloom_Scale", "Bloom Scale", "how strong the glow around bright things is", 1.0),
    ("bloom_threshold", "Bloom_Threshold", "Bloom Threshold", "how bright things have to be to glow", 1.0),
    ("look_desaturation", "Scene_Desaturation", "Desaturation", "0 keeps the colors, 1 makes the picture gray", 0.0),
    ("look_colorize", "Scene_Colorize", "Colorize", "what the colors are multiplied by", (1.0, 1.0, 1.0)),
    ("look_high_lights", "Scene_HighLights", "High Lights", "the level of the brightest colors", (1.0, 1.0, 1.0)),
    ("look_mid_tones", "Scene_MidTones", "Mid Tones", "the level of the colors in between", (1.0, 1.0, 1.0)),
    ("look_shadows", "Scene_Shadows", "Shadows", "the level of the darkest colors", (0.0, 0.0, 0.0)),
    ("look_grain", "Scene_ImageGrainScale", "Image Grain Scale", "how much noise there is", 0.0)]


# What a SceneCaptureCubeMapActor can draw to, and the filters it can use: those of the sample maps
CUBE_TARGETS = ["grass_textures.GrassCube", "Park_P.cubemap_save.CubeMap",
                "ShatterShot_VFX.breakout_fx.tile.Textures.BreakOut_CubeCapture"]
POST_PROCESS_CHAINS = [
    "PostProcess.Cubemap_Blur32_PP", "PostProcess.Cubemap_Blur64_PP", "PostProcess.Cubemap_Blur128_PP",
    "PostProcess.Standard_PP", "ShatterShot_P.breakout_fx.PP.BreakOut_PP",
    "ShatterShot_P.breakout_fx.PP.BreakOut_Reflection_PP", "ShatterShot_VFX.breakout_fx.PP.BreakOut_Reflection_PP"]

# The game's own for the whole view. Of these, the sample maps have the first two
WORLD_CHAINS = [
    "PostProcess.Standard_PP", "ShatterShot_P.breakout_fx.PP.BreakOut_PP", "PostProcess.Retro_PP",
    "ARC_P.SpaceStation_FX.PP.SpaceStation_PP", "ARC_Standard_P.SpaceStation_FX.PP.SpaceStation_PP",
    "ARC_Darc_P.Beach_Materials.Beach_PP", "Beach_P.Beach_Materials.Beach_PP", "Farm_P.Farm_FX.PP.Farm_PP",
    "NeoTokyo_P.Proto_Neo_FX.Environment.PP.Neo_PP", "NeoTokyo_Standard_P.Proto_Neo_FX.Environment.PP.Neo_PP",
    "NeoTokyo_Toon_P.Proto_Neo_Toonset.postproc.PP_NeoToonTest", "Underwater_P.UND_FX.Environment.PP.UND_PP"]

# The numbers are the game's. OTHER has no button, it's for any number that isn't a team
TEAMS = [('BLUE', "Blue", "", 0), ('ORANGE', "Orange", "", 1), ('OTHER', "Other", "", 2)]


def _team(index, description):
    """The team as a name, for buttons. What's stored is the number in the setting called `index`."""
    return EnumProperty(
        name="Team", description=description, items=TEAMS, options={'SKIP_SAVE'},
        get=lambda self: min(getattr(self, index), 2), set=lambda self, team: setattr(self, index, team))


def _assets(paths):
    """Dropdown items for things from the game's packages. Those called the same also say which package."""
    names = [path.rpartition(".")[2] for path in paths]
    return [(path, f"{name} ({path.partition('.')[0]})" if names.count(name) > 1 else name, path)
            for path, name in zip(paths, names)]


def _look(label, description, default):
    """[(whether a Post Process Volume changes something), (to what)]"""
    use = BoolProperty(name=label, description=f"Change this inside the volume: {description}", default=False)
    options = {"name": label, "description": description[0].upper() + description[1:], "min": 0.0, "default": default}
    if isinstance(default, tuple):
        return use, FloatVectorProperty(subtype='COLOR', size=3, soft_max=2.0, **options)
    return use, FloatProperty(soft_max=max(1.0, 2 * default), **options)


# The game's levels, those of each arena together
LEVELS = (Path(__file__).parents[1] / "assets" / "levels.txt").read_text(encoding="utf-8").split()


def _game_levels(self, context, text):
    return LEVELS                       # Blender only shows those that fit the text


class RLMM_StreamedLevel(bpy.types.PropertyGroup):
    name: StringProperty(
        name="Level", description="File name of the level to load",
        search=_game_levels)
    offset: FloatVectorProperty(
        name="Offset", description="Translation of streamed level",
        subtype='TRANSLATION', unit='LENGTH', size=3)
    rotation: FloatVectorProperty(
        name="Rotation", description="Rotation of streamed level",
        subtype='EULER', unit='ROTATION', size=3, soft_min=-math.tau, soft_max=math.tau, step=100)


COLLISIONS = (('SPHERE', "Sphere", "A sphere enclosing the mesh"),
              ('UCX', "UCX", "The associated UCX file"),
              ('AUTO', "Auto", "A convex hull reduced to 256 vertices"))


def _archetype_object_changed(self, context):
    if self.object:
        archetypes.move_in(self.id_data, self.object)


class RLMM_Archetype(bpy.types.PropertyGroup):
    name: StringProperty(
        name="Name", description="Archetype name within package", default="MyBall")
    object: PointerProperty(
        name="Object", description="Mesh data",
        type=bpy.types.Object, poll=lambda self, obj: obj.type == 'MESH' and TYPE_KEY not in obj,
        update=_archetype_object_changed)
    base_ball: EnumProperty(
        name="Based On", description="Base archetype from game files",
        items=archetypes.BASE_BALLS)
    collision: EnumProperty(
        name="Collision", description="Collision geometry for the ball", items=COLLISIONS)


def _changed(self, context):
    context.preferences.is_dirty = True                         # or Blender may not save it


def _changed_view(self, context):
    _changed(self, context)
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _dummy_assets(self):
    return self.own_dummy_assets or str(toolkit.folder(toolkit.DUMMY_ASSETS) or "")


def _set_dummy_assets(self, folder):
    folder = folder and os.path.normpath(bpy.path.abspath(folder))
    shared = toolkit.folder(toolkit.DUMMY_ASSETS)
    self.own_dummy_assets = "" if shared and folder and Path(folder) == shared else folder


class RLMM_Preferences(bpy.types.AddonPreferences):
    """The same for all files, because it's about the computer or Blender's window and not the map.

    The settings are in the sidebar, under Overlays and Export."""
    bl_idname = base_package

    copy_folder: StringProperty(
        name="Also Copy To", description="A second folder to export a copy to",
        subtype='DIR_PATH', update=_changed)
    team_sides: BoolProperty(
        name="Team Sides", description="Tint the background blue and orange along Y", default=True,
        update=_changed_view)
    max_multiplayer_size: BoolProperty(
        name="Max Multiplayer Size", description="Show the largest size for multiplayer maps", update=_changed_view)
    soccar_field: BoolProperty(
        name="Soccar Field", description="Show the outline of the standard field", update=_changed_view)

    # What the browser for Dummy Assets shows. Only stored if it's another folder than the one from RLMM Toolkit
    own_dummy_assets: StringProperty(options={'HIDDEN'}, update=_changed)
    dummy_assets: StringProperty(
        name="Dummy Assets", description="Folder with the Dummy Asset packages. Clear it to use the one that is set "
        "in RLMM Toolkit", subtype='DIR_PATH', options={'SKIP_SAVE'}, get=_dummy_assets, set=_set_dummy_assets)

    def draw(self, context):
        self.layout.label(text="Directories")
        box = self.layout.box()
        for key, label in toolkit.FOLDERS:
            path = toolkit.folder(key)
            if key == toolkit.DUMMY_ASSETS and os.path.isdir(self.own_dummy_assets):
                path = self.own_dummy_assets
            split = box.split(factor=0.2)
            split.label(text=label)
            split.label(text=str(path) if path else "Not set", icon='CHECKMARK' if path else 'ERROR')


class RLMM_SceneSettings(bpy.types.PropertyGroup):
    title: StringProperty(name="Title", description="Name of the map")
    author: StringProperty(name="Author", description="Your name")
    world_post_process_chain: EnumProperty(
        name="World Post Process Chain", description="In-game post process chain for the whole map",
        items=[('NONE', "None", "Game default"), *_assets(WORLD_CHAINS)])
    enable_bloom: BoolProperty(
        name="Enable Bloom", description="Glow around bright surfaces", default=True)
    bloom_scale: FloatProperty(
        name="Bloom Scale", description="Strength of the glow", min=0.0, soft_max=2.0, default=1.0)
    bloom_threshold: FloatProperty(
        name="Bloom Threshold", description="Brightness at which glow starts", min=0.0, soft_max=2.0, default=1.0)
    bloom_tint: FloatVectorProperty(
        name="Bloom Tint", description="Color of the glow",
        subtype='COLOR', size=3, min=0.0, max=1.0, default=(1.0, 1.0, 1.0))
    scene_high_lights: FloatVectorProperty(
        name="Scene High Lights", description="Sets brightest color in the map",
        subtype='COLOR', size=3, min=0.0, soft_max=2.0, default=(1.0, 1.0, 1.0))
    scene_mid_tones: FloatVectorProperty(
        name="Scene Mid Tones", description="Sets middle colors in the map",
        subtype='COLOR', size=3, min=0.0, soft_max=2.0, default=(1.0, 1.0, 1.0))
    scene_shadows: FloatVectorProperty(
        name="Scene Shadows", description="Sets darkest shadow color in the map",
        subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.04, 0.04, 0.04))
    # The identifiers are Rocket League's own names
    mirror_field_type: EnumProperty(
        name="Mirror Field Type", description="How the player spawns are mirrored for the other team",
        items=(('MFT_None', "None", "Not mirrored: place the spawns of both teams"),
               ('MFT_X', "X", "Mirrored across the X axis"),
               ('MFT_Y', "Y", "Mirrored across the Y axis"),
               ('MFT_XY', "XY", "Mirrored across both axes, as on standard maps"),
               ('MFT_TeamIndex', "TeamIndex", "Use the Team Index of the spawns")),
        default='MFT_XY')
    mirror_field_xy_rotation: IntProperty(
        name="Mirror Field XYRotation", description="How far mirrored spawns are rotated, in degrees",
        min=-360, max=360, default=180)
    can_mirror_training: BoolProperty(
        name="Can Mirror Training", description="Allow mirroring in training",
        default=False)
    kill_z: FloatProperty(
        name="Kill Z", description="Anything that falls below this height is destroyed",
        subtype='DISTANCE', unit='LENGTH', default=-25.0)
    soft_kill: FloatProperty(
        name="Soft Kill", description="Player camera will not fall below this level",
        subtype='DISTANCE', unit='LENGTH', default=-20.0)
    streamed_levels: CollectionProperty(type=RLMM_StreamedLevel)
    streamed_level_index: IntProperty(name="Streamed Level", description="Selected streamed level", min=0)
    archetypes: CollectionProperty(type=RLMM_Archetype)
    archetype_index: IntProperty(name="Archetype", description="Selected archetype", min=0)
    last_export: StringProperty(options={'HIDDEN'})             # JSON: its path and options, for exporting again


_TILE_ACTOR = 4                 # the number of Dropshot Tile in actor_type


def _shown_actor(self, stored, is_set):
    """TYPE_KEY makes an object a tile, not what's stored here."""
    return _TILE_ACTOR if tiles.is_tile(self.id_data) else stored


def _choose_actor(self, chosen, stored, is_set):
    obj = self.id_data
    if chosen == _TILE_ACTOR:
        mark(obj, DROPSHOT_TILE, False)
        return stored
    if tiles.is_tile(obj):
        del obj[TYPE_KEY]
    return chosen


def _is_other_tile(self, obj):
    return tiles.is_tile(obj) and obj != self.id_data


def _tile_neighbor_mode_changed(self, context):
    """Manual starts with the automatic neighbors."""
    if self.tile_neighbor_mode == 'MANUAL' and not self.tile_neighbors:
        for obj in tiles.Neighbors(context.view_layer).automatic(self.id_data):
            self.tile_neighbors.add().object = obj


def _tile_neighbor_picked(self, context):
    """Moves it to the list, which leaves the field empty for the next one."""
    if picked := self.tile_neighbor_to_add:
        if all(item.object != picked for item in self.tile_neighbors):
            self.tile_neighbors.add().object = picked
        self.tile_neighbor_to_add = None


class RLMM_TileNeighbor(bpy.types.PropertyGroup):
    object: PointerProperty(type=bpy.types.Object)


class RLMM_ObjectSettings(bpy.types.PropertyGroup):
    # Player spawns
    team_index: IntProperty(
        name="Team Index", description="0 = Blue, 1 = Orange",
        min=0, soft_max=1, max=255, default=1)
    spawn_team: _team("team_index", "Team that spawns here")
    primary_start: BoolProperty(
        name="Primary Start", description="Set False for Demo respawns",
        default=True)
    # Pylon
    field_size: FloatVectorProperty(
        name="Field Size", description="Field size, used by some game data",
        subtype='XYZ_LENGTH', unit='LENGTH', size=3, min=0.0, default=(200.0, 200.0, 200.0))
    field_extent: FloatVectorProperty(
        name="Field Extent", description="The pylon's FieldExtent setting",
        subtype='XYZ_LENGTH', unit='LENGTH', size=3, min=0.0, default=(200.0, 200.0, 2.0))
    # Goals
    goal_orientation: PointerProperty(
        name="Goal Orientation", description="PointInSpace required for goal explosion spawnpoint",
        type=bpy.types.Object, poll=_is_point)
    goal_direction: PointerProperty(
        name="Goal Direction", description="PointInSpace required for goal explosion spawnpoint",
        type=bpy.types.Object, poll=_is_point)
    team_num: IntProperty(
        name="Team Num", description="0 = Award point to Blue, 1 = Orange",
        min=0, soft_max=1, max=255, default=0)
    goal_team: _team("team_num", "Team that gets the point")
    points_to_award: IntProperty(
        name="Points To Award", description="Score per goal", min=0, default=1)
    goal_enabled: BoolProperty(
        name="Enabled", description="Can be scored in", default=True)
    no_goal_indicator: BoolProperty(
        name="No Goal Indicator", description="Hide border or shields", default=False)
    only_goals_from_direction: BoolProperty(
        name="Only Goals From Direction", description="Restrict direction of scoring",
        default=False)
    # Boosts. Each has its own amount, so each has its own default to go back to
    pad_boost_amount: FloatProperty(
        name="Boost Amount", description="Percent boost given on pickup",
        subtype='PERCENTAGE', min=0.0, soft_max=100.0, precision=1, default=11.8)
    pill_boost_amount: FloatProperty(
        name="Boost Amount", description="Percent boost given on pickup",
        subtype='PERCENTAGE', min=0.0, soft_max=100.0, precision=1, default=100.0)
    # SwagLight. Directions are the object's own, values are those of the UDK template maps
    uniform_horizontal: BoolProperty(
        name="Uniform horizontal lighting", description="Use the same intensity and color for the four lights that "
                                                        "point sideways", default=False)
    down_intensity: _intensity("down, the only one with shadows", 1.3)
    down_color: _color("down, the only one with shadows", 255, 255, 255)
    up_intensity: _intensity("up", 0.3)
    up_color: _color("up", 255, 255, 255)
    x_plus_intensity: _intensity("towards +X, or sideways if all four are the same", 0.3)
    x_plus_color: _color("towards +X, or sideways if all four are the same", 255, 255, 255)
    x_minus_intensity: _intensity("towards -X", 0.3)
    x_minus_color: _color("towards -X", 255, 255, 255)
    y_plus_intensity: _intensity("towards +Y", 0.1)
    y_plus_color: _color("towards +Y", 215, 215, 227)
    y_minus_intensity: _intensity("towards -Y", 0.1)
    y_minus_color: _color("towards -Y", 255, 244, 242)
    # Lights
    cast_shadows: BoolProperty(         # only for SwagLights, others use Blender's own setting
        name="Cast Shadows", description="Cast shadows from main light",
        default=True)
    cast_static_shadows: BoolProperty(
        name="Cast Static Shadows", description="Static meshes cast shadows", default=True)
    cast_dynamic_shadows: BoolProperty(
        name="Cast Dynamic Shadows", description="Dynamic meshes cast shadows", default=True)
    shadow_filter_quality: EnumProperty(
        name="Shadow Filter Quality", description="Shadow edge smoothing quality",
        items=(('SFQ_Low', "Low", ""), ('SFQ_Medium', "Medium", ""), ('SFQ_High', "High", "")), default='SFQ_High')
    mod_shadow_color: FloatVectorProperty(
        name="Mod Shadow Color", description="Black level of shadows, darker for more intense",
        subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0, default=(156 / 255,) * 3)       # 9C9C9C
    lighting_channels: BoolVectorProperty(
        name="Lighting Channels", description="Light only reaches objects sharing these channels",
        size=len(LIGHTING_CHANNELS), default=[name in LIGHT_CHANNELS for name in LIGHTING_CHANNELS])
    # SceneCaptureCubeMapActors
    capture_target: EnumProperty(
        name="Texture Target", description="In-game cubemap to target", items=_assets(CUBE_TARGETS))
    capture_post_process: EnumProperty(
        name="Post Process", description="Blur on cubemap texture",
        items=[('NONE', "None", "No filter"), *_assets(POST_PROCESS_CHAINS)], default="PostProcess.Cubemap_Blur64_PP")
    capture_frame_rate: FloatProperty(
        name="Frame Rate", description="0 = capture once on level load", min=0.0, default=0.0)
    capture_max_time: FloatProperty(
        name="Max Capture Time", description="Stop capturing after this long, 0 breaks reflections",
        min=0.0, soft_max=10.0, default=2.0, unit='TIME_ABSOLUTE')
    capture_near_plane: FloatProperty(
        name="Near Plane", description="Cull all closer geometry",
        subtype='DISTANCE', unit='LENGTH', min=0.0, default=0.1)
    capture_far_plane: FloatProperty(
        name="Far Plane", description="Cull all further geometry",
        subtype='DISTANCE', unit='LENGTH', min=0.0, default=10000.0)
    # Fog
    fog_enabled: BoolProperty(
        name="Enabled", description="Kismet can toggle this", default=True)
    fog_density: FloatProperty(
        name="Fog Density", description="Overall thickness", min=0.0, soft_max=2.0, precision=3, default=0.02)
    fog_falloff: FloatProperty(
        name="Fog Height Falloff", description="How fast fog thins out with height",
        min=0.0, soft_max=2.0, precision=3, default=0.2)
    fog_max_opacity: FloatProperty(
        name="Fog Max Opacity", description="1 = Can completely hide distant objects", min=0.0, max=1.0, default=1.0)
    fog_start_distance: FloatProperty(
        name="Start Distance", description="Distance from the camera where fog starts",
        subtype='DISTANCE', unit='LENGTH', min=0.0, default=0.0)
    fog_angle: FloatProperty(
        name="Light Terminator Angle", description="Angle from straight up where both colors mix evenly",
        subtype='ANGLE', min=0.0, max=math.pi, default=math.pi / 4)
    fog_opposite_brightness: FloatProperty(
        name="Opposite Light Brightness", description="Brightness of the lower color",
        min=0.0, soft_max=2.0, default=0.2)
    fog_opposite_color: FloatVectorProperty(
        name="Opposite Light Color", description="Fog color towards the horizon and below",
        subtype='COLOR', size=3, min=0.0, max=1.0, default=[(value / 255) ** 2.2 for value in (177, 208, 255)])
    fog_brightness: FloatProperty(
        name="Light Inscattering Brightness", description="Brightness of the upper color",
        min=0.0, soft_max=2.0, default=1.0)
    fog_color: FloatVectorProperty(
        name="Light Inscattering Color", description="Fog color towards the sky",
        subtype='COLOR', size=3, min=0.0, max=1.0, default=[(value / 255) ** 2.2 for value in (245, 212, 41)])
    # Particle systems
    particle_system: StringProperty(
        name="Asset", description="Format: ParticleSystem'Package.Group.Name'")
    # What comes from the browser for Dummy Assets, except for particle systems
    dummy_asset: StringProperty(
        name="Asset", description="Format: StaticMesh'Package.Group.Name'")
    # Cameras
    camera_actor: BoolProperty(
        name="CameraActor", description="Default viewpoint on map load", default=False)
    # Meshes
    physical_material: PointerProperty(
        name="Physical Material", description="Physics engine properties of surface",
        type=bpy.types.NodeTree, poll=is_physical_material)
    sticky_wheels: BoolProperty(default=False)      # from before there were physical materials, which upgrades this
    rb_channel: EnumProperty(
        name="RBChannel", description="What this collides with",
        items=(('RBCC_Default', "RBCC_Default", "Collides with cars and balls"),
               ('RBCC_VehicleBlocker', "RBCC_VehicleBlocker", "Only collides with cars"),
               ('RBCC_BallBlocker', "RBCC_BallBlocker", "Only collides with balls")),
        default='RBCC_Default')
    block_rigid_body: BoolProperty(
        name="Block Rigid Body", description="Solid for cars and balls", default=True)
    disable_all_rigid_body: BoolProperty(
        name="Disable All Rigid Body", description="Omit from all physics, such as a skybox",
        default=False)
    actor_type: EnumProperty(
        name="Actor", description="Unreal Engine actor type",
        items=(('StaticMeshActor', "StaticMeshActor", "Never moves", 0),
               ('InterpActor', "InterpActor", "Movable mesh", 1),
               ('CarDemoActor_TA', "CarDemoActor", "Demolishes cars on touch", 3),      # 2 was KActor
               ('BreakOutActor_Platform_TA', "Dropshot Tile", "Floor tile for Dropshot", _TILE_ACTOR)),
        default='StaticMeshActor', get_transform=_shown_actor, set_transform=_choose_actor)
    generate_kactor: BoolProperty(
        name="Generate KActor", description="Generate a KActor which moves with this mesh", default=False)
    kactor_collision: EnumProperty(
        name="Collision", description="Collision geometry for the KActor", items=COLLISIONS, default='UCX')
    hidden_game: BoolProperty(
        name="Hidden In Game", description="Don't show this in the game", default=False)
    cast_shadow: BoolProperty(
        name="Cast Shadow", description="Cast any shadows", default=True)
    cast_dynamic_shadow: BoolProperty(
        name="Cast Dynamic Shadow", description="Cast real-time shadows", default=True)
    cast_static_shadow: BoolProperty(
        name="Cast Static Shadow", description="Cast baked shadows", default=True)
    self_shadow_only: BoolProperty(
        name="Self Shadow Only", description="Only cast shadows on itself", default=False)
    # The defaults depend on the actor: StaticMeshActors, those that move, and tiles, which are as in Dropshot
    static_precomputed_shadows: _precomputed_shadows(True)
    dynamic_precomputed_shadows: _precomputed_shadows(False)
    tile_precomputed_shadows: _precomputed_shadows(True)
    static_channels: _mesh_channels("Static")
    dynamic_channels: _mesh_channels("Dynamic")
    tile_channels: _mesh_channels("Dynamic")
    tile_cast_shadow: BoolProperty(
        name="Cast Shadow", description="Cast any shadows", default=False)
    # Dropshot tiles
    tile_team: IntProperty(
        name="Team Index", description="0 = Blue, 1 = Orange", min=0, soft_max=1, max=255, default=0)
    tile_owner: _team("tile_team", "Team defending this tile")
    tile_max_damage: IntProperty(
        name="Max Damage", description="Number of hits to break tile", min=1, default=2)
    tile_car_collision: BoolProperty(
        name="Car Collision", description="Block cars after tile breaks", default=True)
    tile_neighbor_mode: EnumProperty(
        name="Neighbors", description="Tiles damaged along with this one",
        items=(('AUTO', "Auto", "Adjacent tiles of the same team"), ('MANUAL', "Manual", "Chosen tiles")),
        update=_tile_neighbor_mode_changed)
    tile_neighbors: CollectionProperty(type=RLMM_TileNeighbor)
    tile_neighbor_to_add: PointerProperty(
        name="Add", description="Pick a tile to add",
        type=bpy.types.Object, poll=_is_other_tile, update=_tile_neighbor_picked)
    # Volumes. Numbers are as UDK shows them
    blocking_channel: EnumProperty(
        name="RBChannel", description="What this collides with",
        items=(('RBCC_BlockingVolume', "RBCC_BlockingVolume", "Collides with cars and balls"),
               ('RBCC_Default', "RBCC_Default", "Collides with cars and balls"),
               ('RBCC_VehicleBlocker', "RBCC_VehicleBlocker", "Only collides with cars"),
               ('RBCC_BallBlocker', "RBCC_BallBlocker", "Only collides with balls")),
        default='RBCC_BlockingVolume')
    trigger_enabled: BoolProperty(
        name="Enabled", description="Whether this works from the start", default=True)
    gravity_z: FloatProperty(
        name="Gravity Z", description="Rocket League's default gravity is -650", default=-520.0)
    force_direction: EnumProperty(
        name="Force Direction", description="Direction of impulse",
        items=(('EFD_VolumeRotation', "Volume Rotation", "Along the shown axis"),
               ('EFD_ActorVelocity', "Actor Velocity", "In line with actor"),
               ('EFD_Custom', "Custom", "Orientation of object")), default='EFD_VolumeRotation')
    custom_force_direction: PointerProperty(
        name="Custom Force Direction", description="Object providing force orientation",
        type=bpy.types.Object)
    constant_force_mode: _force_mode("Constant Force Mode", "Apply continuously", 'ForceMode_Force')
    constant_force: FloatProperty(
        name="Constant Force", description="How strong the push is as long as something is inside", default=0.0)
    enter_force_mode: _force_mode("Enter Force Mode", "Apply on enter", 'ForceMode_Impulse')
    enter_force: FloatProperty(
        name="Enter Force", description="How strong the push is when something enters", default=0.0)
    look_enabled: BoolProperty(name="Enabled", description="Whether this works from the start", default=True)
    look_priority: FloatProperty(
        name="Priority", description="Where volumes overlap, the one with the highest priority counts", default=0.0)
    look_override_chain: BoolProperty(
        name="Override World Post Process Chain", description="Override global settings",
        default=False)
    look_duration: FloatProperty(
        name="Interpolation Duration", description="Duration of fade in/out", min=0.0,
        default=1.0)
    show_ball_indicator: BoolProperty(
        name="Show Ball Indicator", description="Draw ball indicator circle on this mesh", default=True)


for _name, _, *_about in LOOKS:
    RLMM_ObjectSettings.__annotations__.update(zip((f"use_{_name}", _name), _look(*_about)))


class RLMM_MaterialSettings(bpy.types.PropertyGroup):
    dummy_asset: StringProperty(
        name="In-Game Material", description="Format: Material'Package.Group.Name'")
    dynamic_mesh_actor: BoolProperty(
        name="DynamicMeshActor", description="Creates a DynamicMeshActor copy of this static mesh for ball-reactive materials", default=False)


class RLMM_ImageSettings(bpy.types.PropertyGroup):
    dummy_asset: StringProperty(
        name="In-Game Texture", description="Format: Texture2D'Package.Group.Name'")
    no_mipmaps: BoolProperty(
        name="NoMipmaps", description="Prevent game from dynamically adjusting resolution in-game. Use for ads or billboards.",
        default=False)


_classes = (RLMM_Preferences, RLMM_StreamedLevel, RLMM_Archetype, RLMM_SceneSettings, RLMM_TileNeighbor,
            RLMM_ObjectSettings, RLMM_MaterialSettings, RLMM_ImageSettings)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.rlmm = PointerProperty(type=RLMM_SceneSettings)
    bpy.types.Object.rlmm = PointerProperty(type=RLMM_ObjectSettings)
    bpy.types.Material.rlmm = PointerProperty(type=RLMM_MaterialSettings)
    bpy.types.Image.rlmm = PointerProperty(type=RLMM_ImageSettings)


def unregister():
    del bpy.types.Image.rlmm
    del bpy.types.Material.rlmm
    del bpy.types.Object.rlmm
    del bpy.types.Scene.rlmm
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
