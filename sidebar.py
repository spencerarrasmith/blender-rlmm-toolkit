# SPDX-License-Identifier: GPL-3.0-or-later
"""The "RLMM Toolkit" tab in the 3D viewport's sidebar (press N)."""
import bpy

from .export_udk import RLMM_OT_export_udk


class RLMM_PT_export(bpy.types.Panel):
    bl_label = "Export"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RLMM Toolkit"        # the tab's name; panels that share it share the tab

    def draw(self, context):
        self.layout.operator(RLMM_OT_export_udk.bl_idname, text="Export .udk", icon='EXPORT')


def register():
    bpy.utils.register_class(RLMM_PT_export)


def unregister():
    bpy.utils.unregister_class(RLMM_PT_export)