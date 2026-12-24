# SPDX-License-Identifier: GPL-3.0-or-later
"""Archetypes: objects that are stored in the map's package but not placed in the level. Kismet refers to them.

What is in the collection "Archetypes" is exported like that. scene.rlmm.archetypes lists those that are more than a
mesh, for now only balls. Each has an object in the collection for its looks. Kismet refers to all of them by object.
"""
import re

import bmesh
import bpy

COLLECTION = "Archetypes"
BALL_RADIUS = 0.9275                    # of the game's own ball
# The game's balls that one can be based on: (Ball_TA in its packages, label, tooltip)
BASE_BALLS = [
    ("gameinfo_basketball_SF.Archetypes.Ball.Ball_BasketBall", "Hoops", "The ball of Hoops"),
    ("gameinfo_soccar_SF.Archetypes.Ball.Ball_Default", "Soccar", "The standard ball"),
    ("gameinfo_hockey_SF.Archetypes.Ball.Ball_Puck", "Puck", "The puck of Snow Day"),
    ("gameinfo_football_SF.Archetypes.Ball.Ball_Football", "Football", "The ball of Gridiron"),
    ("mutators_balls_SF.Archetypes.Ball.Ball_Beachball", "Beach Ball", "The Beach Ball mutator"),
    ("mutators_balls_SF.Archetypes.Ball.CubeBall", "Cube", "The Cube mutator")]


def _folders(scene):
    """The scene's collections for archetypes. Normally one, but Blender numbers them if several scenes have one."""
    return [collection for collection in scene.collection.children_recursive
            if re.fullmatch(COLLECTION + r"(\.\d+)?", collection.name)]


def objects_in(scene):
    """All objects that are in the package instead of the level, in the order of their names."""
    found = {obj for folder in _folders(scene) for obj in folder.all_objects}
    found |= {archetype.object for archetype in scene.rlmm.archetypes if archetype.object}
    return sorted(found, key=lambda obj: obj.name)


def move_in(scene, obj):
    """Put an object into the collection for archetypes, which is made if there is none."""
    folders = _folders(scene)
    if any(obj.name in folder.all_objects for folder in folders):
        return
    if not folders:
        folders = [bpy.data.collections.new(COLLECTION)]
        scene.collection.children.link(folders[0])
    for collection in obj.users_collection:
        collection.objects.unlink(obj)
    folders[0].objects.link(obj)


def _ball_mesh(name):
    shape, mesh = bmesh.new(), bpy.data.meshes.new(name)
    shape.loops.layers.uv.new("UVMap")
    bmesh.ops.create_uvsphere(shape, u_segments=32, v_segments=16, radius=BALL_RADIUS, calc_uvs=True)
    for face in shape.faces:
        face.smooth = True
    shape.to_mesh(mesh)
    shape.free()
    return mesh


class RLMM_OT_add_custom_ball(bpy.types.Operator):
    """Add an archetype for a ball of your own, with a sphere to edit or replace in the collection Archetypes. What is
    in there becomes part of the package, but not of the level"""
    bl_idname = "rlmm.add_custom_ball"
    bl_label = "Add Custom Ball"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        settings = context.scene.rlmm
        names = {archetype.name.lower() for archetype in settings.archetypes}
        # The name that the ball has in the Kismet Library's AddCustomGameBall
        name = next(name for i in range(len(names) + 1) if (name := f"MyBall{i + 1 if i else ''}").lower() not in names)
        ball = bpy.data.objects.new(name, _ball_mesh(name))
        move_in(context.scene, ball)
        ball.location = context.scene.cursor.location
        for obj in context.selected_objects:
            obj.select_set(False)
        if ball.name in context.view_layer.objects:             # not if the collection is excluded
            ball.select_set(True)
            context.view_layer.objects.active = ball
        archetype = settings.archetypes.add()
        archetype.name, archetype.object = name, ball
        settings.archetype_index = len(settings.archetypes) - 1
        return {'FINISHED'}


class RLMM_OT_archetype_remove(bpy.types.Operator):
    """Remove the selected archetype from the list. Its object stays in the collection Archetypes"""
    bl_idname = "rlmm.archetype_remove"
    bl_label = "Remove Archetype"
    bl_options = {'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        settings = context.scene.rlmm
        return settings.archetype_index < len(settings.archetypes)

    def execute(self, context):
        settings = context.scene.rlmm
        settings.archetypes.remove(settings.archetype_index)
        settings.archetype_index = max(min(settings.archetype_index, len(settings.archetypes) - 1), 0)
        return {'FINISHED'}


_classes = (RLMM_OT_add_custom_ball, RLMM_OT_archetype_remove)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
