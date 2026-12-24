# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings of Rocket League objects, in the Properties editor's Object tab.

Blender has a fixed set of tabs there, so these are panels that only show for their own kind of
object.
"""
import bpy

from . import icons
from .add_objects import PLAYER_SPAWN, PYLON, TYPE_KEY


class _MarkerPanel:
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "object"
    marker_type = ""

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.get(TYPE_KEY) == cls.marker_type

    def draw_header(self, context):
        self.layout.label(text="", icon_value=icons.logo())

    def draw(self, context):
        self.layout.label(text="No settings yet")


class RLMM_PT_player_spawn(_MarkerPanel, bpy.types.Panel):
    bl_label = "Player Spawn"
    marker_type = PLAYER_SPAWN


class RLMM_PT_pylon(_MarkerPanel, bpy.types.Panel):
    bl_label = "Pylon"
    marker_type = PYLON


_classes = (RLMM_PT_player_spawn, RLMM_PT_pylon)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
