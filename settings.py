# SPDX-License-Identifier: GPL-3.0-or-later
"""What the user can set: scene.rlmm for the whole map, object.rlmm for each object.

Lengths are in Blender units, like everything else in the scene. The exporter converts them.
"""
import bpy
from bpy.props import (BoolProperty, BoolVectorProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty,
                       PointerProperty, StringProperty)

from .add_objects import POINT_IN_SPACE, TYPE_KEY
from .udk_writer import LIGHT_CHANNELS, LIGHTING_CHANNELS


def _is_point(self, obj):
    return obj.get(TYPE_KEY) == POINT_IN_SPACE


def _intensity(direction, default):
    return FloatProperty(name="Intensity", description=f"Brightness of the light that shines {direction}",
                         min=0.0, soft_max=5.0, step=5, precision=2, default=default)


def _color(direction, *default):
    """`default`: red, green and blue as UDK shows them, from 0 to 255."""
    return FloatVectorProperty(name="Color", description=f"Color of the light that shines {direction}",
                               subtype='COLOR', size=3, min=0.0, max=1.0,
                               default=[(value / 255) ** 2.2 for value in default])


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
    # Meshes
    sticky_wheels: BoolProperty(
        name="Sticky Wheels", description="Wheels hold on to this surface, so cars can drive up walls and ceilings",
        default=False)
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
    show_ball_indicator: BoolProperty(
        name="Show Ball Indicator", description="Draw the circle that shows where the ball is on this surface. "
                                                "Sets bAcceptsDynamicDecals", default=True)


class RLMM_MaterialSettings(bpy.types.PropertyGroup):
    dummy_asset: StringProperty(
        name="In-Game Material", description="The full name of the game's material that this stands for, as UDK copies "
                                             "it: Material'Package.Group.Name'")


class RLMM_ImageSettings(bpy.types.PropertyGroup):
    no_mipmaps: BoolProperty(
        name="NoMipmaps", description="Export only the full size of this image, without the smaller versions that are "
                                      "used further away. It stays sharp, but flickers in the distance",
        default=False)


_classes = (RLMM_SceneSettings, RLMM_ObjectSettings, RLMM_MaterialSettings, RLMM_ImageSettings)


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
