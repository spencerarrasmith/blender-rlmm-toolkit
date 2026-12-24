# SPDX-License-Identifier: GPL-3.0-or-later
"""The "RLMM Toolkit" panel in the Properties editor's Object tab. What it shows depends on the object."""
import bpy

from . import icons
from .add_objects import BOOST_PAD, BOOST_PILL, GOAL, PLAYER_SPAWN, PYLON, SWAG_LIGHT, TYPE_KEY

MESH_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}      # everything that's exported as a mesh


def _draw_player_spawn(layout, settings):
    layout.prop(settings, "team_index")
    layout.prop(settings, "primary_start")


def _draw_pylon(layout, settings):
    layout.prop(settings, "field_size")
    layout.prop(settings, "field_extent")


def _draw_goal(layout, settings):
    layout.prop(settings, "goal_orientation")
    layout.prop(settings, "goal_direction")
    layout.prop(settings, "team_num")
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


def _draw_physical_material(layout, settings):
    layout.prop(settings, "sticky_wheels")


def _draw_collisions(layout, settings):
    layout.prop(settings, "rb_channel")
    layout.prop(settings, "block_rigid_body")
    layout.prop(settings, "disable_all_rigid_body")


def _draw_rendering(layout, settings):
    layout.prop(settings, "show_ball_indicator")


_MARKER_SECTIONS = {
    PLAYER_SPAWN: ("Player Spawn", _draw_player_spawn),
    PYLON: ("Pylon", _draw_pylon),
    GOAL: ("Goal", _draw_goal),
    BOOST_PAD: ("Boost Pad", _draw_boost_pad),
    BOOST_PILL: ("Boost Pill", _draw_boost_pill),
    SWAG_LIGHT: ("SwagLight", _draw_swag_light)}


def _sections(obj):
    """(title, draw function) of each section that applies to the object."""
    marker = obj.get(TYPE_KEY)
    if marker:
        return [_MARKER_SECTIONS[marker]] if marker in _MARKER_SECTIONS else []
    if obj.type in MESH_TYPES:
        return [("Physical Material", _draw_physical_material), ("Collisions", _draw_collisions),
                ("Rendering", _draw_rendering)]
    return []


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
