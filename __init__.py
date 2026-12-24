# SPDX-License-Identifier: GPL-3.0-or-later
"""RLMM Toolkit: build Rocket League maps in Blender.

Each feature lives in its own module with register() and unregister(). To add one, import it
here and list it in _modules.
"""
from . import (add_objects, archetypes, export_udk, icons, kismet, kismet_text, materials, object_panels,
               physical_materials, prefabs, settings, sidebar)

# icons and settings first, the others use them
_modules = (icons, settings, materials, physical_materials, add_objects, archetypes, prefabs, export_udk,
            object_panels, sidebar, kismet, kismet_text)


def register():
    for module in _modules:
        module.register()


def unregister():
    for module in reversed(_modules):
        module.unregister()
