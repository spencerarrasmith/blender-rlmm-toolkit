# SPDX-License-Identifier: GPL-3.0-or-later
"""Prefabs: groups of objects that are ready to use, to drag into the scene from a strip of thumbnails.

They are the collections in assets/rlmm_assets.blend that are marked as assets. To add one, open that file in Blender,
put its objects into a collection of their own, and choose Mark as Asset in the Outliner's menu for that collection.
Its thumbnail and catalog are set in the Asset Browser. It needs no code.

What a prefab is, down to the exporter, is up to its objects. The rings each have a Trigger Volume as their child.
"""
from pathlib import Path

import bpy

from .add_objects import ASSET_LIBRARY

LIBRARY = "RLMM Toolkit"                # what the asset library is called in the preferences and the Asset Browser
SOURCE_KEY = "rlmm_prefab"              # the custom property that says what a mesh or material is called in there
SHARED = {'MESH', 'MATERIAL'}


def _is_ours(library):
    return bool(library.path) and Path(library.path) == ASSET_LIBRARY.parent


class RLMM_AST_prefabs(bpy.types.AssetShelf):
    bl_space_type = 'VIEW_3D'
    bl_default_preview_size = 96
    filter_group = True                 # only collections

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    @classmethod
    def asset_poll(cls, asset):
        return asset.id_type == 'COLLECTION' and Path(asset.full_library_path) == ASSET_LIBRARY


@bpy.app.handlers.persistent
def _share(imported):
    """Let copies of a prefab share their meshes and materials. Blender's Append gives each its own, and Pack, its
    default, makes them read-only."""
    items = [item for item in imported.import_items if item.id and item.source_library
             and Path(bpy.path.abspath(item.source_library.filepath)) == ASSET_LIBRARY]
    if not any(item.id_type == 'COLLECTION' and item.append_action != 'UNSET' for item in items):
        return
    for things in (bpy.data.meshes, bpy.data.materials):
        first = {}                      # the one in use for each name in the library
        for thing in list(things):
            if SOURCE_KEY not in thing or thing.library:
                continue
            if thing.users:
                first.setdefault(thing[SOURCE_KEY], thing)
            else:
                things.remove(thing)    # left over from the last time. Blender may still need the new ones
        for item in items:
            if item.id.id_type in SHARED and item.id == things.get(item.id.name) and not item.id.library:
                item.id[SOURCE_KEY] = item.name
                if item.name in first:
                    item.id.user_remap(first[item.name])


def register():
    bpy.utils.register_class(RLMM_AST_prefabs)
    libraries = bpy.context.preferences.filepaths.asset_libraries
    if not any(_is_ours(library) for library in libraries):     # it may be in the saved preferences
        library = libraries.new(name=LIBRARY, directory=str(ASSET_LIBRARY.parent))
        library.import_method = 'APPEND'
    bpy.app.handlers.blend_import_post.append(_share)


def unregister():
    bpy.app.handlers.blend_import_post.remove(_share)
    libraries = bpy.context.preferences.filepaths.asset_libraries
    for library in [library for library in libraries if _is_ours(library)]:
        libraries.remove(library)
    bpy.utils.unregister_class(RLMM_AST_prefabs)
