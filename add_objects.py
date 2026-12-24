# SPDX-License-Identifier: GPL-3.0-or-later
"""Add > Rocket League

Meshes come from assets/rlmm_assets.blend. To add one, open that file in Blender, model it as an
object with the name it should have here, and save. Then add an operator and a menu entry below.
"""
from pathlib import Path

import bpy
from bpy_extras.object_utils import AddObjectHelper, object_data_add

from . import icons

ASSET_LIBRARY = Path(__file__).parent / "assets" / "rlmm_assets.blend"

TYPE_KEY = "rlmm_type"          # the custom property that says what an object is, whatever it's renamed to
PLAYER_SPAWN = "PLAYER_SPAWN"
PYLON = "PYLON"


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
        mesh.use_fake_user = False      # so it goes away with the last object that uses it
        bpy.data.objects.remove(obj)
    return mesh


class _AddMarker(AddObjectHelper):
    """Adds a wireframe stand-in for something the exporter turns into a game object."""
    bl_options = {'REGISTER', 'UNDO'}
    marker_type = ""

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        obj = object_data_add(context, _asset_mesh(self.bl_label), operator=self, name=self.bl_label)
        obj.display_type = 'WIRE'
        obj.show_all_edges = True
        obj.hide_render = True
        obj[TYPE_KEY] = self.marker_type
        return {'FINISHED'}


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


class RLMM_MT_add(bpy.types.Menu):
    bl_idname = "RLMM_MT_add"
    bl_label = "Rocket League"

    def draw(self, context):
        self.layout.operator(RLMM_OT_add_player_spawn.bl_idname, icon='USER')
        self.layout.operator(RLMM_OT_add_pylon.bl_idname, icon='EMPTY_AXIS')


def _draw_menu(self, context):
    self.layout.separator()
    self.layout.menu(RLMM_MT_add.bl_idname, icon_value=icons.logo())


_classes = (RLMM_OT_add_player_spawn, RLMM_OT_add_pylon, RLMM_MT_add)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_add.append(_draw_menu)


def unregister():
    bpy.types.VIEW3D_MT_add.remove(_draw_menu)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
