# SPDX-License-Identifier: GPL-3.0-or-later
"""Add > Rocket League

Meshes come from assets/rlmm_assets.blend. To add one, open that file in Blender, model it as an
object with the name it should have here, and save. Its scale is applied, its location and rotation
are ignored. Then add an operator and a menu entry below.
"""
import itertools
from pathlib import Path

import bpy
from bpy_extras.object_utils import AddObjectHelper, object_data_add
from mathutils import Matrix

from . import icons

ASSET_LIBRARY = Path(__file__).parent / "assets" / "rlmm_assets.blend"

TYPE_KEY = "rlmm_type"          # the custom property that says what an object is, whatever it's renamed to
PLAYER_SPAWN = "PLAYER_SPAWN"
PYLON = "PYLON"
GOAL = "GOAL"
POINT_IN_SPACE = "POINT_IN_SPACE"
BOOST_PAD = "BOOST_PAD"
BOOST_PILL = "BOOST_PILL"

# The goals of a standard map: wider and deeper than what you see, and reaching below the floor, because
# a ball has to be completely inside to count. The origin is on the ground, in the middle of the opening.
GOAL_BOX = (-10.15, 0.0, -2.26), (10.15, 11.22, 7.06)
GOAL_POINT = 0.0, 0.05, 3.2     # where its Point In Space goes


def _asset_mesh(asset):
    """The mesh of the library's object called `asset`, copied in the first time it's needed."""
    name = "RLMM_" + asset.replace(" ", "")
    mesh = bpy.data.meshes.get(name)
    if mesh is None:
        with bpy.data.libraries.load(str(ASSET_LIBRARY), link=False) as (_, wanted):
            wanted.objects = [asset]
        obj = wanted.objects[0]
        mesh = obj.data
        mesh.name = name
        mesh.transform(Matrix.Diagonal((*obj.scale, 1.0)))
        mesh.use_fake_user = False      # so it goes away with the last object that uses it
        bpy.data.objects.remove(obj)
    return mesh


def _goal_mesh():
    name = "RLMM_Goal"
    mesh = bpy.data.meshes.get(name)
    if mesh is None:
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(x, y, z) for x, y, z in itertools.product(*zip(*GOAL_BOX))], [], [
            (0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    return mesh


def _mark(obj, marker_type, wireframe):
    obj[TYPE_KEY] = marker_type
    if wireframe:
        obj.display_type = 'WIRE'
        obj.show_all_edges = True
        obj.hide_render = True


class _AddMarker(AddObjectHelper):
    """Adds a stand-in for something the exporter turns into a game object."""
    bl_options = {'REGISTER', 'UNDO'}
    marker_type = ""
    wireframe = True

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def mesh(self):
        return _asset_mesh(self.bl_label)

    def execute(self, context):
        obj = object_data_add(context, self.mesh(), operator=self, name=self.bl_label)
        _mark(obj, self.marker_type, self.wireframe)
        self.finish(obj)
        return {'FINISHED'}

    def finish(self, obj):
        """Whatever else a new object of this kind needs."""


class RLMM_OT_add_player_spawn(_AddMarker, bpy.types.Operator):
    """Add a point where players spawn"""
    bl_idname = "rlmm.add_player_spawn"
    bl_label = "Player Spawn"
    marker_type = PLAYER_SPAWN


class RLMM_OT_add_pylon(_AddMarker, bpy.types.Operator):
    """Add the pylon, which marks the center of the field. Every map needs one"""
    bl_idname = "rlmm.add_pylon"
    bl_label = "Pylon"
    marker_type = PYLON


class RLMM_OT_add_goal(_AddMarker, bpy.types.Operator):
    """Add a goal, with a Point In Space in its opening. The opening is the side with the origin, which faces -Y"""
    bl_idname = "rlmm.add_goal"
    bl_label = "Goal"
    marker_type = GOAL

    def mesh(self):
        return _goal_mesh()

    def finish(self, obj):
        point = bpy.data.objects.new("Point In Space", _asset_mesh("Point In Space"))
        _mark(point, POINT_IN_SPACE, True)
        point.show_axis = True
        point.parent = obj
        point.location = GOAL_POINT
        for collection in obj.users_collection:
            collection.objects.link(point)
        obj.rlmm.goal_orientation = obj.rlmm.goal_direction = point


class RLMM_OT_add_point_in_space(_AddMarker, bpy.types.Operator):
    """Add a point that other objects can refer to, such as goals. It looks towards its own -Y"""
    bl_idname = "rlmm.add_point_in_space"
    bl_label = "Point In Space"
    marker_type = POINT_IN_SPACE

    def finish(self, obj):
        obj.show_axis = True            # the mesh looks the same from all sides, but its direction counts


class RLMM_OT_add_boost_pad(_AddMarker, bpy.types.Operator):
    """Add a small boost pad"""
    bl_idname = "rlmm.add_boost_pad"
    bl_label = "Boost Pad"
    marker_type = BOOST_PAD
    wireframe = False


class RLMM_OT_add_boost_pill(_AddMarker, bpy.types.Operator):
    """Add a big boost, which fills the tank"""
    bl_idname = "rlmm.add_boost_pill"
    bl_label = "Boost Pill"
    marker_type = BOOST_PILL
    wireframe = False


class RLMM_MT_add(bpy.types.Menu):
    bl_idname = "RLMM_MT_add"
    bl_label = "Rocket League"

    def draw(self, context):
        self.layout.operator(RLMM_OT_add_player_spawn.bl_idname, icon='USER')
        self.layout.operator(RLMM_OT_add_pylon.bl_idname, icon='EMPTY_AXIS')
        self.layout.operator(RLMM_OT_add_goal.bl_idname, icon='CUBE')
        self.layout.operator(RLMM_OT_add_point_in_space.bl_idname, icon='EMPTY_ARROWS')
        self.layout.operator(RLMM_OT_add_boost_pad.bl_idname, icon='MESH_CYLINDER')
        self.layout.operator(RLMM_OT_add_boost_pill.bl_idname, icon='MESH_CAPSULE')


def _draw_menu(self, context):
    self.layout.separator()
    self.layout.menu(RLMM_MT_add.bl_idname, icon_value=icons.logo())


_classes = (RLMM_OT_add_player_spawn, RLMM_OT_add_pylon, RLMM_OT_add_goal, RLMM_OT_add_point_in_space,
            RLMM_OT_add_boost_pad, RLMM_OT_add_boost_pill, RLMM_MT_add)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_add.append(_draw_menu)


def unregister():
    bpy.types.VIEW3D_MT_add.remove(_draw_menu)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
