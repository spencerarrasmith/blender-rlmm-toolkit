# SPDX-License-Identifier: GPL-3.0-or-later
"""The "RLMM Toolkit" panel in the Properties editor's Object tab. What it shows depends on the object."""
import bpy

from ..export.collision import MESH_TYPES, PREFIX, has_shapes
from ..export.scene import LIGHT_KINDS, lighting_names
from ..objects import materials, physical_materials
from ..objects.add import (BLOCKING_VOLUME, BOOST_PAD, BOOST_PILL, CUBE_CAPTURE, DROPSHOT_TILE, DYNAMIC_TRIGGER_VOLUME,
                           FOG, FORCE_VOLUME, GAME_MESH, GOAL, GRAVITY_VOLUME, PARTICLE_SYSTEM, PLAYER_SPAWN,
                           POST_PROCESS_VOLUME, PYLON, SKELETAL_MESH, SOUND, SWAG_LIGHT, TYPE_KEY)
from ..objects.settings import LOOKS
from ..udk.definitions import LIGHTING_CHANNELS
from . import icons, tile_neighbors


def _draw_team(layout, settings, team, index):
    """A button for each team, and the number for anything else."""
    split = layout.split(factor=0.28)               # less than Blender's 0.4, so that all of it fits
    label = split.row()
    label.alignment = 'RIGHT'
    label.label(text="Team")
    split = split.split(factor=0.66, align=True)
    split.use_property_split = False
    row = split.row(align=True)
    row.prop_enum(settings, team, 'BLUE')
    row.prop_enum(settings, team, 'ORANGE')
    split.prop(settings, index, text="")


def _draw_player_spawn(layout, settings):
    _draw_team(layout, settings, "spawn_team", "team_index")
    layout.prop(settings, "primary_start")


def _draw_pylon(layout, settings):
    layout.prop(settings, "field_size")
    layout.prop(settings, "field_extent")


def _draw_goal(layout, settings):
    layout.prop(settings, "goal_orientation")
    layout.prop(settings, "goal_direction")
    _draw_team(layout, settings, "goal_team", "team_num")
    layout.prop(settings, "points_to_award")
    layout.prop(settings, "goal_enabled")
    layout.prop(settings, "no_goal_indicator")
    layout.prop(settings, "only_goals_from_direction")


def _draw_boost_pad(layout, settings):
    layout.prop(settings, "pad_boost_amount")


def _draw_boost_pill(layout, settings):
    layout.prop(settings, "pill_boost_amount")


def _draw_swag_light(layout, settings):
    sides = [("+X", "x_plus"), ("-X", "x_minus"), ("+Y", "y_plus"), ("-Y", "y_minus")]
    if settings.uniform_horizontal:
        sides = [("Horizontal", "x_plus")]          # the exporter uses this one for all four, too
    layout.prop(settings, "uniform_horizontal")
    for title, name in [("Down", "down"), ("Up", "up"), *sides]:
        row = layout.row(heading=title)
        row.prop(settings, name + "_intensity", text="")
        row.prop(settings, name + "_color", text="")


def _draw_cube_capture(layout, settings):
    layout.prop(settings, "capture_target")
    layout.prop(settings, "capture_post_process")
    layout.prop(settings, "capture_frame_rate")
    layout.prop(settings, "capture_max_time")
    layout.prop(settings, "capture_near_plane")
    layout.prop(settings, "capture_far_plane")


def _draw_fog(layout, settings):
    layout.prop(settings, "fog_enabled")
    for name in ("density", "falloff", "max_opacity", "start_distance", "angle"):
        layout.prop(settings, "fog_" + name)
    for title, name in (("Opposite Light", "fog_opposite_"), ("Light Inscattering", "fog_")):
        split = layout.split(factor=0.4)
        label = split.row()
        label.alignment = 'RIGHT'
        label.label(text=title)
        row = split.row(align=True)
        row.use_property_split = False
        row.prop(settings, name + "brightness", text="")
        row.prop(settings, name + "color", text="")


def _draw_particle_system(layout, settings):
    column = layout.column()
    column.use_property_split = False
    column.label(text="Asset:")
    column.prop(settings, "particle_system", text="", placeholder="ParticleSystem'Package.Group.Name'")
    if settings.particle_system and not materials.parse_reference(settings.particle_system, "ParticleSystem"):
        column.label(text="Not a full name like ParticleSystem'Package.Group.Name'", icon='ERROR')


def _draw_game_mesh(layout, settings):
    column = layout.column()
    column.use_property_split = False
    column.label(text="Asset:")
    column.prop(settings, "dummy_asset", text="", placeholder="StaticMesh'Package.Group.Name'")
    if not materials.parse_reference(settings.dummy_asset, "StaticMesh"):
        column.label(text="Not a full name like StaticMesh'Package.Group.Name'", icon='ERROR')


def _draw_not_exported(layout, settings):
    column = layout.column()
    column.use_property_split = False
    column.label(text="Asset:")
    column.prop(settings, "dummy_asset", text="")
    column.label(text="Can't be exported yet", icon='INFO')


def _draw_camera(layout, settings):
    layout.prop(settings, "camera_actor")


def _draw_blocking_volume(layout, settings):
    layout.prop(settings, "blocking_channel")


def _draw_dynamic_trigger_volume(layout, settings):
    layout.prop(settings, "trigger_enabled")


def _draw_force_volume(layout, settings):
    layout.prop(settings, "force_direction")
    if settings.force_direction == 'EFD_Custom':
        layout.prop(settings, "custom_force_direction")
    layout.prop(settings, "constant_force_mode")
    layout.prop(settings, "constant_force")
    layout.prop(settings, "enter_force_mode")
    layout.prop(settings, "enter_force")


def _draw_gravity_volume(layout, settings):
    layout.prop(settings, "gravity_z")


def _draw_post_process_volume(layout, settings):
    layout.prop(settings, "look_enabled")
    layout.prop(settings, "look_priority")
    layout.prop(settings, "look_override_chain")
    layout.prop(settings, "look_duration")
    for name, _, label, *_ in LOOKS:
        row = layout.row(heading=label)
        row.prop(settings, "use_" + name, text="")
        value = row.row()
        value.active = getattr(settings, "use_" + name)
        value.prop(settings, name, text="")


def _draw_dropshot_tile(layout, settings):
    _draw_team(layout, settings, "tile_owner", "tile_team")
    layout.prop(settings, "tile_max_damage")
    layout.prop(settings, "tile_car_collision")
    tile_neighbors.draw_list(layout, settings)


def _draw_actor(layout, settings):
    layout.prop(settings, "actor_type")


def _draw_hidden(layout, settings):
    layout.prop(settings, "hidden_game")


def _draw_shadows(layout, settings):
    obj = settings.id_data
    # Blender's lights have a setting for this. It's the same one as in the Data tab
    owner, name = (obj.data, "use_shadow") if obj.type == 'LIGHT' else (settings, "cast_shadows")
    layout.prop(owner, name, text="Cast Shadows")
    column = layout.column()
    column.active = getattr(owner, name)
    column.prop(settings, "cast_static_shadows")
    column.prop(settings, "cast_dynamic_shadows")
    column.prop(settings, "shadow_filter_quality")
    column.prop(settings, "mod_shadow_color")


def _draw_lighting_channels(layout, settings, prop="lighting_channels"):
    column = layout.column(align=True)
    for i, name in enumerate(LIGHTING_CHANNELS):
        column.prop(settings, prop, index=i, text=name)


def _draw_mesh_shadows(layout, settings):
    cast_shadow, precomputed, _ = lighting_names(settings)
    layout.prop(settings, cast_shadow)
    column = layout.column()
    column.active = getattr(settings, cast_shadow)
    column.prop(settings, "cast_dynamic_shadow")
    column.prop(settings, "cast_static_shadow")
    column.prop(settings, "self_shadow_only")
    layout.prop(settings, precomputed)


def _draw_mesh_lighting_channels(layout, settings):
    _draw_lighting_channels(layout, settings, lighting_names(settings)[2])


def _draw_physical_material(layout, settings):
    physical_materials.draw(layout, settings)


def _draw_collisions(layout, settings):
    layout.prop(settings, "rb_channel")
    layout.prop(settings, "block_rigid_body")
    layout.prop(settings, "disable_all_rigid_body")


def _draw_interp_collisions(layout, settings):
    layout.prop(settings, "generate_kactor")
    if not settings.generate_kactor:
        return
    layout.prop(settings, "kactor_collision")
    if settings.kactor_collision == 'UCX' and not has_shapes(settings.id_data):
        layout.label(text=f"No {PREFIX}{settings.id_data.name}, uses Auto", icon='INFO')


def _draw_interp_physical_material(layout, settings):
    layout.active = settings.generate_kactor
    _draw_physical_material(layout, settings)


def _draw_rendering(layout, settings):
    layout.prop(settings, "show_ball_indicator")
    _draw_hidden(layout, settings)


# (title, draw function) of each section
_MESH_LIGHTING = [("Shadows", _draw_mesh_shadows), ("Lighting Channels", _draw_mesh_lighting_channels)]
_MESH_SECTIONS = {
    'StaticMeshActor': [("Collisions", _draw_collisions), ("Physical Material", _draw_physical_material),
                        ("Rendering", _draw_rendering), *_MESH_LIGHTING],
    'InterpActor': [("Collisions", _draw_interp_collisions), ("Physical Material", _draw_interp_physical_material),
                    ("Rendering", _draw_hidden), *_MESH_LIGHTING],
    'CarDemoActor_TA': [("Rendering", _draw_hidden), *_MESH_LIGHTING]}
_LIGHT_SECTIONS = [("Shadows", _draw_shadows), ("Lighting Channels", _draw_lighting_channels)]
_MARKER_SECTIONS = {
    PLAYER_SPAWN: [("Player Spawn", _draw_player_spawn)],
    PYLON: [("Pylon", _draw_pylon)],
    GOAL: [("Goal", _draw_goal)],
    BOOST_PAD: [("Boost Pad", _draw_boost_pad)],
    BOOST_PILL: [("Boost Pill", _draw_boost_pill)],
    SWAG_LIGHT: [("SwagLight", _draw_swag_light), *_LIGHT_SECTIONS],
    CUBE_CAPTURE: [("SceneCaptureCubeMapActor", _draw_cube_capture)],
    FOG: [("Fog", _draw_fog)],
    PARTICLE_SYSTEM: [("Particle System", _draw_particle_system)],
    SKELETAL_MESH: [("Skeletal Mesh", _draw_not_exported)],
    SOUND: [("Sound", _draw_not_exported)],
    BLOCKING_VOLUME: [("Blocking Volume", _draw_blocking_volume), ("Physical Material", _draw_physical_material)],
    DYNAMIC_TRIGGER_VOLUME: [("Dynamic Trigger Volume", _draw_dynamic_trigger_volume)],
    FORCE_VOLUME: [("Force Volume", _draw_force_volume)],
    GRAVITY_VOLUME: [("Gravity Volume", _draw_gravity_volume)],
    POST_PROCESS_VOLUME: [("Post Process Volume", _draw_post_process_volume)],
    DROPSHOT_TILE: [("Actor", _draw_actor), ("Dropshot Tile", _draw_dropshot_tile), ("Rendering", _draw_rendering),
                    *_MESH_LIGHTING]}


def _sections(obj):
    """The sections that apply to the object."""
    marker = obj.get(TYPE_KEY)
    if marker == GAME_MESH:
        return [("In-Game Mesh", _draw_game_mesh), ("Actor", _draw_actor), *_MESH_SECTIONS.get(obj.rlmm.actor_type, [])]
    if marker:
        return _MARKER_SECTIONS.get(marker, [])
    if obj.type == 'LIGHT':
        return _LIGHT_SECTIONS if obj.data.type in LIGHT_KINDS else []
    if obj.type == 'CAMERA':
        return [("Camera", _draw_camera)]
    return [("Actor", _draw_actor), *_MESH_SECTIONS.get(obj.rlmm.actor_type, [])] if obj.type in MESH_TYPES else []


class RLMM_PT_object(bpy.types.Panel):
    bl_label = "RLMM Toolkit"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "object"
    bl_order = 10000                    # at the bottom: Blender's own go up to 1000, for Custom Properties

    @classmethod
    def poll(cls, context):
        return context.object is not None and bool(_sections(context.object))

    def draw_header(self, context):
        self.layout.label(text="", icon_value=icons.logo())

    def draw(self, context):
        for title, draw in _sections(context.object):
            header, body = self.layout.panel("rlmm_" + title.lower().replace(" ", "_"))
            header.label(text=title)
            if body:
                body.use_property_split = True
                body.use_property_decorate = False              # these can't be animated
                draw(body, context.object.rlmm)


def register():
    bpy.utils.register_class(RLMM_PT_object)


def unregister():
    bpy.utils.unregister_class(RLMM_PT_object)
