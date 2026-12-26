# SPDX-License-Identifier: GPL-3.0-or-later
"""The neighbors of Dropshot tiles: a list in the panel, and lines in the 3D view.

Solid lines go from each selected tile to its neighbors, and dashed ones on to theirs."""
import bpy
import gpu
import numpy as np
from bpy.props import IntProperty
from gpu_extras.batch import batch_for_shader

from ..objects import tiles

_LINE_WIDTH = 2.0
_DASHES = 9                 # on each dashed line

_drawing = None


class RLMM_OT_tile_neighbor_remove(bpy.types.Operator):
    """Remove neighbor"""
    bl_idname = "rlmm.tile_neighbor_remove"
    bl_label = "Remove Neighbor"
    bl_options = {'UNDO', 'INTERNAL'}

    index: IntProperty()

    def execute(self, context):
        context.object.rlmm.tile_neighbors.remove(self.index)
        return {'FINISHED'}


def draw_list(layout, settings):
    layout.row().prop(settings, "tile_neighbor_mode", expand=True)
    if settings.tile_neighbor_mode == 'AUTO':
        return
    if settings.tile_neighbors:
        column = layout.box().column(align=True)
        for i, item in enumerate(settings.tile_neighbors):
            row = column.row(align=True)
            row.alert = item.object is None or not item.object.visible_get()        # it won't be in the map
            row.label(text=item.object.name if item.object else "Missing", icon='MESH_CIRCLE')
            row.operator(RLMM_OT_tile_neighbor_remove.bl_idname, text="", icon='X', emboss=False).index = i
    layout.prop(settings, "tile_neighbor_to_add")


def lines(selected, neighbors):
    """(solid, dashed) lines for the selected tiles, each a set of pairs of tiles."""
    solid, dashed = set(), set()
    for tile in selected:
        first = neighbors.of(tile)
        solid |= {frozenset((tile, other)) for other in first}
        dashed |= {frozenset((other, further)) for other in first for further in neighbors.of(other)
                   if further != tile and further not in first}
    return solid, dashed - solid


def _ends(pairs):
    """An array of the two ends of each line."""
    return np.array([[tile.matrix_world.translation for tile in pair] for pair in pairs],
                    dtype=np.float32).reshape(-1, 2, 3)


def _dash(ends):
    """Splits each line into dashes, with one at both ends."""
    steps = np.arange(2 * _DASHES, dtype=np.float32).reshape(1, -1, 1) / (2 * _DASHES - 1)
    return (ends[:, :1] + (ends[:, 1:] - ends[:, :1]) * steps).reshape(-1, 2, 3)


def _draw():
    context = bpy.context
    overlay = context.space_data.overlay
    if not overlay.show_overlays or not overlay.show_relationship_lines:
        return
    selected = [obj for obj in context.selected_objects if tiles.is_tile(obj)]
    if not selected:
        return
    solid, dashed = lines(selected, tiles.Neighbors(context.view_layer))
    points = np.concatenate([_ends(solid), _dash(_ends(dashed))]).reshape(-1, 3)
    if not len(points):
        return
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", _LINE_WIDTH * context.preferences.system.ui_scale)
    # The color of Blender's lines for constraints
    shader.uniform_float("color", (*context.preferences.themes[0].user_interface.axis_z, 1.0))
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')                    # they'd be level with the tiles
    batch_for_shader(shader, 'LINES', {"pos": points}).draw(shader)
    gpu.state.blend_set('NONE')


def register():
    global _drawing
    bpy.utils.register_class(RLMM_OT_tile_neighbor_remove)
    _drawing = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')


def unregister():
    bpy.types.SpaceView3D.draw_handler_remove(_drawing, 'WINDOW')
    bpy.utils.unregister_class(RLMM_OT_tile_neighbor_remove)
