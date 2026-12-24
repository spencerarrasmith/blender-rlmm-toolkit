# SPDX-License-Identifier: GPL-3.0-or-later
"""The "RLMM Toolkit" tab in the 3D viewport's sidebar (press N)."""
import bpy

from .export_udk import RLMM_OT_export_udk


class _SidebarPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RLMM Toolkit"        # the tab's name; panels that share it share the tab


class RLMM_PT_world(_SidebarPanel, bpy.types.Panel):
    bl_label = "World Properties"

    def draw(self, context):
        layout, settings = self.layout, context.scene.rlmm
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(settings, "scene_shadows")
        layout.prop(settings, "mirror_field_type")
        layout.prop(settings, "mirror_field_xy_rotation")
        layout.prop(settings, "can_mirror_training")
        layout.prop(settings, "kill_z")
        layout.prop(settings, "soft_kill")


class RLMM_PT_export(_SidebarPanel, bpy.types.Panel):
    bl_label = "Export"

    def draw(self, context):
        self.layout.operator(RLMM_OT_export_udk.bl_idname, text="Export .udk", icon='EXPORT')


_classes = (RLMM_PT_world, RLMM_PT_export)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
