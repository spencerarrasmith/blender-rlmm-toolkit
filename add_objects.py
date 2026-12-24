# SPDX-License-Identifier: GPL-3.0-or-later
"""Add > RLMM Toolkit

Meshes come from assets/rlmm_assets.blend. To add one, open that file in Blender, model it as an
object with the name it should have here, and save. Its scale is applied, its location and rotation
are ignored. Then add an operator and a menu entry below.
"""
import itertools
import math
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
PATH_NODE = "PATH_NODE"
BOOST_PAD = "BOOST_PAD"
BOOST_PILL = "BOOST_PILL"
SWAG_LIGHT = "SWAG_LIGHT"
CUBE_CAPTURE = "CUBE_CAPTURE"
BLOCKING_VOLUME = "BLOCKING_VOLUME"
DYNAMIC_TRIGGER_VOLUME = "DYNAMIC_TRIGGER_VOLUME"
FORCE_VOLUME = "FORCE_VOLUME"
GRAVITY_VOLUME = "GRAVITY_VOLUME"
POST_PROCESS_VOLUME = "POST_PROCESS_VOLUME"
TRIGGER_VOLUME = "TRIGGER_VOLUME"
DROPSHOT_TILE = "DROPSHOT_TILE"

TILE_WIDTH = 7.68               # of a Dropshot tile, from side to side. Its neighbors are this far away


# What the boosts' meshes look like in the game, as UDK writes it
BOOST_MATERIALS = {
    BOOST_PAD: "MaterialInstanceConstant'HoopsStadium_P.pickup_boost.Materials.BoostPad_Small_MIC'",
    BOOST_PILL: "MaterialInstanceConstant'HoopsStadium_P.pickup_boost.Materials.BoostPad_Large_MIC'"}
TILE_MATERIAL = "MaterialInstanceConstant'ShatterShot_VFX.breakout_fx.tile.Materials.TileBreak_INST'"


def _asset_mesh(asset, dummy_asset=None):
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
        if dummy_asset:
            materials.use_dummy(mesh, dummy_asset)
    return mesh


def _shared_mesh(name, make):
    """The mesh called `name`. `make` returns its vertices, edges and faces the first time it's needed."""
    mesh = bpy.data.meshes.get(name)
    if mesh is None:
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(*make())
    return mesh


def _cube():
    """The same as Blender's own cube: 2 m, with the origin in the center."""
    return list(itertools.product((-1, 1), repeat=3)), [], [
        (0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]


def _arrow(axis, sign, start, end, first=0):
    """The vertices and edges of an arrow from the origin. `first`: how many vertices there are already."""
    head, side = (end - start) / 3, 0.18 * (end - start)
    vertices = []
    for along, across, turned in ((start, 0, 0), (end, 0, 0), (end - head, side, 0), (end - head, -side, 0),
                                  (end - head, 0, side), (end - head, 0, -side)):
        point = [0.0, 0.0, 0.0]
        point[axis], point[axis - 1], point[axis - 2] = sign * along, across, turned
        vertices.append(point)
    return vertices, [(first + a, first + b) for a, b in ((0, 1), (1, 2), (1, 3), (1, 4), (1, 5))]


def _box_mesh():
    return _shared_mesh("RLMM_GoalCube", _cube)


def _force_mesh():
    """A box with an arrow in it, towards +X."""
    def make():
        vertices, _, faces = _cube()
        more, edges = _arrow(0, 1, -0.6, 0.6, len(vertices))
        return vertices + more, edges, faces
    return _shared_mesh("RLMM_ForceVolume", make)


def _swag_light_mesh():
    """An arrow for each of the six directions."""
    def make():
        vertices, edges = [], []
        for axis, sign in itertools.product(range(3), (-1, 1)):
            more, joined = _arrow(axis, sign, 0.15, 0.6, len(vertices))
            vertices += more
            edges += joined
        return vertices, edges, []
    return _shared_mesh("RLMM_SwagLight", make)


def _cube_capture_mesh():
    """A ball of three rings, because it looks in every direction."""
    def make():
        count, vertices, edges = 24, [], []
        for axis in range(3):
            first = len(vertices)
            for i in range(count):
                point = [0.0, 0.0, 0.0]
                point[axis - 1], point[axis - 2] = (0.5 * turn(math.tau * i / count) for turn in (math.cos, math.sin))
                vertices.append(point)
                edges.append((first + i, first + (i + 1) % count))
        return vertices, edges, []
    return _shared_mesh("RLMM_CubeCapture", make)


def _point_mesh():
    """The library's, with an arrow towards -Y, which is where it looks."""
    def make():
        body = _asset_mesh("Point In Space")
        vertices = [tuple(vertex.co) for vertex in body.vertices]
        size = max(abs(value) for vertex in vertices for value in vertex)
        arrow, edges = _arrow(1, -1, size, size + 1.0, len(vertices))
        result = vertices + arrow, edges, [tuple(polygon.vertices) for polygon in body.polygons]
        if not body.users:
            bpy.data.meshes.remove(body)
        return result
    return _shared_mesh("RLMM_PointInSpaceArrow", make)


def _path_node_mesh():
    """An octahedron with the same arrow as a Point In Space."""
    def make():
        size = 0.25
        tips = [tuple(sign * size * (axis == k) for k in range(3)) for axis in range(3) for sign in (1, -1)]
        arrow, edges = _arrow(1, -1, size, size + 1.0, len(tips))
        return tips + arrow, edges, [(y, x, z) if (x + y + z) % 2 else (x, y, z)
                                     for x in (0, 1) for y in (2, 3) for z in (4, 5)]
    return _shared_mesh("RLMM_PathNode", make)


def _tile_mesh():
    """A flat hexagon as big as the tiles of Dropshot, with two of its corners on the X axis.

    The game's material for tiles takes four UV maps and vertex colors: the texture, twice the middle of the piece
    that breaks off, and a random number for it. Here, each of the six triangles is such a piece."""
    name = "RLMM_DropshotTile"
    mesh = bpy.data.meshes.get(name)
    if mesh is None:
        radius = TILE_WIDTH / math.sqrt(3)
        corners = [(radius * math.cos(math.tau * i / 6), radius * math.sin(math.tau * i / 6), 0.0) for i in range(6)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0.0, 0.0, 0.0), *corners], [], [(0, i + 1, (i + 1) % 6 + 1) for i in range(6)])
        middle = radius * 100 / math.sqrt(3)
        for layer in range(4):
            uv = mesh.uv_layers.new(name=("Texture", "First Middle", "Middle", "Random")[layer]).uv
            for i in range(6):
                turn = math.tau * (i + 0.5) / 6
                for k in range(3):
                    uv[3 * i + k].vector = (
                        ((0.5, 0.0, 1.0)[k], (0.0, 0.43, 0.43)[k]),
                        (middle * math.cos(math.tau / 12), middle * math.sin(math.tau / 12)),
                        (middle * math.cos(turn), middle * math.sin(turn)), (-4.6, (i * 0.618) % 1.0))[layer]
        colors = mesh.color_attributes.new("Color", 'BYTE_COLOR', 'CORNER')
        for item in colors.data:
            item.color = (0.0, 1.0, 0.0, 1.0)
        materials.use_dummy(mesh, TILE_MATERIAL)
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
        return _box_mesh()

    def finish(self, obj):
        point = bpy.data.objects.new("Point In Space", _point_mesh())
        _mark(point, POINT_IN_SPACE, True)
        _attach_to_front(point, obj)
        for collection in obj.users_collection:
            collection.objects.link(point)
        obj.rlmm.goal_orientation = obj.rlmm.goal_direction = point


class RLMM_OT_add_point_in_space(_AddMarker, bpy.types.Operator):
    """Add a point that other objects can refer to, such as goals. It looks towards its own -Y"""
    bl_idname = "rlmm.add_point_in_space"
    bl_label = "Point In Space"
    marker_type = POINT_IN_SPACE

    def mesh(self):
        return _point_mesh()


class RLMM_OT_add_path_node(_AddMarker, bpy.types.Operator):
    """Add a Point In Space that Kismet can move while the map runs"""
    bl_idname = "rlmm.add_path_node"
    bl_label = "Dynamic PathNode"
    marker_type = PATH_NODE

    def mesh(self):
        return _path_node_mesh()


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


class RLMM_OT_add_cube_capture(_AddMarker, bpy.types.Operator):
    """Add a point that takes a picture of everything around it, for reflections on cars and shiny materials"""
    bl_idname = "rlmm.add_cube_capture"
    bl_label = "SceneCaptureCubeMapActor"
    marker_type = CUBE_CAPTURE

    def mesh(self):
        return _cube_capture_mesh()


class RLMM_OT_add_camera(AddObjectHelper, bpy.types.Operator):
    """Add a Blender camera that also becomes a CameraActor in the map, for Kismet to refer to"""
    bl_idname = "rlmm.add_camera"
    bl_label = "Camera"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        camera = bpy.data.cameras.new(self.bl_label)
        camera.angle = math.pi / 2                              # the game's own default
        obj = object_data_add(context, camera, operator=self, name=self.bl_label)
        obj.rotation_euler.x += math.pi / 2                     # looks ahead instead of down
        obj.rlmm.camera_actor = True
        return {'FINISHED'}


class _AddVolume(_AddMarker):
    def mesh(self):
        return _box_mesh()


class RLMM_OT_add_blocking_volume(_AddVolume, bpy.types.Operator):
    """Add an invisible box that things can't go through"""
    bl_idname = "rlmm.add_blocking_volume"
    bl_label = "Blocking Volume"
    marker_type = BLOCKING_VOLUME


class RLMM_OT_add_dynamic_trigger_volume(_AddVolume, bpy.types.Operator):
    """Add a trigger that Kismet can move"""
    bl_idname = "rlmm.add_dynamic_trigger_volume"
    bl_label = "Dynamic Trigger Volume"
    marker_type = DYNAMIC_TRIGGER_VOLUME


class RLMM_OT_add_force_volume(_AddVolume, bpy.types.Operator):
    """Add a box that pushes what's inside, normally towards its own +X"""
    bl_idname = "rlmm.add_force_volume"
    bl_label = "Force Volume"
    marker_type = FORCE_VOLUME

    def mesh(self):
        return _force_mesh()


class RLMM_OT_add_gravity_volume(_AddVolume, bpy.types.Operator):
    """Add a box with its own gravity"""
    bl_idname = "rlmm.add_gravity_volume"
    bl_label = "Gravity Volume"
    marker_type = GRAVITY_VOLUME


class RLMM_OT_add_post_process_volume(_AddVolume, bpy.types.Operator):
    """Add a box that changes the look of the picture while the camera is in it"""
    bl_idname = "rlmm.add_post_process_volume"
    bl_label = "Post Process Volume"
    marker_type = POST_PROCESS_VOLUME


class RLMM_OT_add_trigger_volume(_AddVolume, bpy.types.Operator):
    """Add a box that sets off a Touch event in Kismet"""
    bl_idname = "rlmm.add_trigger_volume"
    bl_label = "Trigger Volume"
    marker_type = TRIGGER_VOLUME


class RLMM_OT_add_dropshot_tile(_AddMarker, bpy.types.Operator):
    """Add a floor tile that breaks, as in Dropshot. Use linked duplicates or instances to make a floor"""
    bl_idname = "rlmm.add_dropshot_tile"
    bl_label = "Dropshot Tile"
    marker_type = DROPSHOT_TILE
    wireframe = False

    def mesh(self):
        return _tile_mesh()

    def finish(self, obj):
        obj.rotation_euler.z += math.pi / 2                     # so that rows of tiles go along X


class _AddActor(_AddMarker):
    """Adds a cube of its own, to be edited or replaced, that's exported as another kind of actor."""
    actor_type = ""

    def execute(self, context):
        mesh = bpy.data.meshes.new(self.bl_label)
        mesh.from_pydata(*_cube())
        obj = object_data_add(context, mesh, operator=self, name=self.bl_label)
        obj.rlmm.actor_type = self.actor_type
        return {'FINISHED'}


class RLMM_OT_add_interp_actor(_AddActor, bpy.types.Operator):
    """Add a mesh that Kismet and Matinee can move. For collision, turn on Generate KActor in its settings"""
    bl_idname = "rlmm.add_interp_actor"
    bl_label = "InterpActor"
    actor_type = 'InterpActor'


class RLMM_OT_add_car_demo_actor(_AddActor, bpy.types.Operator):
    """Add a mesh that demolishes the cars that touch it"""
    bl_idname = "rlmm.add_car_demo_actor"
    bl_label = "CarDemoActor"
    actor_type = 'CarDemoActor_TA'


def _menu(name, label, *entries):
    """A submenu. entries: (operator class, icon)"""
    def draw(self, context):
        for operator, icon in entries:
            self.layout.operator(operator.bl_idname, icon=icon)
    return type(name, (bpy.types.Menu,), {"bl_idname": name, "bl_label": label, "draw": draw})


_submenus = [
    (_menu("RLMM_MT_add_gameplay", "Gameplay", (RLMM_OT_add_player_spawn, 'USER'), (RLMM_OT_add_pylon, 'EMPTY_AXIS'),
           (RLMM_OT_add_boost_pad, 'MESH_CYLINDER'), (RLMM_OT_add_boost_pill, 'MESH_CAPSULE')), 'USER'),
    (_menu("RLMM_MT_add_logic", "Logic", (RLMM_OT_add_point_in_space, 'EMPTY_SINGLE_ARROW'),
           (RLMM_OT_add_path_node, 'DECORATE_KEYFRAME')), 'NODETREE'),
    (_menu("RLMM_MT_add_volume", "Volume", (RLMM_OT_add_goal, 'CUBE'), (RLMM_OT_add_blocking_volume, 'MOD_SOLIDIFY'),
           (RLMM_OT_add_dynamic_trigger_volume, 'ANIM'), (RLMM_OT_add_force_volume, 'FORCE_WIND'),
           (RLMM_OT_add_gravity_volume, 'FORCE_FORCE'), (RLMM_OT_add_post_process_volume, 'SHADERFX'),
           (RLMM_OT_add_trigger_volume, 'MOD_WIREFRAME')), 'CUBE'),
    (_menu("RLMM_MT_add_visual", "Visual", (RLMM_OT_add_swag_light, 'LIGHT_SUN'),
           (RLMM_OT_add_cube_capture, 'MATSPHERE'), (RLMM_OT_add_camera, 'CAMERA_DATA')), 'HIDE_OFF'),
    (_menu("RLMM_MT_add_actor", "Actor", (RLMM_OT_add_car_demo_actor, 'AUTO'), (RLMM_OT_add_interp_actor, 'ANIM'),
           (RLMM_OT_add_dropshot_tile, 'MESH_CIRCLE')), 'OBJECT_DATA')]


class RLMM_MT_add(bpy.types.Menu):
    bl_idname = "RLMM_MT_add"
    bl_label = "RLMM Toolkit"

    def draw(self, context):
        for menu, icon in _submenus:
            self.layout.menu(menu.bl_idname, icon=icon)


def _draw_menu(self, context):
    self.layout.separator()
    self.layout.menu(RLMM_MT_add.bl_idname, icon_value=icons.logo())


_classes = (RLMM_OT_add_player_spawn, RLMM_OT_add_pylon, RLMM_OT_add_goal, RLMM_OT_add_point_in_space,
            RLMM_OT_add_path_node,
            RLMM_OT_add_boost_pad, RLMM_OT_add_boost_pill, RLMM_OT_add_swag_light,
            RLMM_OT_add_cube_capture, RLMM_OT_add_camera,
            RLMM_OT_add_blocking_volume, RLMM_OT_add_dynamic_trigger_volume, RLMM_OT_add_force_volume,
            RLMM_OT_add_gravity_volume, RLMM_OT_add_post_process_volume, RLMM_OT_add_trigger_volume,
            RLMM_OT_add_interp_actor, RLMM_OT_add_car_demo_actor, RLMM_OT_add_dropshot_tile,
            *(menu for menu, _ in _submenus), RLMM_MT_add)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_add.append(_draw_menu)


def unregister():
    bpy.types.VIEW3D_MT_add.remove(_draw_menu)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
