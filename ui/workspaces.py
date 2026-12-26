# SPDX-License-Identifier: GPL-3.0-or-later
"""The toolkit's workspaces, which every file gets as tabs in the top bar.

They're Blender's default Layout with two editors in place of the timeline. To change one, edit it in
assets/workspaces.blend."""
from pathlib import Path

import bpy

_FILE = Path(__file__).parents[1] / "assets" / "workspaces.blend"
_NAMES = ("RLMM Design", "RLMM Gameplay")


@bpy.app.handlers.persistent
def _add(*_):
    """Add the tabs that the open file doesn't have, after the others."""
    missing = [name for name in _NAMES if name not in bpy.data.workspaces]
    if not missing or bpy.app.background:
        return
    with bpy.data.libraries.load(str(_FILE)) as (_, new):
        new.workspaces = missing
    for workspace in reversed(new.workspaces):      # each goes before those already moved
        with bpy.context.temp_override(workspace=workspace):
            bpy.ops.workspace.reorder_to_back()


def register():
    bpy.app.handlers.load_post.append(_add)
    bpy.app.timers.register(_add, first_interval=0)     # for the open file, which can't be changed from here


def unregister():
    if bpy.app.timers.is_registered(_add):
        bpy.app.timers.unregister(_add)
    bpy.app.handlers.load_post.remove(_add)
