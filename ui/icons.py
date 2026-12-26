# SPDX-License-Identifier: GPL-3.0-or-later
"""The toolkit's own icons, for use as icon_value in layouts."""
from pathlib import Path

import bpy.utils.previews

_FILES = {"logo": "logo_rlmm_blender.svg", "kismet": "logo_rlmm_kismet.svg"}

_previews = None


def logo():
    return _previews["logo"].icon_id


def kismet():
    return _previews["kismet"].icon_id


def register():
    global _previews
    _previews = bpy.utils.previews.new()
    for name, file in _FILES.items():
        _previews.load(name, str(Path(__file__).parents[1] / "assets" / file), 'IMAGE')


def unregister():
    global _previews
    bpy.utils.previews.remove(_previews)
    _previews = None
