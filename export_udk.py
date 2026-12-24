# SPDX-License-Identifier: GPL-3.0-or-later
"""File > Export > Rocket League Map (.udk)"""
import bpy
from bpy.props import StringProperty
from bpy_extras.io_utils import ExportHelper


class RLMM_OT_export_udk(bpy.types.Operator, ExportHelper):
    """Export the scene as a Rocket League map (not implemented yet)"""
    bl_idname = "rlmm.export_udk"
    bl_label = "Export UDK"

    filename_ext = ".udk"
    filter_glob: StringProperty(default="*.udk", options={'HIDDEN'})

    def execute(self, context):
        # TODO: gather the scene's meshes and write the package to self.filepath.
        self.report({'WARNING'}, "UDK export is not implemented yet, no file was written")
        return {'CANCELLED'}


def _draw_menu_item(self, context):
    self.layout.operator(RLMM_OT_export_udk.bl_idname, text="Rocket League Map (.udk)")


def register():
    bpy.utils.register_class(RLMM_OT_export_udk)
    bpy.types.TOPBAR_MT_file_export.append(_draw_menu_item)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_draw_menu_item)
    bpy.utils.unregister_class(RLMM_OT_export_udk)
