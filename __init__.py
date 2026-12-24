# SPDX-License-Identifier: GPL-3.0-or-later
"""RLMM Toolkit: build Rocket League maps in Blender.

Each feature lives in its own module with register() and unregister(). To add one, import it
here and list it in _modules.
"""
from . import add_objects, export_udk, icons, object_panels, sidebar

_modules = (icons, add_objects, export_udk, object_panels, sidebar)     # icons first, others draw them


def register():
    for module in _modules:
        module.register()


def unregister():
    for module in reversed(_modules):
        module.unregister()
