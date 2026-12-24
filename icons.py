# SPDX-License-Identifier: GPL-3.0-or-later
"""The toolkit's own icons, for use as icon_value in layouts."""
from pathlib import Path

import bpy.utils.previews

LOGO = Path(__file__).parent / "assets" / "logo_rlmm_blender.svg"

_previews = None


def logo():
    return _previews["logo"].icon_id


def register():
    global _previews
    _previews = bpy.utils.previews.new()
    _previews.load("logo", str(LOGO), 'IMAGE')


def unregister():
    global _previews
    bpy.utils.previews.remove(_previews)
    _previews = None
