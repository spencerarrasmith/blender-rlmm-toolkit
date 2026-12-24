# SPDX-License-Identifier: GPL-3.0-or-later
"""What the user can set: scene.rlmm for the whole map, object.rlmm for each object.

Lengths are in Blender units, like everything else in the scene. The exporter converts them.
"""
import math
from pathlib import Path

import bpy
from bpy.props import (BoolProperty, BoolVectorProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, PointerProperty, StringProperty)

from . import archetypes
from .add_objects import PATH_NODE, POINT_IN_SPACE, TYPE_KEY
from .physical_materials import is_physical_material
from .udk_definitions import LIGHT_CHANNELS, LIGHTING_CHANNELS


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


def _force_mode(name, when, default):
    return EnumProperty(name=name, description=f"What kind of push there is {when}", items=[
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
LEVELS = (Path(__file__).parent / "assets" / "levels.txt").read_text(encoding="utf-8").split()


def _game_levels(self, context, text):
    return LEVELS                       # Blender only shows those that fit the text


class RLMM_StreamedLevel(bpy.types.PropertyGroup):
    name: StringProperty(
        name="Level", description="The file name of the level to load, without .udk or .upk. The list has the game's "
                                  "levels, and any other name works too",
        search=_game_levels)
    offset: FloatVectorProperty(
        name="Offset", description="Where the level's own center goes",
        subtype='TRANSLATION', unit='LENGTH', size=3)
    rotation: FloatVectorProperty(
        name="Rotation", description="How the level is turned around its own center, before it's moved",
        subtype='EULER', unit='ROTATION', size=3, soft_min=-math.tau, soft_max=math.tau, step=100)


def _archetype_object_changed(self, context):
    if self.object:
        archetypes.move_in(self.id_data, self.object)


class RLMM_Archetype(bpy.types.PropertyGroup):
    name: StringProperty(
        name="Name", description="What the archetype is called in the package", default="MyBall")
    object: PointerProperty(
        name="Object", description="What it looks like. Its origin is the ball's center. The object "
                                   "is moved to the collection Archetypes, and won't be in the level",
        type=bpy.types.Object, poll=lambda self, obj: obj.type == 'MESH' and TYPE_KEY not in obj,
        update=_archetype_object_changed)
    base_ball: EnumProperty(
        name="Based On", description="The ball of the game that everything else comes from, such as how it bounces",
        items=archetypes.BASE_BALLS)
    collision: EnumProperty(
        name="Collision", description="The shape that the ball collides with",
        items=(('SPHERE', "Sphere", "A sphere as wide as the mesh, like the game's own ball"),
               ('UCX', "UCX", "The object with the same name and UCX_ in front, such as UCX_MyBall. Each of its pieces "
                              "should be convex"),
               ('AUTO', "Auto", "The convex shape around the mesh, simplified if the mesh has more than 256 faces")))


def _changed(self, context):
    context.preferences.is_dirty = True                         # or Blender may not save it


class RLMM_Preferences(bpy.types.AddonPreferences):
    """The same for all files, because it's about the computer and not the map."""
    bl_idname = __package__

    copy_folder: StringProperty(
        name="Also Copy To", description="A second folder that gets a copy of every map you export, such as the one "
                                         "your map loader reads from. Leave it empty for no copy",
        subtype='DIR_PATH', update=_changed)

    def draw(self, context):
        self.layout.prop(self, "copy_folder")


class RLMM_SceneSettings(bpy.types.PropertyGroup):
    scene_shadows: FloatVectorProperty(
        name="Scene Shadows", description="Darkens the shadows of the whole picture. Higher values are darker",
        subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.04, 0.04, 0.04))
    # The identifiers are Rocket League's own names
    mirror_field_type: EnumProperty(
        name="Mirror Field Type", description="How the player spawns are mirrored for the other team",
        items=(('MFT_None', "None", "Not mirrored: place the spawns of both teams"),
               ('MFT_X', "X", "Mirrored across the X axis"),
               ('MFT_Y', "Y", "Mirrored across the Y axis"),
               ('MFT_XY', "XY", "Mirrored across both axes, as on standard maps"),
               ('MFT_TeamIndex', "TeamIndex", "Rocket League's TeamIndex mode, which goes by the Team Index of the spawns")),
        default='MFT_XY')
    mirror_field_xy_rotation: IntProperty(
        name="Mirror Field XYRotation", description="How far mirrored spawns are turned, in degrees",
        min=-360, max=360, default=180)
    can_mirror_training: BoolProperty(
        name="Can Mirror Training", description="The map's bCanMirrorTraining setting. The game's own default is on",
        default=False)
    kill_z: FloatProperty(
        name="Kill Z", description="Anything that falls below this height is destroyed",
        subtype='DISTANCE', unit='LENGTH', default=-25.0)
    soft_kill: FloatProperty(
        name="Soft Kill", description="Written to the world's SoftKill setting, with bSoftKillZ switched on",
        subtype='DISTANCE', unit='LENGTH', default=-20.0)
    streamed_levels: CollectionProperty(type=RLMM_StreamedLevel)
    streamed_level_index: IntProperty(name="Streamed Level", description="The level whose settings are shown", min=0)
    archetypes: CollectionProperty(type=RLMM_Archetype)
    archetype_index: IntProperty(name="Archetype", description="The archetype whose settings are shown", min=0)
    last_export: StringProperty(options={'HIDDEN'})             # JSON: its path and options, for exporting again


class RLMM_ObjectSettings(bpy.types.PropertyGroup):
    # Player spawns
    team_index: IntProperty(
        name="Team Index", description="The team that spawns here. Maps usually place the spawns of team 1 and "
                                       "have the game mirror them for the other",
        min=0, soft_max=1, max=255, default=1)
    primary_start: BoolProperty(
        name="Primary Start", description="Used at kickoff. Standard maps switch this off for four of their nine spawns",
        default=True)
    # Pylon
    field_size: FloatVectorProperty(
        name="Field Size", description="The pylon's FieldSize setting",
        subtype='XYZ_LENGTH', unit='LENGTH', size=3, min=0.0, default=(200.0, 200.0, 200.0))
    field_extent: FloatVectorProperty(
        name="Field Extent", description="The pylon's FieldExtent setting",
        subtype='XYZ_LENGTH', unit='LENGTH', size=3, min=0.0, default=(200.0, 200.0, 2.0))
    # Goals
    goal_orientation: PointerProperty(
        name="Goal Orientation", description="A Point In Space on the front that looks onto the field. "
                                             "If empty, the exporter makes one",
        type=bpy.types.Object, poll=_is_point)
    goal_direction: PointerProperty(
        name="Goal Direction", description="A Point In Space, normally the same as for Goal Orientation. "
                                           "If empty, the exporter makes one",
        type=bpy.types.Object, poll=_is_point)
    team_num: IntProperty(
        name="Team Num", description="The team that gets the points for scoring here. In standard maps, team 0 "
                                     "shoots at the goal at +Y in Blender and team 1 at the one at -Y",
        min=0, max=1, default=0)
    points_to_award: IntProperty(
        name="Points To Award", description="How much a ball in this goal counts", min=0, default=1)
    goal_enabled: BoolProperty(
        name="Enabled", description="Whether balls can score here from the start", default=True)
    no_goal_indicator: BoolProperty(
        name="No Goal Indicator", description="Hide the marker that shows players where the goal is", default=False)
    only_goals_from_direction: BoolProperty(
        name="Only Goals From Direction", description="Only count balls that come in through the front",
        default=False)
    # Boosts. Each has its own amount, so each has its own default to go back to
    pad_boost_amount: FloatProperty(
        name="Boost Amount", description="How much of a full tank this gives",
        subtype='PERCENTAGE', min=0.0, soft_max=100.0, precision=1, default=11.8)
    pill_boost_amount: FloatProperty(
        name="Boost Amount", description="How much of a full tank this gives",
        subtype='PERCENTAGE', min=0.0, soft_max=100.0, precision=1, default=100.0)
    # SwagLight. Directions are the object's own, values are those of the UDK template maps
    uniform_horizontal: BoolProperty(
        name="Uniform horizontal lighting", description="Use the same intensity and color for the four lights that "
                                                        "shine sideways", default=False)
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
        name="Cast Shadows", description="Whether the light from above casts shadows. The others never do",
        default=True)
    cast_static_shadows: BoolProperty(
        name="Cast Static Shadows", description="Cast shadows of things that never move", default=True)
    cast_dynamic_shadows: BoolProperty(
        name="Cast Dynamic Shadows", description="Cast shadows of things that move, such as cars", default=True)
    shadow_filter_quality: EnumProperty(
        name="Shadow Filter Quality", description="How smooth the edges of shadows are",
        items=(('SFQ_Low', "Low", ""), ('SFQ_Medium', "Medium", ""), ('SFQ_High', "High", "")), default='SFQ_High')
    mod_shadow_color: FloatVectorProperty(
        name="Mod Shadow Color", description="What the picture is multiplied by where there's a shadow. "
                                             "White makes shadows invisible",
        subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0, default=(156 / 255,) * 3)       # 9C9C9C
    lighting_channels: BoolVectorProperty(
        name="Lighting Channels", description="The light only reaches objects that share a channel with it. "
                                              "Exported meshes are in Static",
        size=len(LIGHTING_CHANNELS), default=[name in LIGHT_CHANNELS for name in LIGHTING_CHANNELS])
    # SceneCaptureCubeMapActors. Distances are as UDK shows them
    capture_target: EnumProperty(
        name="Texture Target", description="The game's texture that this draws to. With GrassCube, reflections show "
                                           "this map", items=_assets(CUBE_TARGETS))
    capture_post_process: EnumProperty(
        name="Post Process", description="The filter for the picture. More blur makes reflections look less sharp",
        items=[('NONE', "None", "No filter"), *_assets(POST_PROCESS_CHAINS)], default="PostProcess.Cubemap_Blur64_PP")
    capture_frame_rate: FloatProperty(
        name="Frame Rate", description="How often to take the picture, in times a second. 0 takes it once, when the "
                                       "map loads. High values slow the game down", min=0.0, default=0.0)
    capture_near_plane: FloatProperty(
        name="Near Plane", description="Leave out what's closer than this, in Unreal units", min=0.0, default=10.0)
    capture_far_plane: FloatProperty(
        name="Far Plane", description="Leave out what's further away than this, in Unreal units", min=0.0,
        default=1000000.0)
    # Cameras
    camera_actor: BoolProperty(
        name="CameraActor", description="Put this camera in the map, for Kismet to refer to", default=False)
    # Meshes
    physical_material: PointerProperty(
        name="Physical Material", description="What this surface does to cars and the ball",
        type=bpy.types.NodeTree, poll=is_physical_material)
    sticky_wheels: BoolProperty(default=False)      # from before there were physical materials, which upgrades this
    rb_channel: EnumProperty(
        name="RBChannel", description="What this collides with",
        items=(('RBCC_Default', "RBCC_Default", "Collides with cars and the ball"),
               ('RBCC_VehicleBlocker', "RBCC_VehicleBlocker", "Only blocks cars"),
               ('RBCC_BallBlocker', "RBCC_BallBlocker", "Only blocks the ball")),
        default='RBCC_Default')
    block_rigid_body: BoolProperty(
        name="Block Rigid Body", description="Solid for cars and the ball", default=True)
    disable_all_rigid_body: BoolProperty(
        name="Disable All Rigid Body", description="Leave this out of the physics, so that nothing collides with it",
        default=False)
    actor_type: EnumProperty(
        name="Actor", description="What kind of actor this is in the map",
        items=(('StaticMeshActor', "StaticMeshActor", "Never moves. For most of a map", 0),
               ('InterpActor', "InterpActor", "Kismet and Matinee can move it. Collides with cars and the ball if "
                                              "Generate KActor is on", 1),
               ('CarDemoActor_TA', "CarDemoActor", "Demolishes the cars that touch it", 3)),     # 2 was KActor
        default='StaticMeshActor')
    generate_kactor: BoolProperty(
        name="Generate KActor", description="Make this solid for cars and the ball: the map gets an invisible KActor "
                                            "in the shape of the mesh without its hollows, and Kismet that keeps "
                                            "moving it to this InterpActor", default=False)
    hidden_game: BoolProperty(
        name="Hidden In Game", description="Don't show this in the game", default=False)
    # Dropshot tiles
    tile_team: IntProperty(
        name="Team Index", description="The half of the floor that this belongs to. In the example map, tiles at -Y in "
                                       "Blender are team 1", min=0, max=1, default=0)
    tile_max_damage: IntProperty(
        name="Max Damage", description="The tile's MaxDamage setting", min=1, default=2)
    tile_car_collision: BoolProperty(
        name="Car Collision", description="Add an invisible floor for cars that stays when the tile breaks. Tiles "
                                          "themselves only stop the ball", default=True)
    # Volumes. Numbers are as UDK shows them
    blocking_channel: EnumProperty(
        name="RBChannel", description="What this collides with",
        items=(('RBCC_BlockingVolume', "RBCC_BlockingVolume", "Collides with cars and the ball"),
               ('RBCC_Default', "RBCC_Default", "Collides with cars and the ball"),
               ('RBCC_VehicleBlocker', "RBCC_VehicleBlocker", "Only blocks cars"),
               ('RBCC_BallBlocker', "RBCC_BallBlocker", "Only blocks the ball")),
        default='RBCC_BlockingVolume')
    trigger_enabled: BoolProperty(
        name="Enabled", description="Whether this works from the start", default=True)
    gravity_z: FloatProperty(
        name="Gravity Z", description="Gravity inside the volume, in Unreal units per second squared. Negative values "
                                      "pull down. Rocket League's normal gravity is -650", default=-520.0)
    force_direction: EnumProperty(
        name="Force Direction", description="Where things are pushed",
        items=(('EFD_VolumeRotation', "Volume Rotation", "Along the volume's own +X, where its arrow points"),
               ('EFD_ActorVelocity', "Actor Velocity", "Where the car or ball is already going"),
               ('EFD_Custom', "Custom", "As the object below says")), default='EFD_VolumeRotation')
    custom_force_direction: PointerProperty(
        name="Custom Force Direction", description="The object that gives the direction, such as a Point In Space",
        type=bpy.types.Object)
    constant_force_mode: _force_mode("Constant Force Mode", "as long as something is inside", 'ForceMode_Force')
    constant_force: FloatProperty(
        name="Constant Force", description="How strong the push is as long as something is inside", default=0.0)
    enter_force_mode: _force_mode("Enter Force Mode", "when something enters", 'ForceMode_Impulse')
    enter_force: FloatProperty(
        name="Enter Force", description="How strong the push is when something enters", default=0.0)
    look_enabled: BoolProperty(name="Enabled", description="Whether this works from the start", default=True)
    look_priority: FloatProperty(
        name="Priority", description="Where volumes overlap, the one with the highest priority counts", default=0.0)
    look_override_chain: BoolProperty(
        name="Override World Post Process Chain", description="The volume's bOverrideWorldPostProcessChain setting",
        default=False)
    look_duration: FloatProperty(
        name="Interpolation Duration", description="Seconds until the picture has changed after entering", min=0.0,
        default=1.0)
    show_ball_indicator: BoolProperty(
        name="Show Ball Indicator", description="Draw the circle that shows where the ball is on this surface. "
                                                "Sets bAcceptsDynamicDecals", default=True)


for _name, _, *_about in LOOKS:
    RLMM_ObjectSettings.__annotations__.update(zip((f"use_{_name}", _name), _look(*_about)))


class RLMM_MaterialSettings(bpy.types.PropertyGroup):
    dummy_asset: StringProperty(
        name="In-Game Material", description="The full name of the game's material that this stands for, as UDK copies "
                                             "it: Material'Package.Group.Name'")
    dynamic_mesh_actor: BoolProperty(
        name="DynamicMeshActor", description="Turn this on for materials that react to the ball, such as the game's "
                                             "fences. The map gets a copy of the faces with it as a "
                                             "DynamicMeshActor_TA, exactly over the mesh itself, which keeps the "
                                             "collision", default=False)


class RLMM_ImageSettings(bpy.types.PropertyGroup):
    no_mipmaps: BoolProperty(
        name="NoMipmaps", description="Export only the full size of this image, without the smaller versions that are "
                                      "used further away. It stays sharp, but flickers in the distance",
        default=False)


_classes = (RLMM_Preferences, RLMM_StreamedLevel, RLMM_Archetype, RLMM_SceneSettings, RLMM_ObjectSettings,
            RLMM_MaterialSettings, RLMM_ImageSettings)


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
