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

from . import icons, materials

ASSET_LIBRARY = Path(__file__).parent / "assets" / "rlmm_assets.blend"

TYPE_KEY = "rlmm_type"          # the custom property that says what an object is, whatever it's renamed to
PLAYER_SPAWN = "PLAYER_SPAWN"
PYLON = "PYLON"
GOAL = "GOAL"
POINT_IN_SPACE = "POINT_IN_SPACE"
BOOST_PAD = "BOOST_PAD"
BOOST_PILL = "BOOST_PILL"
SWAG_LIGHT = "SWAG_LIGHT"


# What the boosts' meshes look like in the game, as UDK writes it
BOOST_MATERIALS = {
    BOOST_PAD: "MaterialInstanceConstant'HoopsStadium_P.pickup_boost.Materials.BoostPad_Small_MIC'",
    BOOST_PILL: "MaterialInstanceConstant'HoopsStadium_P.pickup_boost.Materials.BoostPad_Large_MIC'"}


def _asset_mesh(asset, game_material=None):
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
        if game_material:
            materials.use_game_material(mesh, game_material)
    return mesh


def _goal_mesh():
    """The same as Blender's own cube: 2 m, with the origin in the center."""
    name = "RLMM_GoalCube"
    mesh = bpy.data.meshes.get(name)
    if mesh is None:
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(list(itertools.product((-1, 1), repeat=3)), [], [
            (0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    return mesh


def _swag_light_mesh():
    """An arrow for each of the six directions."""
    name = "RLMM_SwagLight"
    mesh = bpy.data.meshes.get(name)
    if mesh is None:
        vertices, edges = [], []
        for axis, sign in itertools.product(range(3), (-1, 1)):
            first = len(vertices)
            for along, side, turned in ((0.15, 0, 0), (0.6, 0, 0), (0.45, 0.08, 0), (0.45, -0.08, 0), (0.45, 0, 0.08),
                                        (0.45, 0, -0.08)):
                point = [0.0, 0.0, 0.0]
                point[axis], point[axis - 1], point[axis - 2] = sign * along, side, turned
                vertices.append(point)
            edges += [(first + a, first + b) for a, b in ((0, 1), (1, 2), (1, 3), (1, 4), (1, 5))]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, edges, [])
    return mesh


def _attach_to_front(point, goal):
    """Make the point follow the goal, in the middle of its front, without taking on its size."""
    constraint = point.constraints.new('CHILD_OF')
    constraint.target = goal
    constraint.use_scale_x = constraint.use_scale_y = constraint.use_scale_z = False
    constraint.set_inverse_pending = False      # or Blender cancels out where the goal is right now
    # Without the scale, the point would also keep its distance when the goal gets bigger. This is in the
    # delta location, so the normal one is still free to move the point.
    driver = point.driver_add("delta_location", 1).driver
    variable = driver.variables.new()
    variable.name, variable.type = "size", 'TRANSFORMS'
    target = variable.targets[0]
    target.id, target.transform_type, target.transform_space = goal, 'SCALE_Y', 'WORLD_SPACE'
    driver.expression = "-size"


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
        return _asset_mesh(self.bl_label, BOOST_MATERIALS.get(self.marker_type))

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
    """Add a goal, with a Point In Space on its front. The front is where the ball comes in, and faces -Y"""
    bl_idname = "rlmm.add_goal"
    bl_label = "Goal"
    marker_type = GOAL

    def mesh(self):
        return _goal_mesh()

    def finish(self, obj):
        point = bpy.data.objects.new("Point In Space", _asset_mesh("Point In Space"))
        _mark(point, POINT_IN_SPACE, True)
        point.show_axis = True
        _attach_to_front(point, obj)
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


class RLMM_OT_add_swag_light(_AddMarker, bpy.types.Operator):
    """Add six suns that light everything from all sides. Only the one from above casts shadows"""
    bl_idname = "rlmm.add_swag_light"
    bl_label = "SwagLight"
    marker_type = SWAG_LIGHT

    def mesh(self):
        return _swag_light_mesh()


class RLMM_MT_add(bpy.types.Menu):
    bl_idname = "RLMM_MT_add"
    bl_label = "Rocket League"

    def draw(self, context):
        self.layout.operator(RLMM_OT_add_player_spawn.bl_idname, icon='USER')
        self.layout.operator(RLMM_OT_add_pylon.bl_idname, icon='EMPTY_AXIS')
        self.layout.operator(RLMM_OT_add_goal.bl_idname, icon='CUBE')
        self.layout.operator(RLMM_OT_add_point_in_space.bl_idname, icon='EMPTY_ARROWS')
        self.layout.separator()
        self.layout.operator(RLMM_OT_add_boost_pad.bl_idname, icon='MESH_CYLINDER')
        self.layout.operator(RLMM_OT_add_boost_pill.bl_idname, icon='MESH_CAPSULE')
        self.layout.separator()
        _draw_swag_light(self, context)


def _draw_swag_light(self, context):
    self.layout.operator(RLMM_OT_add_swag_light.bl_idname, icon_value=icons.logo())


def _draw_menu(self, context):
    self.layout.separator()
    self.layout.menu(RLMM_MT_add.bl_idname, icon_value=icons.logo())


_classes = (RLMM_OT_add_player_spawn, RLMM_OT_add_pylon, RLMM_OT_add_goal, RLMM_OT_add_point_in_space,
            RLMM_OT_add_boost_pad, RLMM_OT_add_boost_pill,
            RLMM_OT_add_swag_light, RLMM_MT_add)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_add.append(_draw_menu)
    bpy.types.VIEW3D_MT_light_add.append(_draw_swag_light)


def unregister():
    bpy.types.VIEW3D_MT_light_add.remove(_draw_swag_light)
    bpy.types.VIEW3D_MT_add.remove(_draw_menu)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
