# SPDX-License-Identifier: GPL-3.0-or-later
"""The Blender files that the browser shows. Each has stand-ins for up to LIMIT assets, from one folder.

They're made in data of their own, which is separate from the open file, so that neither it nor its undo history notice.
Blender shows all files in the library's folder, so the shelf has to choose. It goes by the descriptions, which are
unique: for assets what UDK's Copy Full Name gives, and for folders those of tile_of() and up_from()."""
import contextlib
import json
import os
import uuid
from pathlib import Path

import bpy
import numpy as np

from .. import __package__ as base_package
from ..objects import materials
from ..objects.add import GAME_MESH, PARTICLE_SYSTEM, SKELETAL_MESH, SOUND, asset_mesh, mark
from ..udk.definitions import UNITS_PER_METER
from ..udk.reader import BadPackage
from . import contents as kinds
from . import looks, thumbnails

NAME = "Dummy Assets"                   # what the asset library is called in the preferences and the Asset Browser
VERSION = 1                             # raise it when the stand-ins change, so that all are made again
LIMIT = 500                             # assets in a file, because all of their thumbnails are in memory until it's saved
MAX_KEPT = 15000                        # assets in all files. The shelf asks about each whenever it's drawn
SOURCE_KEY = "rlmm_source"              # the custom property that says what a mesh or an image stands for
UP = "(Up)"                             # the tile that leads back. The bracket sorts it first
FOLDER = "DUMMY_FOLDER"                 # what TYPE_KEY says for the tile of a folder
_CATALOGS = uuid.UUID("5b0f4a52-3c0e-4f0e-9a53-1e1f5f3c7a10")       # the ids of catalogs are made from this


def _place(name):
    return Path(bpy.utils.extension_path_user(base_package, path=f"dummy_assets/{name}", create=True))


def directory():
    """The asset library's folder."""
    return _place("library")


def index_file(root):
    """Where the contents of the folder with the Dummy Assets are remembered."""
    return _place("known") / (kinds.key_of(root) + ".json")


def tile_of(folder):
    return f"Folder {folder}"


def up_from(folder):
    return f"Up from {folder}"


# ------------------------------------------------------------------ which files there are

def _manifests():
    """{its file: {"folder", "key", "files", "assets"}} for each folder that is complete, the last used first."""
    found = {}
    for file in _place("known").glob("folder-*.json"):
        with contextlib.suppress(OSError, ValueError):
            found[file] = json.loads(file.read_text("utf-8")), file.stat().st_mtime
    return {file: content for file, (content, _) in sorted(found.items(), key=lambda item: -item[1][1])}


def _manifest(contents, folder):
    return _place("known") / f"folder-{VERSION}-{contents.signature(folder)}.json"


def is_built(contents, folder):
    """Whether the files for this folder are there. If so, they count as used."""
    manifest = _manifest(contents, folder)
    try:
        content = json.loads(manifest.read_text("utf-8"))
        manifest.touch()
        return all((directory() / file).is_file() for file in content["files"])
    except (OSError, ValueError, KeyError):
        return False


def _tidy(contents, folder):
    """Delete what this folder had before it changed, and what wasn't used for the longest time if there's too much."""
    kept, total = _manifest(contents, folder), 0
    for file, content in _manifests().items():
        total += content["assets"]
        outdated = (content["key"], content["folder"]) == (contents.key, folder) or \
            not file.name.startswith(f"folder-{VERSION}-")
        if file != kept and (outdated or total > MAX_KEPT):
            total -= content["assets"]
            with contextlib.suppress(OSError):                  # Windows doesn't delete files that are in use
                for blend in content["files"]:
                    (directory() / blend).unlink(missing_ok=True)
                file.unlink()
    _write_catalogs()


def _catalog_id(folder):
    return str(uuid.uuid5(_CATALOGS, folder))


def _write_catalogs():
    """For the Asset Browser, which shows the folders on the left."""
    folders = set()
    for content in _manifests().values():
        folder = content["folder"]
        while folder:
            folders.add(folder)
            folder = kinds.parent_of(folder)
    lines = ["VERSION 1", "", f"{_catalog_id('')}:{NAME}:{NAME}"]
    for folder in sorted(folders):
        path = folder.replace(":", "_")
        lines.append(f"{_catalog_id(folder)}:{NAME}/{path}:{path.replace('/', '-')}")
    with contextlib.suppress(OSError):
        (directory() / "blender_assets.cats.txt").write_text("\n".join(lines) + "\n", "utf-8")


# ------------------------------------------------------------------ stand-ins

def _mesh(data, name, reference, geometry):
    """In Blender's units and directions. Without any faces, it's the frame of a cube, so that one can see and select
    it."""
    mesh = data.meshes.new(name)
    mesh[SOURCE_KEY] = reference
    triangles = geometry.triangles
    if len(triangles):
        flip = np.array((1.0, -1.0, 1.0), np.float32)           # which also turns the triangles the right way around
        mesh.vertices.add(len(geometry.positions))
        mesh.vertices.foreach_set("co", (geometry.positions * flip / UNITS_PER_METER).astype(np.float32).ravel())
        mesh.loops.add(3 * len(triangles))
        mesh.loops.foreach_set("vertex_index", triangles.ravel())
        mesh.polygons.add(len(triangles))
        mesh.polygons.foreach_set("loop_start", np.arange(0, 3 * len(triangles), 3, np.int32))
        mesh.polygons.foreach_set("material_index", geometry.sections)
        uv = geometry.uvs[triangles.ravel()] * (1.0, -1.0) + (0.0, 1.0)
        mesh.uv_layers.new(name="UVMap").uv.foreach_set("vector", np.nan_to_num(uv).astype(np.float32).ravel())
        mesh.update(calc_edges=True)
        mesh.normals_split_custom_set_from_vertices((geometry.normals * flip).tolist())
    else:
        corners = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
        mesh.from_pydata(corners, [(a, b) for a in range(8) for b in range(a) if (a ^ b) in (1, 2, 4)], [])
    return mesh


def _object(data, name, content, marker, reference):
    obj = data.objects.new(name, content)
    mark(obj, marker, False)
    obj.rlmm.dummy_asset = reference
    return obj


def _texture(data, name, reference, pixels):
    """An Empty that shows the image. With it, the image is in the file, and can be used in materials."""
    if pixels is None:
        pixels = np.full((1, 1, 4), (128, 128, 128, 255), np.uint8)
    height, width = pixels.shape[:2]
    image = data.images.new(name, width, height, alpha=True)
    image.pixels.foreach_set((pixels[::-1] / 255).astype(np.float32).ravel())
    image.pack()
    image[SOURCE_KEY] = image.rlmm.dummy_asset = reference
    obj = data.objects.new(name, None)
    obj.empty_display_type = 'IMAGE'
    obj.data = image
    return obj


class _Stock:
    """What one of the files will have in it."""

    def __init__(self, folder):
        self._folder, self._context = folder, bpy.data.temp_data()
        self.data = self._context.__enter__()
        self.assets, self._materials, self._names = set(), {}, set()
        self._particles = None

    def close(self):
        if self._context:
            self._context.__exit__(None, None, None)
            self._context = None

    def add_tile(self, name, description, picture):
        self._names.add((name.lower(), False))
        obj = self.data.objects.new(name, None)
        mark(obj, FOLDER, False)
        self._offer(obj, description, picture, [])

    def _name(self, reference):
        """A name that nothing else of this type has, because Blender would number them. They can't be renamed here."""
        name, is_material = kinds.name_of(reference), kinds.KIND_OF[reference.partition("'")[0]] == kinds.MATERIAL
        if (name.lower(), is_material) in self._names:
            name = f"{name} ({kinds.package_of(reference)})"
        self._names.add((name.lower(), is_material))
        return name

    def _material(self, package, number, look):
        """The Dummy Asset material for one of the game's, once for each file. None if it isn't known."""
        reference = package.reference_text(number)
        if reference.partition("'")[0] not in kinds.MATERIAL.classes:
            return None
        if reference not in self._materials:
            material = self._materials[reference] = self.data.materials.new(self._name(reference))
            material.node_tree.nodes.clear()
            node = materials.make_dummy(material, reference, self.data)
            color = looks.average(look.material(package, number))
            node.inputs["Color"].default_value = *color, 1.0
            material.diffuse_color = *color, 1.0
        return self._materials[reference]

    def add(self, package, number, cls, path, look):
        """One of a package's assets."""
        kind, reference = kinds.KIND_OF[cls], f"{cls}'{path}'"
        if kind in (kinds.STATIC_MESH, kinds.SKELETAL_MESH):
            is_static = kind == kinds.STATIC_MESH
            geometry = package.static_mesh(number) if is_static else package.skeletal_mesh(number)
            mesh = _mesh(self.data, kinds.name_of(reference), reference, geometry)
            for material in geometry.materials:
                mesh.materials.append(self._material(package, material, look))
            made = _object(self.data, self._name(reference), mesh, GAME_MESH if is_static else SKELETAL_MESH, reference)
            picture = thumbnails.mesh(geometry) if len(geometry.triangles) else thumbnails.empty_mesh()
        elif kind == kinds.MATERIAL:
            made, picture = self._material(package, number, look), thumbnails.material(look.material(package, number))
        elif kind == kinds.TEXTURE:
            pixels = look.picture(package, number)
            made = _texture(self.data, self._name(reference), reference, pixels)
            picture = thumbnails.texture(pixels)
        elif kind == kinds.PARTICLE_SYSTEM:
            made = self.data.objects.new(self._name(reference), self._particle_mesh())
            mark(made, PARTICLE_SYSTEM, True)
            made.rlmm.particle_system = reference
            picture = thumbnails.particle_system()
        else:
            name = self._name(reference)
            made = _object(self.data, name, self.data.speakers.new(name), SOUND, reference)
            picture = thumbnails.sound()
        self._offer(made, reference, thumbnails.finish(picture, kind), [kind.label, package.title])

    def _particle_mesh(self):
        """The same as in the Add menu."""
        if not self._particles:
            self._particles = asset_mesh("Particle System", data=self.data)
            self._particles[SOURCE_KEY] = "RLMM_ParticleSystem"         # its name there
        return self._particles

    def _offer(self, item, description, picture, tags):
        item.asset_mark()
        item.asset_data.description = description
        item.asset_data.catalog_id = _catalog_id(self._folder)
        for tag in tags:
            item.asset_data.tags.new(tag, skip_if_exists=True)
        preview = item.preview_ensure()
        preview.image_size = thumbnails.SIZE, thumbnails.SIZE
        preview.image_pixels_float.foreach_set(picture[::-1].astype(np.float32).ravel())
        self.assets.add(item)

    def write(self, name):
        draft = _place("known") / (name + ".blend")
        self.data.libraries.write(str(draft), self.assets, compress=True)
        os.replace(draft, directory() / (name + ".blend"))


def tile_at(identifier):
    """The name of the tile that is at something like file.blend/Object/Name, or None. All tiles are in the first
    file."""
    file, _, name = identifier.replace("\\", "/").partition(".blend/Object/")
    return name if file.endswith("-0") else None


def build(contents, folder):
    """Make the files for a folder. Yields how much is done after each asset. If it's stopped, nothing is left."""
    signature, look = contents.signature(folder), looks.Looks(contents, thumbnails.SIZE)
    files, count, stock = [], 0, _Stock(folder)
    try:
        if folder:
            stock.add_tile(UP, up_from(folder), thumbnails.folder_up())
        for inside in contents.folders[folder]:
            stock.add_tile(inside.rpartition("/")[2], tile_of(inside), thumbnails.folder())
        packages = contents.files[folder]
        for i, file in enumerate(packages):
            package = contents.open(file)
            assets = package.assets(kinds.KIND_OF) if package else []
            for k, asset in enumerate(assets):
                if len(stock.assets) >= LIMIT:
                    count += _finish(stock, files, signature)
                    stock = _Stock(folder)
                # Damaged, or something that the reader doesn't know. All others are still of use
                with contextlib.suppress(BadPackage, ValueError, IndexError):
                    stock.add(package, *asset, look)
                yield (i + k / len(assets)) / len(packages)
            look.forget()
        count += _finish(stock, files, signature)
        _manifest(contents, folder).write_text(json.dumps(
            {"key": contents.key, "folder": folder, "files": files, "assets": count}), "utf-8")
        _tidy(contents, folder)
        files = []
    finally:
        stock.close()
        for file in files:                                      # of a folder that isn't complete
            with contextlib.suppress(OSError):
                (directory() / file).unlink(missing_ok=True)


def _finish(stock, files, signature):
    """Write one of the files, and return how many assets it has."""
    if stock.assets:
        stock.write(f"{signature}-{len(files)}")
        files.append(f"{signature}-{len(files)}.blend")
    stock.close()
    return len(stock.assets)
