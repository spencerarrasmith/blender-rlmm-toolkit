# SPDX-License-Identifier: GPL-3.0-or-later
"""Outlines for comparison in the 3D view, which aren't objects: they can't be selected and don't get exported.

Their shapes come from assets/rlmm_assets.blend. To add one, model it there as an object, add its name to OUTLINES
here and a checkbox with the same name to RLMM_Preferences."""
import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

from .. import __package__ as base_package
from ..objects.add import ASSET_LIBRARY

OUTLINES = {"max_multiplayer_size": "Max Size", "soccar_field": "Soccar Floor"}        # setting: object

_LINE_WIDTH = 1.0

_drawing = None
_lines = {}                             # setting: the two ends of each line, one after the other


def _load():
    """Read the outlines, in temporary data so that nothing ends up in the user's file."""
    with bpy.data.temp_data() as data:
        with data.libraries.load(str(ASSET_LIBRARY), link=False) as (_, wanted):
            wanted.objects = list(OUTLINES.values())
        for setting, obj in zip(OUTLINES, wanted.objects):
            mesh = obj.data
            corners = np.empty(len(mesh.vertices) * 3, np.float32)
            mesh.vertices.foreach_get("co", corners)
            edges = np.empty(len(mesh.edges) * 2, np.int32)
            mesh.edges.foreach_get("vertices", edges)
            place = np.array(obj.matrix_basis, np.float32)
            _lines[setting] = (corners.reshape(-1, 3) @ place[:3, :3].T + place[:3, 3])[edges]
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _endless(projection):
    """The same projection, but everything is as far away as possible instead of cut off at the clipping distance."""
    projection = projection.copy()
    projection[2] = projection[3]
    projection[2][3] -= 1e-6
    return projection


def _draw():
    context = bpy.context
    preferences = context.preferences.addons[base_package].preferences
    shown = [setting for setting in OUTLINES if getattr(preferences, setting)]
    if not shown or not context.space_data.overlay.show_overlays:
        return
    if not _lines:                      # files can't be read while drawing
        if not bpy.app.timers.is_registered(_load):
            bpy.app.timers.register(_load)
        return
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", _LINE_WIDTH * context.preferences.system.ui_scale)
    shader.uniform_float("color", (*context.preferences.themes[0].view_3d.wire[:3], 1.0))         # like wireframes
    batch = batch_for_shader(shader, 'LINES', {"pos": np.concatenate([_lines[setting] for setting in shown])})
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('LESS_EQUAL')
    with gpu.matrix.push_pop_projection():          # first what has nothing behind it, however far away
        gpu.matrix.load_projection_matrix(_endless(context.region_data.window_matrix))
        batch.draw(shader)
    batch.draw(shader)
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('NONE')


def draw_settings(layout, context):
    """The checkboxes for all overlays of the add-on."""
    preferences = context.preferences.addons[base_package].preferences
    for setting in ("team_sides", *OUTLINES):
        layout.prop(preferences, setting)


def _draw_popover(self, context):
    draw_settings(self.layout, context)


def register():
    global _drawing
    _drawing = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
    bpy.types.VIEW3D_PT_overlay_guides.append(_draw_popover)


def unregister():
    if bpy.app.timers.is_registered(_load):
        bpy.app.timers.unregister(_load)
    bpy.types.VIEW3D_PT_overlay_guides.remove(_draw_popover)
    bpy.types.SpaceView3D.draw_handler_remove(_drawing, 'WINDOW')
    _lines.clear()
