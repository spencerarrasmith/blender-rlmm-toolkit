# SPDX-License-Identifier: GPL-3.0-or-later
"""Which folders, packages and assets there are. Only reads the headers of packages, and remembers them in a file."""
import hashlib
import json
import os
from collections import namedtuple
from pathlib import Path

from ..udk.reader import BadPackage, Package

# The filters, like the ones in UDK's Content Browser
Kind = namedtuple("Kind", "name label icon classes")
STATIC_MESH, SKELETAL_MESH, MATERIAL, TEXTURE, PARTICLE_SYSTEM, SOUND = KINDS = (
    Kind("static_meshes", "Static Meshes", 'MESH_CUBE', ("StaticMesh",)),
    Kind("skeletal_meshes", "Skeletal Meshes", 'ARMATURE_DATA', ("SkeletalMesh",)),
    Kind("materials", "Materials", 'MATERIAL', (
        "Material", "MaterialInstanceConstant", "MaterialInstanceTimeVarying", "DecalMaterial")),
    Kind("textures", "Textures", 'TEXTURE', ("Texture2D",)),
    Kind("particle_systems", "Particle Systems", 'PARTICLES', ("ParticleSystem",)),
    Kind("sounds", "Sounds", 'SPEAKER', ("AkSoundCue", "AkEvent", "SoundCue", "SoundNodeWave")))
KIND_OF = {cls: kind for kind in KINDS for cls in kind.classes}

VERSION = 1                             # raise it when what is remembered changes


def package_of(reference):
    """The package in something like StaticMesh'Package.Group.Name'."""
    return reference.partition("'")[2].partition(".")[0]


def name_of(reference):
    return reference.rstrip("'").rpartition(".")[2]


def parent_of(folder):
    return folder.rpartition("/")[0]


def key_of(root):
    """Stands for the folder that the user has chosen in names of files."""
    return hashlib.sha1(os.path.normcase(str(root)).encode("utf-8")).hexdigest()[:10]


class Contents:
    """Folders and files are relative to the one that the user has chosen, with / in between. That one itself is ""."""

    def __init__(self, root, remembered, previous=None):
        """`remembered`: the file for that. `previous`: the Contents from a moment ago, if any."""
        self.root, self._remembered = Path(root), Path(remembered)
        self.key = key_of(self.root)
        self.folders, self.files = {"": []}, {"": []}           # {folder: what is right in it}
        self._stamps = {}                                       # {file: [size, time]}
        self._assets = {}                                       # {file: [(reference, kind, the same in lower case)]}
        self._scan()
        if previous and previous.key == self.key:
            self._assets = {file: assets for file, assets in previous._assets.items()
                            if self._stamps.get(file) == previous._stamps[file]}
        else:
            self._recall()

    def _scan(self):
        waiting = [""]
        while waiting:
            folder = waiting.pop()
            self.folders[folder], self.files[folder] = [], []
            try:
                with os.scandir(self.root / folder) as entries:
                    for entry in sorted(entries, key=lambda entry: entry.name.lower()):
                        path = f"{folder}/{entry.name}".lstrip("/")
                        if entry.is_dir():
                            if not entry.name.startswith(".") and not entry.is_symlink():
                                self.folders[folder].append(path)
                                waiting.append(path)
                        elif entry.name.lower().endswith(".upk"):
                            status = entry.stat()
                            self.files[folder].append(path)
                            self._stamps[path] = [status.st_size, status.st_mtime_ns]
            except OSError:                                     # no access, or deleted meanwhile
                continue
        # Folders without any packages are of no use. The deepest come first, so that those around them go as well
        for folder in sorted(self.folders, key=lambda folder: -folder.count("/") - bool(folder)):
            if folder and not self.folders[folder] and not self.files[folder]:
                self.folders[parent_of(folder)].remove(folder)
                del self.folders[folder], self.files[folder]

    # -------------------------------------------------------------- reading packages

    def _recall(self):
        try:
            known = json.loads(self._remembered.read_text("utf-8"))
            if known["version"] == VERSION:
                for file, (stamp, references) in known["files"].items():
                    if self._stamps.get(file) == stamp:
                        self._keep(file, references)
        except (OSError, ValueError, KeyError, TypeError):      # there is none yet, or it's damaged
            pass

    def remember(self):
        content = {"version": VERSION, "files": {
            file: [self._stamps[file], [reference for reference, *_ in assets]]
            for file, assets in self._assets.items()}}
        try:
            self._remembered.write_text(json.dumps(content, separators=(",", ":")), "utf-8")
        except OSError:                                         # then they're read again next time
            pass

    def _keep(self, file, references):
        self._assets[file] = [(reference, KIND_OF[reference.partition("'")[0]], reference.lower())
                              for reference in references]

    def open(self, file):
        """The Package, or None if it can't be read."""
        try:
            return Package(file.rpartition("/")[2][:-len(".upk")], (self.root / file).read_bytes())
        except (OSError, BadPackage):
            return None

    def read(self, files):
        """Find out what is in these packages. Yields after each, with how many are done."""
        missing = [file for file in files if file not in self._assets]
        for i, file in enumerate(missing):
            package = self.open(file)
            self._keep(file, [f"{cls}'{path}'" for _, cls, path in package.assets(KIND_OF)] if package else [])
            yield (i + 1) / len(missing)

    @property
    def is_complete(self):
        return len(self._assets) == len(self._stamps)

    def all_files(self):
        return list(self._stamps)

    def find_package(self, title):
        """The file of a package, or None."""
        if not hasattr(self, "_titles"):
            self._titles = {file.rpartition("/")[2][:-len(".upk")].lower(): file for file in self._stamps}
        return self._titles.get(title.lower())

    def signature(self, folder):
        """Changes when something in the folder does."""
        content = [str(self.root), folder, self.folders[folder],
                   [(file, self._stamps[file]) for file in self.files[folder]]]
        return hashlib.sha1(json.dumps(content).encode("utf-8")).hexdigest()[:20]

    # -------------------------------------------------------------- filters

    def assets(self, folder, kinds=(), search=""):
        """References of what is right in a folder. `kinds`: only these, or all if there are none. All words of
        `search` have to be somewhere in the full name."""
        words = search.lower().split()
        return [reference for file in self.files.get(folder, ()) for reference, kind, text in self._assets.get(file, ())
                if (not kinds or kind in kinds) and all(word in text for word in words)]

    def matching_folders(self, folder, kinds=(), search=""):
        """The folders right in a folder that have something for these filters, also further inside. Those that
        haven't been read yet count as well."""
        if not kinds and not search.strip():
            return list(self.folders.get(folder, ()))
        return [inside for inside in self.folders.get(folder, ()) if self._has(inside, kinds, search)]

    def _has(self, folder, kinds, search):
        words = search.lower().split()
        for file in self.files[folder]:
            if file not in self._assets or any(
                    (not kinds or kind in kinds) and all(word in text for word in words)
                    for _, kind, text in self._assets[file]):
                return True
        return any(self._has(inside, kinds, search) for inside in self.folders[folder])
