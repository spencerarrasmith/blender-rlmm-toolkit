# SPDX-License-Identifier: GPL-3.0-or-later
"""Tints the background of the 3D view: blue towards the blue team's side, orange towards the other.

Blender's own background can only follow the window, not the world."""
import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix

from .. import __package__ as base_package

_BLUE = (0.0, 0.45, 1.0)                # towards +Y, which is -Y in Rocket League
_ORANGE = (1.0, 0.6, 0.0)               # towards -Y
_STRENGTH = 0.05                        # of the tint, at most
_STEPS = 48                             # the view is divided into this many parts each way, with a color at each corner

_drawing = None

_across = np.linspace(-1.0, 1.0, _STEPS + 1)
_places = np.stack(np.meshgrid(_across, _across), axis=-1).reshape(-1, 2)               # -1 to 1 across the view
_corners = (np.arange(_STEPS)[:, None] * (_STEPS + 1) + np.arange(_STEPS)).reshape(-1, 1)
_triangles = (_corners + [0, 1, _STEPS + 2, 0, _STEPS + 2, _STEPS + 1]).reshape(-1, 3).astype(np.int32)


def sides(view, window, perspective):
    """For each of _places, a number from -1 to 1: how far it is towards -Y or +Y.

    view and window are the 4x4 matrices from the world to the view, and from there to the window."""
    to_world = np.linalg.inv(np.array(view, dtype=np.float64))
    near = np.column_stack([_places, np.full(len(_places), -1.0), np.ones(len(_places))])
    near = near @ np.linalg.inv(np.array(window, dtype=np.float64)).T
    near = near[:, :3] / near[:, 3:]
    if not perspective:                 # which side of the middle of the map it is, and where the view looks
        points = near * [1.0, 1.0, 0.0] @ to_world[:3, :3].T + to_world[:3, 3]
        ahead = -to_world[:3, 2]
        points -= (points @ ahead)[:, None] * ahead
        return np.clip(ahead[1] + points[:, 1] / np.abs(near[:, :2]).max(), -1.0, 1.0)
    rays = near @ to_world[:3, :3].T
    rays /= np.linalg.norm(rays, axis=1, keepdims=True)
    # Below the horizon, it's where the ray hits the ground that counts. That becomes its direction at the horizon
    eye, down = to_world[:3, 3], np.abs(rays[:, 2])
    ground = eye[:2] * down[:, None] + abs(eye[2]) * rays[:, :2]
    size = np.sqrt((ground ** 2).sum(axis=1) + (eye[2] * down) ** 2)
    return np.where(rays[:, 2] * eye[2] < 0, ground[:, 1] / np.maximum(size, 1e-9), rays[:, 1])


def _draw():
    context = bpy.context
    space, view = context.space_data, context.region_data
    shading = space.shading
    if not space.overlay.show_overlays or not context.preferences.addons[base_package].preferences.team_sides:
        return
    if shading.type == 'RENDERED' or shading.type == 'MATERIAL' and shading.use_scene_world:
        return                          # the background is the world there
    side = sides(view.view_matrix, view.window_matrix, view.is_perspective)
    colors = np.empty((len(side), 4), np.float32)
    colors[:, :3] = np.where(side[:, None] > 0, _BLUE, _ORANGE)
    colors[:, 3] = np.abs(side) * _STRENGTH
    shader = gpu.shader.from_builtin('SMOOTH_COLOR')
    points = np.column_stack([_places, np.ones(len(_places))]).astype(np.float32)       # as far away as possible
    batch = batch_for_shader(shader, 'TRIS', {"pos": points, "color": colors}, indices=_triangles)
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('LESS_EQUAL')              # so only where there's nothing else
    with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
        gpu.matrix.load_identity()
        gpu.matrix.load_projection_matrix(Matrix.Identity(4))
        batch.draw(shader)
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('NONE')


def _draw_setting(self, context):
    self.layout.prop(context.preferences.addons[base_package].preferences, "team_sides")


def register():
    global _drawing
    _drawing = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
    bpy.types.VIEW3D_PT_overlay_guides.append(_draw_setting)


def unregister():
    bpy.types.VIEW3D_PT_overlay_guides.remove(_draw_setting)
    bpy.types.SpaceView3D.draw_handler_remove(_drawing, 'WINDOW')
