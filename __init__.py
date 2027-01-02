# SPDX-License-Identifier: GPL-3.0-or-later
"""RLMM Toolkit: build Rocket League maps in Blender.

    udk         the file format, without any Blender code
    export      from the scene to what's in udk
    kismet      the node editor and its export
    objects     what's in the scene and its settings
    browser     the shelf with Dummy Assets
    ui          panels, icons and workspaces
    toolkit     the folders that are set in RLMM Toolkit, the Windows program

What Blender has to know about is in modules with register() and unregister(). To add one, import it
here and list it in _modules.
"""
from .browser import shelf
from .export import scene
from .kismet import nodes, text
from .objects import add, archetypes, convert, materials, physical_materials, prefabs, settings
from .ui import icons, object_panels, outlines, sidebar, team_sides, tile_neighbors, workspaces

# icons and settings first, the others use them
_modules = (icons, settings, materials, physical_materials, add, convert, archetypes, prefabs, shelf, scene, team_sides,
            outlines, tile_neighbors, object_panels, sidebar, nodes, text, workspaces)


def register():
    for module in _modules:
        module.register()


def unregister():
    for module in reversed(_modules):
        module.unregister()
