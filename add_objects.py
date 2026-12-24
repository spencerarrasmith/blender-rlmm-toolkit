# SPDX-License-Identifier: GPL-3.0-or-later
"""Add > Rocket League

Meshes come from assets/rlmm_assets.blend. To add one, open that file in Blender, model the
object, name its mesh RLMM_<Something>, and save. Then add an operator and a menu entry here.
"""
from pathlib import Path

import bpy
from bpy_extras.object_utils import AddObjectHelper, object_data_add

ASSET_LIBRARY = Path(__file__).parent / "assets" / "rlmm_assets.blend"


def _asset_mesh(name):
    """The mesh called `name`, copied in from the asset library the first time it's needed."""
    mesh = bpy.data.meshes.get(name)
    if mesh is None:
        with bpy.data.libraries.load(str(ASSET_LIBRARY), link=False) as (_, wanted):
            wanted.meshes = [name]
        mesh = wanted.meshes[0]
        mesh.use_fake_user = False      # so it goes away with the last object that uses it
    return mesh


class RLMM_OT_add_player_spawn(bpy.types.Operator, AddObjectHelper):
    """Add a point where players spawn"""
    bl_idname = "rlmm.add_player_spawn"
    bl_label = "Player Spawn"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        obj = object_data_add(context, _asset_mesh("RLMM_PlayerSpawn"), operator=self, name="Player Spawn")
        obj.display_type = 'WIRE'
        obj.show_all_edges = True
        obj.hide_render = True          # a marker, not part of the scenery
        obj["rlmm_type"] = "PLAYER_SPAWN"   # how the exporter will find it, whatever it's renamed to
        return {'FINISHED'}


class RLMM_MT_add(bpy.types.Menu):
    bl_idname = "RLMM_MT_add"
    bl_label = "Rocket League"

    def draw(self, context):
        self.layout.operator(RLMM_OT_add_player_spawn.bl_idname, icon='USER')


def _draw_menu(self, context):
    self.layout.separator()
    self.layout.menu(RLMM_MT_add.bl_idname, icon='META_BALL')


_classes = (RLMM_OT_add_player_spawn, RLMM_MT_add)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_add.append(_draw_menu)


def unregister():
    bpy.types.VIEW3D_MT_add.remove(_draw_menu)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
