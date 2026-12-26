# SPDX-License-Identifier: GPL-3.0-or-later
"""The toolkit's workspaces, and their buttons in the top bar.

They're Blender's default Layout with two editors in place of the timeline. To change one, edit it in
assets/workspaces.blend. Blender's tabs can't have icons, so the icons are on buttons beside them."""
from pathlib import Path

import bpy
from bpy.props import StringProperty

from . import icons

_FILE = Path(__file__).parents[1] / "assets" / "workspaces.blend"
# name in the file: (icon, tooltip)
_WORKSPACES = {"RLMM Design": (icons.logo, "Layout with the UV and shader editors"),
               "RLMM Gameplay": (icons.kismet, "Layout with the NLA and Kismet editors")}


class RLMM_OT_workspace(bpy.types.Operator):
    bl_idname = "rlmm.workspace"
    bl_label = "RLMM Workspace"

    name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return _WORKSPACES[properties.name][1] if properties.name in _WORKSPACES else cls.bl_label

    def execute(self, context):
        if workspace := bpy.data.workspaces.get(self.name):
            context.window.workspace = workspace
            return {'FINISHED'}
        return bpy.ops.workspace.append_activate(idname=self.name, filepath=str(_FILE))


def _draw_buttons(self, context):
    # The top bar has two halves that are drawn with the same function. The tabs are in the left one
    if context.region.alignment == 'RIGHT' or context.screen.show_fullscreen:
        return
    row = self.layout.row(align=True)
    for name, (icon, _) in _WORKSPACES.items():
        # Once there's a tab with the name, the icon is enough
        text = "" if name in bpy.data.workspaces else name
        row.operator(RLMM_OT_workspace.bl_idname, text=text, icon_value=icon()).name = name


def register():
    bpy.utils.register_class(RLMM_OT_workspace)
    bpy.types.TOPBAR_HT_upper_bar.append(_draw_buttons)


def unregister():
    bpy.types.TOPBAR_HT_upper_bar.remove(_draw_buttons)
    bpy.utils.unregister_class(RLMM_OT_workspace)
