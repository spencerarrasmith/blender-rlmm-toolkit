# SPDX-License-Identifier: GPL-3.0-or-later
"""The shelf with Dummy Assets, what the sidebar has for it, and the work that it takes.

The work is done in short steps between what Blender does, so that it stays usable. When a folder is opened, its
packages are turned into a part of the asset library first. After that, the headers of all others are read, because the
filters also decide which folders are of interest."""
import time
import traceback
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, PointerProperty, StringProperty

from .. import __package__ as base_package
from ..objects import materials, prefabs
from ..objects.add import TYPE_KEY
from . import contents, library

STEP = 0.02                             # seconds of work at a time
PAUSE = 0.005                           # and between them
REDRAW = 0.1                            # how often the sidebar shows the progress
MAX_TRIES = 30                          # of REDRAW seconds each, until Blender has made the shelf
SPACERS = 20                            # in the shelf's header, see _draw_header()


class _Browser:
    """What is open. There is only one, for all windows."""
    contents = None                     # contents.Contents
    folder = None                       # the one that is shown, and not one that is still being read
    visible = frozenset()               # descriptions of the assets that the shelf shows
    shown = total = 0                   # assets without the folders
    work = None                         # a generator that yields how much is done, or None to wait for Blender
    status, progress = "", 0.0
    is_stale = False                    # whether Blender still has to look at the library's files
    is_telling = False                  # whether the field in the sidebar only changes to show what is open


def _preferences():
    return bpy.context.preferences.addons[base_package].preferences


# ------------------------------------------------------------------ filters

def _filters():
    settings = bpy.context.window_manager.rlmm_dummy_assets
    return tuple(kind for kind in contents.KINDS if getattr(settings, kind.name)), settings.search


def _filter(self=None, context=None):
    """Choose what the shelf shows."""
    found, folder = _Browser.contents, _Browser.folder
    if found is None or folder is None:
        _Browser.visible, _Browser.shown, _Browser.total = frozenset(), 0, 0
    else:
        chosen, search = _filters()
        assets = found.assets(folder, chosen, search)
        tiles = [library.tile_of(inside) for inside in found.matching_folders(folder, chosen, search)]
        _Browser.visible = frozenset((*assets, *tiles, library.up_from(folder)))
        _Browser.shown, _Browser.total = len(assets), len(found.assets(folder))
    _redraw()


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


# ------------------------------------------------------------------ work

def open_folder(folder=None):
    """Show a folder, or the current one again if something may have changed. Starts at the top if there is none."""
    _stop()
    root = _preferences().dummy_assets
    if not root or not Path(root).is_dir():
        _Browser.contents = _Browser.folder = None
        _filter()
        return
    _Browser.work = _open(root, folder)
    bpy.app.timers.register(_step, first_interval=0.0, persistent=True)


def _stop():
    if _Browser.work:
        _Browser.work.close()
    _Browser.work, _Browser.status, _Browser.progress = None, "", 0.0
    if bpy.app.timers.is_registered(_step):
        bpy.app.timers.unregister(_step)


def _step():
    """Go on with the work for a moment."""
    until = time.perf_counter() + STEP
    try:
        while time.perf_counter() < until:
            progress = next(_Browser.work)
            if progress is None:
                return REDRAW
            _Browser.progress = progress
    except StopIteration:
        _Browser.work, _Browser.status = None, ""
        _redraw()
        return None
    except Exception as error:                                  # such as a full drive
        traceback.print_exc()
        _Browser.work, _Browser.status = None, f"Stopped: {error}"
        _redraw()
        return None
    if until - _step.drawn > REDRAW:
        _step.drawn = until
        _redraw()
    return PAUSE


_step.drawn = 0.0


def _open(root, folder):
    _Browser.status = "Looking for packages"
    yield 0.0
    # Always looked through again, because Dummy Assets can be generated at any time. It only takes a moment
    found = contents.Contents(root, library.index_file(root), _Browser.contents)
    if folder is None:
        folder = _Browser.folder or ""
    while folder not in found.folders:                          # it's gone, or from another root
        folder = contents.parent_of(folder)
    _Browser.contents = found
    place = folder.rpartition("/")[2] or "the top folder"
    _Browser.status = f"Reading {place}"
    yield from found.read(found.files[folder])
    if not library.is_built(found, folder):
        _Browser.status = f"Preparing {place}"
        yield from library.build(found, folder)
    _Browser.folder, _Browser.is_stale = folder, True
    _show_folder(folder)
    _filter()
    yield from _refresh()
    if not found.is_complete:
        _Browser.status = "Reading the other folders"
        yield from found.read(found.all_files())
        found.remember()
        _filter()


def _show_folder(folder):
    """In the field of the sidebar, without opening it again."""
    settings = bpy.context.window_manager.rlmm_dummy_assets
    if settings.folder != folder:
        _Browser.is_telling = True
        settings.folder = folder
        _Browser.is_telling = False


def _refresh():
    """Make Blender look for the library's files again. That needs the shelf, which it only makes when it draws it."""
    for _ in range(MAX_TRIES):
        for _ in prefabs.open_shelves(RLMM_AST_dummy_assets):
            if bpy.ops.asset.library_refresh.poll():            # not before it was read for the first time
                bpy.ops.asset.library_refresh()
            _Browser.is_stale = False
        if not _Browser.is_stale:
            return
        yield None
    # It's hidden, so there is still something to do once it's shown. Otherwise, more tries wouldn't help either
    _Browser.is_stale = not any(area.type == 'VIEW_3D' and area.spaces.active.show_region_asset_shelf
                                for window in bpy.context.window_manager.windows for area in window.screen.areas)


@bpy.app.handlers.persistent
def _before_loading(*_):
    """Data of its own or not, nothing should be half done while Blender replaces its data."""
    _named.clear()
    if _Browser.work:
        _Browser.work.close()
        _Browser.work = None
        bpy.app.timers.register(open_folder, first_interval=0.5, persistent=True)


# ------------------------------------------------------------------ what was dragged in

_imported = []                          # [(bpy.data collection, name)]
_COLLECTIONS = {'OBJECT': "objects", 'MESH': "meshes", 'MATERIAL': "materials", 'IMAGE': "images",
                'NODETREE': "node_groups"}


@bpy.app.handlers.persistent
def _after_import(imported):
    for item in imported.import_items:
        if item.id and not item.id.library and item.source_library and item.id.id_type in _COLLECTIONS \
                and Path(bpy.path.abspath(item.source_library.filepath)).parent == library.directory():
            _imported.append((_COLLECTIONS[item.id.id_type], item.id.name))
    if _imported and not bpy.app.timers.is_registered(_tidy_up):
        bpy.app.timers.register(_tidy_up, first_interval=0.0)   # the operator still needs them


def _source(item):
    """Says what it stands for. The same for all copies of something."""
    if isinstance(item, bpy.types.Material):
        return item.rlmm.dummy_asset if materials.is_dummy(item) else None
    if isinstance(item, bpy.types.NodeTree):
        return item.get(materials.GROUP_KEY)
    return item.get(library.SOURCE_KEY) or (item.name if item.name.startswith("RLMM_") else None)


def _tidy_up():
    """Blender copies everything that an asset needs each time. Use what the file already has instead."""
    names = set(_imported)
    _imported.clear()
    for place in ("node_groups", "images", "materials", "meshes"):
        items = getattr(bpy.data, place)
        new = [item for item in items if (place, item.name) in names and not item.library]
        first = {}
        for item in items:
            if item not in new and not item.library and (source := _source(item)):
                first.setdefault(source, item)
        for item in new:
            source = _source(item)
            if source in first:
                item.user_remap(first[source])
                items.remove(item)
            elif source:
                first[source] = item
                if source.startswith("RLMM_"):                  # what the Add menu looks for
                    item.name = source
    for obj in [obj for obj in bpy.data.objects if obj.get(TYPE_KEY) == library.FOLDER]:
        bpy.data.objects.remove(obj)


# ------------------------------------------------------------------ the shelf

def _is_ours(entry):
    return bool(entry.path) and Path(entry.path) == library.directory()


class RLMM_AST_dummy_assets(bpy.types.AssetShelf):
    bl_space_type = 'VIEW_3D'
    bl_default_preview_size = 96
    bl_activate_operator = "rlmm.dummy_asset_click"

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.window_manager.rlmm_shelf == prefabs.DUMMY_ASSETS

    @classmethod
    def asset_poll(cls, asset):
        return asset.metadata.description in _Browser.visible

    @classmethod
    def draw_context_menu(cls, context, asset, layout):
        if not asset.metadata.description.startswith(("Folder ", "Up ")):
            layout.operator(RLMM_OT_copy_full_name.bl_idname, icon='COPYDOWN').name = asset.metadata.description


class RLMM_OT_dummy_asset_click(bpy.types.Operator):
    """Open a folder. Assets can be dragged"""
    bl_idname = "rlmm.dummy_asset_click"
    bl_label = "Open"
    bl_options = {'INTERNAL'}

    # Blender sets these. The numbers are its own
    asset_library_type: EnumProperty(items=[
        ('LOCAL', "Current File", "", 1), ('ALL', "All", "", 2), ('ESSENTIALS', "Essentials", "", 3),
        ('CUSTOM', "Custom", "", 100)])
    asset_library_identifier: StringProperty()
    relative_asset_identifier: StringProperty()                 # file.blend/Object/Name

    def execute(self, context):
        found, folder = _Browser.contents, _Browser.folder
        tile = library.tile_at(self.relative_asset_identifier)
        if tile is None or found is None or folder is None:
            return {'CANCELLED'}
        if tile == library.UP:
            open_folder(contents.parent_of(folder))
            return {'FINISHED'}
        for inside in found.folders.get(folder, ()):
            if inside.rpartition("/")[2] == tile:
                open_folder(inside)
                return {'FINISHED'}
        return {'CANCELLED'}


class RLMM_OT_copy_full_name(bpy.types.Operator):
    """Copy the full name, as Dummy Asset materials and Kismet take it"""
    bl_idname = "rlmm.copy_full_name"
    bl_label = "Copy Full Name"
    bl_options = {'INTERNAL'}

    name: StringProperty()

    def execute(self, context):
        context.window_manager.clipboard = self.name
        return {'FINISHED'}


class RLMM_OT_dummy_assets_up(bpy.types.Operator):
    """Open the folder that this one is in"""
    bl_idname = "rlmm.dummy_assets_up"
    bl_label = "Parent Folder"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return bool(_Browser.folder)

    def execute(self, context):
        open_folder(contents.parent_of(_Browser.folder))
        return {'FINISHED'}


class RLMM_OT_dummy_assets_refresh(bpy.types.Operator):
    """Look for new and changed packages"""
    bl_idname = "rlmm.dummy_assets_refresh"
    bl_label = "Refresh"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        open_folder()
        return {'FINISHED'}


# ------------------------------------------------------------------ the shelf's header

_named = set()                          # addresses of the areas whose shelf has had its names switched on


def _show_names():
    """Blender's shelves start without names. Only done once for each, so that they can be switched off."""
    for shelf in prefabs.open_shelves(RLMM_AST_dummy_assets):
        if bpy.context.area.as_pointer() not in _named:
            _named.add(bpy.context.area.as_pointer())
            shelf.show_names = True


def _draw_header(self, context):
    """The open folder on the left, and the filters next to the search field.

    Blender draws this header itself, and an add-on can't add to it. But right before the search field, it has the
    button for the panel with the display settings, and puts that panel's own header in front of it. That's this one.

    All of it would be on the right, behind the flexible space that Blender has there. Such spaces divide the header
    into equal parts, and what follows one is moved to the middle between two parts, but never to the left. So with many
    of them, the first part ends before the path does, which then stays where it is."""
    shelf = context.asset_shelf
    if shelf is None or shelf.bl_idname != RLMM_AST_dummy_assets.__name__:
        return
    if context.area.as_pointer() not in _named and not bpy.app.timers.is_registered(_show_names):
        bpy.app.timers.register(_show_names, first_interval=0.0)        # nothing can be changed while drawing
    settings = context.window_manager.rlmm_dummy_assets
    self.layout.label(text=_Browser.folder or library.NAME, icon='FILE_FOLDER')
    row = self.layout.row(align=True)
    for _ in range(SPACERS):
        row.separator_spacer()
    row = self.layout.row(align=True)
    for kind in contents.KINDS:
        row.prop(settings, kind.name, text="", toggle=True, icon=kind.icon)
    self.layout.separator()


def _set_header(draw):
    """Blender only looks for a panel's header when the panel is registered, so this does that again."""
    panel = bpy.types.ASSETSHELF_PT_display
    inside = [cls for cls in (getattr(bpy.types, "ASSETSHELF_PT_filter", None),) if cls]
    for cls in (*inside, panel):
        bpy.utils.unregister_class(cls)
    if draw:
        panel.draw_header = draw
    else:
        del panel.draw_header
    for cls in (panel, *inside):
        bpy.utils.register_class(cls)


# ------------------------------------------------------------------ the sidebar

def _folders(self, context, text):
    return [folder for folder in _Browser.contents.folders if folder] if _Browser.contents else []


def _folder_chosen(self, context):
    if not _Browser.is_telling:
        open_folder(self.folder.strip().strip("/"))


class RLMM_DummyAssets(bpy.types.PropertyGroup):
    folder: StringProperty(
        name="Folder", description="Folder inside of the Dummy Assets", search=_folders, update=_folder_chosen)
    search: StringProperty(
        name="Search", description="Words in the full name, in any order", options={'TEXTEDIT_UPDATE'},
        update=_filter)


for _kind in contents.KINDS:
    RLMM_DummyAssets.__annotations__[_kind.name] = BoolProperty(
        name=_kind.label, description="Show this type. Without any chosen, all are shown", update=_filter)


def draw(layout, context):
    preferences, settings = _preferences(), context.window_manager.rlmm_dummy_assets
    layout.prop(preferences, "dummy_assets", text="")
    root = preferences.dummy_assets
    if not root:
        layout.label(text="Select the folder with the packages", icon='INFO')
        return
    if not Path(root).is_dir():
        layout.label(text="This folder doesn't exist", icon='ERROR')
        return
    column = layout.column()
    column.active = column.enabled = context.mode == 'OBJECT'
    if not prefabs.draw_button(column, context, prefabs.DUMMY_ASSETS, "Show Dummy Assets"):
        return
    outdated = _Browser.contents is None or _Browser.contents.root != Path(root) or _Browser.is_stale
    if outdated and not _Browser.work and not _Browser.status:
        # Shown for the first time, or the field has changed. Nothing can be changed while drawing
        if not bpy.app.timers.is_registered(open_folder):
            bpy.app.timers.register(open_folder, first_interval=0.0)
    row = column.row(align=True)
    row.operator(RLMM_OT_dummy_assets_up.bl_idname, text="", icon='FILE_PARENT')
    row.prop(settings, "folder", text="", icon='FILE_FOLDER', placeholder="Top folder")
    row.operator(RLMM_OT_dummy_assets_refresh.bl_idname, text="", icon='FILE_REFRESH')
    column.prop(settings, "search", text="", icon='VIEWZOOM', placeholder="Search full names and folders")
    if _Browser.work:
        column.progress(text=_Browser.status, factor=_Browser.progress)
    elif _Browser.status:
        column.label(text=_Browser.status, icon='ERROR')
    elif _Browser.contents:
        column.label(text=f"{_Browser.shown} of {_Browser.total} assets" if _Browser.total else "Open a folder below")


_classes = (RLMM_DummyAssets, RLMM_OT_dummy_asset_click, RLMM_OT_copy_full_name, RLMM_OT_dummy_assets_up,
            RLMM_OT_dummy_assets_refresh, RLMM_AST_dummy_assets)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rlmm_dummy_assets = PointerProperty(type=RLMM_DummyAssets, options={'SKIP_SAVE'})
    libraries = bpy.context.preferences.filepaths.asset_libraries
    if not any(_is_ours(entry) for entry in libraries):         # it may be in the saved preferences
        libraries.new(name=library.NAME, directory=str(library.directory())).import_method = 'APPEND'
    _set_header(_draw_header)
    bpy.app.handlers.blend_import_post.append(_after_import)
    bpy.app.handlers.load_pre.append(_before_loading)


def unregister():
    _stop()
    _Browser.contents = _Browser.folder = None
    for timer in (open_folder, _tidy_up, _show_names):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    bpy.app.handlers.load_pre.remove(_before_loading)
    bpy.app.handlers.blend_import_post.remove(_after_import)
    _set_header(None)
    _named.clear()
    libraries = bpy.context.preferences.filepaths.asset_libraries
    for entry in [entry for entry in libraries if _is_ours(entry)]:
        libraries.remove(entry)
    del bpy.types.WindowManager.rlmm_dummy_assets
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
