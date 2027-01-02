# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads packages in UDK's format: what is in them, and enough of it for a thumbnail. package.py writes them.

Only for Dummy Assets, which are neither encrypted nor compressed. Everything stays in Unreal space.
"""
import struct
from collections import namedtuple

import numpy as np

TAG = 0x9E2A83C1
HAS_STACK = 0x0200000000000000          # an object flag: there is the state of its script before its properties
COMPRESSED = 0x02 | 0x10 | 0x80         # flags of bulk data: zlib, LZO, LZX
ELSEWHERE = 0x01 | 0x20                 # the same: in another file, or not at all
MAX_BONES = 75
BLOCKS = {"PF_DXT1": 8, "PF_DXT3": 16, "PF_DXT5": 16, "PF_BC5": 16}         # bytes of 4 x 4 pixels
PIXELS = {"PF_A8R8G8B8": 4, "PF_G8": 1, "PF_V8U8": 2}                       # bytes of each
# Structs whose properties are stored without names
PACKED = {"Vector": "3f", "Rotator": "3i", "Color": "4B", "LinearColor": "4f", "Guid": "4I", "Vector2D": "2f",
          "Vector4": "4f", "Plane": "4f", "Quat": "4f", "Matrix": "16f", "Box": "6fB", "IntPoint": "2i"}
REFERENCES = {"ObjectProperty", "ComponentProperty", "ClassProperty", "InterfaceProperty"}

Entry = namedtuple("Entry", "kind name outer offset size flags")            # offset and size are 0 for imports
# positions, normals and UVs by vertex, triangles, the section of each triangle, and references to each section's material
Geometry = namedtuple("Geometry", "positions normals uvs triangles sections materials")


class BadPackage(Exception):
    pass


class _Cursor:
    def __init__(self, data, at, end=None):
        self.data, self.at, self.end = data, at, len(data) if end is None else min(end, len(data))

    def unpack(self, form):
        size = struct.calcsize("<" + form)
        if self.at + size > self.end:
            raise BadPackage("ends too early")
        values = struct.unpack_from("<" + form, self.data, self.at)
        self.at += size
        return values if len(values) > 1 else values[0]

    def skip(self, size):
        if size < 0 or self.at + size > self.end:
            raise BadPackage("ends too early")
        self.at += size

    def text(self):
        size = self.unpack("i")
        start = self.at
        self.skip(size if size >= 0 else -2 * size)
        if size < 0:
            return self.data[start:self.at - 2].decode("utf-16-le", "replace")
        return self.data[start:max(start, self.at - 1)].decode("latin-1")

    def array(self, kind, count):
        kind = np.dtype(kind)
        start = self.at
        if count < 0:
            raise BadPackage("ends too early")
        self.skip(kind.itemsize * count)
        return np.frombuffer(self.data, kind, count, start)


class Package:
    def __init__(self, title, data):
        """`title`: the file's name without .upk, which all full names in it start with."""
        self.title, self._data = title, data
        cursor = _Cursor(data, 0)
        tag, _, licensee, _ = cursor.unpack("I2Hi")
        if tag != TAG:
            raise BadPackage("not a package")
        cursor.text()
        cursor.skip(4)
        names, names_at, exports, exports_at, imports, imports_at = cursor.unpack("6i")
        cursor.skip(5 * 4 + 16)
        cursor.skip(3 * 4 * cursor.unpack("i"))
        cursor.skip(2 * 4)
        if cursor.unpack("i") or licensee:
            raise BadPackage("still compressed or encrypted")
        cursor.at = names_at
        self._names = []
        for _ in range(names):
            self._names.append(cursor.text())
            cursor.skip(8)
        cursor.at = imports_at
        self.imports = []
        for _ in range(imports):
            _, _, kind, kind_number, outer, name, number = cursor.unpack("7i")
            self.imports.append(Entry(self._name(kind, kind_number), self._name(name, number), outer, 0, 0, 0))
        cursor.at = exports_at
        rows = []
        for _ in range(exports):
            row = cursor.unpack("6iQ2ii")                               # and the number of net objects, after a flag
            cursor.skip(4 * cursor.unpack("i") + 20)
            rows.append(row)
        self.exports = []
        for kind, _, outer, name, number, _, flags, size, offset, _ in rows:
            if kind > exports or -kind > imports:
                raise BadPackage("damaged")
            kind = "Class" if not kind else self._name(*rows[kind - 1][3:5]) if kind > 0 else self.imports[-kind - 1].name
            self.exports.append(Entry(kind, self._name(name, number), outer, offset, size, flags))

    def _name(self, index, number):
        if not 0 <= index < len(self._names):
            raise BadPackage("damaged")
        return f"{self._names[index]}_{number - 1}" if number else self._names[index]

    def _read_name(self, cursor):
        return self._name(*cursor.unpack("2i"))

    def entry(self, reference):
        """What a reference to an object stands for, or None."""
        table = self.exports if reference > 0 else self.imports
        if abs(reference) > len(table):
            raise BadPackage("damaged")
        return table[abs(reference) - 1] if reference else None

    def path(self, reference):
        """The full name of an object, like Package.Group.Name."""
        names, at = [], reference
        while at:
            entry = self.entry(at)
            names.append(entry.name)
            if len(names) > 64:
                raise BadPackage("damaged")
            at = entry.outer
        return ".".join(([self.title] if reference > 0 else []) + names[::-1])

    def assets(self, kinds):
        """[(reference, class, full name)] of what the Content Browser shows, if its class is one of `kinds`."""
        found = []
        for i, entry in enumerate(self.exports):
            if entry.kind in kinds:
                outer = self.entry(entry.outer)
                if outer is None or outer.kind == "Package":            # not a part of something else
                    found.append((i + 1, entry.kind, self.path(i + 1)))
        return found

    # -------------------------------------------------------------- properties

    def properties(self, reference):
        """The properties of an export as {name: value}, and a cursor at what comes after them.

        References are numbers for entry(). An array is a cursor, because its type isn't stored."""
        entry = self.exports[reference - 1]
        for before in (4, 8):                                           # components have a number more
            cursor = _Cursor(self._data, entry.offset, entry.offset + entry.size)
            try:
                cursor.skip(before + (22 if entry.flags & HAS_STACK else 0))
                return self._properties(cursor), cursor
            except BadPackage as error:
                problem = error
        raise problem

    def _properties(self, cursor):
        found = {}
        while (name := self._read_name(cursor)) != "None":
            kind = self._read_name(cursor)
            size, _ = cursor.unpack("2i")
            struct_name = self._read_name(cursor) if kind in {"StructProperty", "ByteProperty"} else ""
            if kind == "BoolProperty":
                found[name] = bool(cursor.unpack("B"))
                continue
            if not kind.endswith("Property"):
                raise BadPackage("damaged")
            start = cursor.at
            if struct_name in PACKED:                                   # the engine ignores their size
                found[name] = cursor.unpack(PACKED[struct_name])
                continue
            cursor.skip(size)
            inner = _Cursor(self._data, start, start + size)
            if kind in REFERENCES or kind == "IntProperty":
                found[name] = inner.unpack("i")
            elif kind == "FloatProperty":
                found[name] = inner.unpack("f")
            elif kind == "NameProperty" or kind == "ByteProperty" and size == 8:
                found[name] = self._read_name(inner)
            elif kind == "StructProperty":
                found[name] = self._properties(inner)
            elif kind == "ArrayProperty":
                found[name] = inner
        return found

    def structs(self, cursor):
        """An array of structs, as a list of their properties."""
        return [self._properties(cursor) for _ in range(cursor.unpack("i"))] if cursor else []

    # -------------------------------------------------------------- what they look like

    def static_mesh(self, reference):
        _, cursor = self.properties(reference)
        cursor.skip(7 * 4 + 4 + 6 * 4)                                  # bounds, collision, and the box of the latter
        for _ in range(2):                                              # the tree for collision
            size, count = cursor.unpack("2i")
            cursor.skip(size * count)
        cursor.skip(4 + 16)
        if cursor.unpack("i") < 1:
            raise BadPackage("no level of detail")
        self._bulk(cursor)                                              # the mesh's source
        sections = []
        for _ in range(cursor.unpack("i")):
            material, _, _, _, first, count, _, _, _ = cursor.unpack("9i")
            cursor.skip(8 * cursor.unpack("i") + 1)
            sections.append((material, first // 3, count))
        cursor.skip(2 * 4 + 4)
        positions = cursor.array("<3f4", cursor.unpack("i"))
        uvs, _, _, full, stride, count = cursor.unpack("6i")
        rows = cursor.array(np.dtype((np.void, stride)), count) if count else np.empty(0, np.dtype((np.void, 8)))
        size, count = cursor.unpack("2i")
        cursor.skip(8 + size * count if count else 0)                   # colors
        cursor.skip(4)
        normals, uv = _corners(rows, 4, 8, uvs, full)
        return self._geometry(positions, normals, uv, self._indices(cursor), sections)

    def skeletal_mesh(self, reference):
        """In its reference pose."""
        _, cursor = self.properties(reference)
        cursor.skip(7 * 4)
        materials = cursor.array("<i4", cursor.unpack("i"))
        cursor.skip(6 * 4)
        cursor.skip((8 + 4 + 7 * 4 + 2 * 4 + 4) * cursor.unpack("i"))   # bones
        cursor.skip(4)
        if cursor.unpack("i") < 1:
            raise BadPackage("no level of detail")
        sections = []
        for _ in range(cursor.unpack("i")):
            material, _, first, count, _ = cursor.unpack("2h2iB")
            sections.append((int(materials[material]) if 0 <= material < len(materials) else 0, first // 3, count))
        cursor.skip(4 + 1)
        indices = self._indices(cursor)
        cursor.skip(2 * cursor.unpack("i"))
        for _ in range(cursor.unpack("i")):                             # the source of each section's vertices
            cursor.skip(4)
            cursor.skip(61 * cursor.unpack("i"))
            cursor.skip(68 * cursor.unpack("i"))
            cursor.skip(2 * cursor.unpack("i"))
            cursor.skip(3 * 4)
        cursor.skip(2 * 4)
        cursor.skip(cursor.unpack("i"))
        self._bulk(cursor)
        cursor.skip(4)
        uvs, full, _ = cursor.unpack("3i")
        cursor.skip(6 * 4)
        stride, count = cursor.unpack("2i")
        rows = cursor.array(np.dtype((np.void, stride)), count) if count else np.empty(0, np.dtype((np.void, 28)))
        positions = _columns(rows, 16, "<f4", 3)
        normals, uv = _corners(rows, 4, 28, uvs, full)
        return self._geometry(positions, normals, uv, indices, sections)

    @staticmethod
    def _indices(cursor):
        size, count = cursor.unpack("2i")
        return cursor.array("<u4" if size == 4 else "<u2", count).reshape(-1, 3).astype(np.int32)

    def _geometry(self, positions, normals, uvs, triangles, sections):
        section_of = np.zeros(len(triangles), np.int32)
        for i, (_, first, count) in enumerate(sections):
            section_of[first:first + count] = i
        if len(triangles) and triangles.max() >= min(len(positions), len(normals)):
            raise BadPackage("damaged")
        # Placeholders have triangles without an area
        a, b, c = (positions[triangles[:, i]] for i in range(3))
        real = np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-6 if len(triangles) else np.zeros(0, bool)
        return Geometry(positions, normals, uvs, triangles[real], section_of[real], [
            material for material, _, _ in sections])

    def reference_text(self, reference):
        """An object as UDK writes it, like StaticMesh'Package.Group.Name', or an empty string."""
        try:
            entry = self.entry(reference)
            return f"{entry.kind}'{self.path(reference)}'" if entry else ""
        except BadPackage:
            return ""

    @staticmethod
    def _bulk(cursor):
        """The bytes of bulk data, or nothing if they can't be read."""
        flags, _, size, _ = cursor.unpack("4i")
        if flags & ELSEWHERE:
            return b""
        start = cursor.at
        cursor.skip(max(size, 0))
        return b"" if flags & COMPRESSED else cursor.data[start:cursor.at]

    def texture(self, reference, most):
        """(height, width, 4) of uint8 as red, green, blue and alpha, or None. The largest version whose sides have at
        most `most` pixels, or the smallest."""
        properties, cursor = self.properties(reference)
        form = properties.get("Format", "PF_A8R8G8B8")
        self._bulk(cursor)
        chosen = None
        for _ in range(cursor.unpack("i")):
            data = self._bulk(cursor)
            width, height = cursor.unpack("2i")
            size = (width + 3) // 4 * ((height + 3) // 4) * BLOCKS[form] if form in BLOCKS else \
                width * height * PIXELS.get(form, 0)
            if size and len(data) >= size and (chosen is None or max(chosen[:2]) > most):
                chosen = width, height, data[:size]
        return chosen and _decode(form, *chosen)


def _columns(rows, offset, kind, count):
    """Some of the numbers in each row of bytes, as an array with a column for each."""
    kind = np.dtype(kind)
    data = np.frombuffer(rows.tobytes(), np.uint8).reshape(len(rows), rows.dtype.itemsize)
    return np.ascontiguousarray(data[:, offset:offset + count * kind.itemsize]).view(kind).reshape(len(rows), count)


def _corners(rows, normal_at, uv_at, uvs, full):
    """The normals and the first UVs of vertices."""
    normals = _columns(rows, normal_at, np.uint8, 3) / 127.5 - 1.0
    uv = _columns(rows, uv_at, "<f4" if full else "<f2", 2).astype(np.float32) if uvs > 0 else \
        np.zeros((len(rows), 2), np.float32)
    return normals.astype(np.float32), uv


# ------------------------------------------------------------------ pixels

def _decode(form, width, height, data):
    data = np.frombuffer(data, np.uint8)
    if form in BLOCKS:
        return _decode_blocks(form, width, height, data)
    image = np.full((height, width, 4), 255, np.uint8)
    data = data.reshape(height, width, PIXELS[form])
    if form == "PF_A8R8G8B8":
        image[:] = data[:, :, [2, 1, 0, 3]]
    elif form == "PF_G8":
        image[:, :, :3] = data
    else:
        image[:, :, :2] = data.view(np.int8).astype(np.int16) + 128     # a normal map
    return image


def _decode_blocks(form, width, height, data):
    across, down = (width + 3) // 4, (height + 3) // 4
    blocks = data.reshape(across * down, BLOCKS[form])
    pixels = np.full((across * down, 16, 4), 255, np.uint8)
    if form == "PF_BC5":
        pixels[:, :, 0], pixels[:, :, 1] = _levels(blocks[:, :8]), _levels(blocks[:, 8:])
    else:
        pixels[:, :, :3], clear = _block_colors(blocks[:, -8:], form == "PF_DXT1")
        if form == "PF_DXT1":
            pixels[:, :, 3][clear] = 0
        elif form == "PF_DXT5":
            pixels[:, :, 3] = _levels(blocks[:, :8])
        else:
            halves = blocks[:, :8]
            pixels[:, :, 3] = np.stack([halves & 15, halves >> 4], axis=2).reshape(-1, 16) * 17
    image = pixels.reshape(down, across, 4, 4, 4).swapaxes(1, 2).reshape(4 * down, 4 * across, 4)
    return image[:height, :width]


def _block_colors(blocks, can_be_clear):
    ends = np.ascontiguousarray(blocks[:, :4]).view("<u2").astype(np.int32)
    colors = np.stack([(ends >> 11) * 255 // 31, (ends >> 5 & 63) * 255 // 63, (ends & 31) * 255 // 31], axis=2)
    first, second = colors[:, 0], colors[:, 1]
    palette = np.stack([first, second, (2 * first + second) // 3, (first + 2 * second) // 3], axis=1)
    three = ends[:, 0] <= ends[:, 1] if can_be_clear else np.zeros(len(blocks), bool)
    palette[three, 2], palette[three, 3] = (first + second)[three] // 2, 0
    bits = np.ascontiguousarray(blocks[:, 4:]).view("<u4")
    chosen = bits >> np.arange(0, 32, 2, np.uint32) & 3
    return np.take_along_axis(palette, chosen[:, :, None].astype(np.intp), axis=1), three[:, None] & (chosen == 3)


def _levels(blocks):
    """16 values from 8 bytes: two of them, and for each pixel which one between them."""
    a, b = blocks[:, 0].astype(np.int32), blocks[:, 1].astype(np.int32)
    eight = [a, b, *((a * (7 - i) + b * i) // 7 for i in range(1, 7))]
    six = [a, b, *((a * (5 - i) + b * i) // 5 for i in range(1, 5)), np.zeros_like(a), np.full_like(a, 255)]
    palette = np.where((a > b)[:, None], np.stack(eight, axis=1), np.stack(six, axis=1))
    wide = np.zeros((len(blocks), 8), np.uint8)
    wide[:, :6] = blocks[:, 2:]
    chosen = wide.view("<u8") >> np.arange(0, 48, 3, np.uint64) & np.uint64(7)
    return np.take_along_axis(palette, chosen.astype(np.intp), axis=1)
