# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes Rocket League maps as uncompressed UE3 packages (version 868, what UDK 2015 saves).

Knows nothing about Blender. Everything here is in Unreal space: left-handed, Z up, 1 unit = 1 cm,
rotators as (pitch, yaw, roll) with 65536 to a full turn.

A package is a list of names, a list of imports (objects in other packages, referred to by name)
and a list of exports (objects stored here). References are 0 for none, +N for export N and -N for
import N. An object is its NetIndex, its properties that differ from the class defaults, and then
native data whose layout depends on the class.
"""
import hashlib
import struct

import numpy as np

from .classes import GameMaterial, GameMesh, GameTexture, Material, Reference, Surface, Texture
from .definitions import (ACTOR, ARCHETYPE, ASSET, BALL_FOLDER, BOOSTS, BOX_CORNERS, BOX_DIRECTIONS, BOX_LIGHTMASS,
                              BOX_SIDES, BOX_SIDE_AXES, EDITOR_ACTOR, EDITOR_INNER, EDITOR_ONLY, INNER,
                              LIGHTING_CHANNELS, MATERIAL, MAX_LEAF_TRIANGLES, MAX_UV_CHANNELS, MESH_ACTORS,
                              PARENT_MATERIALS, PHYSX_DATA_VERSION, RAW_TRIANGLE, SCALAR, STREAMED, TEXTURE, VECTOR,
                              VOLUME_FLAGS)

pack = struct.pack


# ------------------------------------------------------------------ package

def _fstring(text):
    if not text:
        return pack("<i", 0)
    try:
        return pack("<i", len(text) + 1) + text.encode("latin-1") + b"\0"
    except UnicodeEncodeError:                          # a negative length means two bytes per character
        data = text.encode("utf-16-le") + b"\0\0"
        return pack("<i", -(len(data) // 2)) + data


class _Package:
    def __init__(self):
        self._names, self._imports, self._import_refs, self._exports = {}, [], {}, []
        self._guid_count = 0
        self.levels = []                                                # names of the packages of streamed levels

    # -- names

    def name(self, text):
        """A name is an index and a number: Wall_2 is stored as ("Wall", 3)."""
        base, _, tail = text.rpartition("_")
        number = 0
        if base and tail.isdigit() and str(int(tail)) == tail and len(tail) < 9:
            text, number = base, int(tail) + 1
        return pack("<2i", self._names.setdefault(text, len(self._names)), number)

    # -- objects

    def import_(self, *path):
        """path: (class package, class, name) from the outermost package inwards. Returns a reference."""
        outer = 0
        for class_package, class_name, name in path:
            key = (outer, class_name, name)
            if key not in self._import_refs:
                self._imports.append(self.name(class_package) + self.name(class_name)
                                     + pack("<i", outer) + self.name(name))
                self._import_refs[key] = -len(self._imports)
            outer = self._import_refs[key]
        return outer

    def class_(self, package, name):
        return self.import_(("Core", "Package", package), ("Core", "Class", name))

    def default(self, package, owner, component_class, component, component_package="Engine"):
        """A component in a class's defaults, which placed components inherit from."""
        return self.import_(("Core", "Package", package), (package, owner, f"Default__{owner}"),
                            (component_package, component_class, component))

    def asset(self, path, *objects):
        """Something in one of the game's packages. path: "Package.Group.Subgroup", objects: as in import_."""
        return self.import_(*(("Core", "Package", part) for part in path.split(".")), *objects)

    def name_of(self, ref):
        """The name that an object was exported with."""
        return self._exports[ref - 1]["text"]

    def assets(self):
        """The names, in lower case, of what is outside the level so far."""
        return {entry["text"].lower() for entry in self._exports if entry["outer"] == 0}

    def export(self, class_ref, outer, name, flags, archetype=0):
        """Reserve an object, so others can refer to it before its contents are known."""
        self._exports.append({"class": class_ref, "outer": outer, "name": self.name(name), "text": name, "flags": flags,
                              "archetype": archetype, "body": None, "net_index": 0, "bulk": []})
        return len(self._exports)

    def _fill(self, ref, prefix, props, native, bulk=()):
        body = prefix + pack("<i", 0) + b"".join(props) + self.name("None")
        self._exports[ref - 1].update(body=body + native, net_index=len(prefix),
                                      bulk=[len(body) + at for at in bulk])

    def fill_object(self, ref, props=(), native=b"", bulk=()):
        """`bulk`: where in `native` the bulk data headers are; their file offsets are filled in later."""
        self._fill(ref, b"", props, native, bulk)

    def fill_component(self, ref, props=(), native=b""):
        self._fill(ref, pack("<i", 0), props, native)

    def fill_actor(self, ref, props=(), native=b""):
        cls = self._exports[ref - 1]["class"]
        #            node, state node, probe mask, latent action, state stack, offset
        self._fill(ref, pack("<2iIHii", cls, cls, 0xFFFFFFFF, 0, 0, -1), props, native)

    # -- properties

    def value(self, kind, value, refer):
        """(property type, its extra data, the value as bytes) for a type of kismet_nodes.json."""
        if isinstance(kind, dict):
            if "array" in kind:
                encoded = [self.value(kind["array"], item, refer) for item in value]
                return "ArrayProperty", b"", pack("<i", len(encoded)) + b"".join(data for _, _, data in encoded)
            if "struct" in kind:
                data = b"".join(self.setting(*item, refer) for item in value) + self.name("None")
                return "StructProperty", self.name(kind["struct"]), data
            if "enum" in kind:
                return "ByteProperty", self.name(kind["enum"]), self.name(value)
            return "ObjectProperty", b"", pack("<i", refer(value))
        if kind == "bool":
            return "BoolProperty", pack("<B", value), b""                       # the value is in the tag
        if kind == "byte":
            return "ByteProperty", self.name("None"), pack("<B", value)
        if kind in ("int", "float"):
            return kind.title() + "Property", b"", pack("<i" if kind == "int" else "<f", value)
        if kind == "string":
            return "StrProperty", b"", _fstring(value)
        if kind == "name":
            return "NameProperty", b"", self.name(value or "None")
        if kind == "color":
            r, g, b, a = (min(max(round(c * 255), 0), 255) for c in value)
            return "StructProperty", self.name("Color"), bytes((b, g, r, a))
        if kind == "rotator":                                                   # degrees
            return "StructProperty", self.name("Rotator"), pack("<3i", *(round(c * 65536 / 360) for c in value))
        struct_name = {"vector": "Vector", "vector2d": "Vector2D", "linearcolor": "LinearColor"}[kind]
        return "StructProperty", self.name(struct_name), pack(f"<{len(value)}f", *value)

    def setting(self, name, kind, value, refer):
        kind, extra, data = self.value(kind, value, refer)
        return self._tag(name, kind, data, extra)

    def _tag(self, name, kind, value, extra=b"", index=0):
        return self.name(name) + self.name(kind) + pack("<2i", len(value), index) + extra + value

    def bool(self, name, value):
        return self._tag(name, "BoolProperty", b"", pack("<B", bool(value)))    # the value is in the tag

    def byte(self, name, value):
        return self._tag(name, "ByteProperty", pack("<B", value), self.name("None"))

    def enum(self, name, kind, value):
        return self._tag(name, "ByteProperty", self.name(value), self.name(kind))

    def int(self, name, value):
        return self._tag(name, "IntProperty", pack("<i", value))

    def float(self, name, value, index=0):
        return self._tag(name, "FloatProperty", pack("<f", value), index=index)

    def object(self, name, ref):
        return self._tag(name, "ObjectProperty", pack("<i", ref))

    def objects(self, name, refs):
        return self.array(name, len(refs), pack(f"<{len(refs)}i", *refs))

    def array(self, name, count, data):
        return self._tag(name, "ArrayProperty", pack("<i", count) + data)

    def string(self, name, value):
        return self._tag(name, "StrProperty", _fstring(value))

    def name_(self, name, value):
        return self._tag(name, "NameProperty", self.name(value))

    def struct(self, name, kind, value):
        """`value`: packed bytes for the simple structs, a list of properties for the others."""
        if not isinstance(value, bytes):
            value = b"".join(value) + self.name("None")
        return self._tag(name, "StructProperty", value, self.name(kind))

    def vector(self, name, value):
        return self.struct(name, "Vector", pack("<3f", *value))

    def rotator(self, name, value):
        return self.struct(name, "Rotator", pack("<3i", *value))

    def guid(self, name):
        return self.struct(name, "Guid", self.new_guid())

    def lighting_channels(self, *names):
        return self.struct("LightingChannels", "LightingChannelContainer",
                           [self.bool(n, True) for n in ("bInitialized", *names)])

    def known_guid(self, name, text):
        return self.struct(name, "Guid", pack("<4I", *(int(part, 16) for part in text.split("-"))))

    def new_guid(self):
        """Unique within the map, but the same every time the same map is written."""
        self._guid_count += 1
        return hashlib.md5(b"%d %d" % (self._guid_count, len(self._names))).digest()

    # -- file

    def _summary(self, size, offsets, guid):
        names, imports, exports, depends = offsets
        return b"".join([
            pack("<I2Hi", 0x9E2A83C1, 868, 0, size), _fstring("None"),
            pack("<I", 0x00020001),                                     # allow download, contains map
            pack("<7i", len(self._names), names, len(self._exports), exports,
                 len(self._imports), imports, depends),
            pack("<4i", size, 0, 0, 0),                                 # guid tables and thumbnails: none
            guid, pack("<4i", 1, len(self._exports), len(self._names), len(self._exports)),
            pack("<2i", 12791, 0), pack("<2i", 0, 0),                   # engine, cooker; not compressed
            guid[:4], pack("<i", len(self.levels)), *map(_fstring, self.levels), pack("<i", 0)])

    def to_bytes(self):
        names = b"".join(_fstring(n) + pack("<Q", 0x0007001000000000) for n in self._names)
        imports = b"".join(self._imports)
        start = len(self._summary(0, (0, 0, 0, 0), bytes(16)))
        at_imports = start + len(names)
        at_exports = at_imports + len(imports)
        at_depends = at_exports + 68 * len(self._exports)
        depends = pack("<i", 0) * len(self._exports)
        size = at_depends + len(depends)

        table, bodies, offset = [], [], size
        for index, e in enumerate(self._exports):
            body = bytearray(e["body"])
            struct.pack_into("<i", body, e["net_index"], index)
            for at in e["bulk"]:
                struct.pack_into("<i", body, at + 12, offset + at + 16)     # the payload's file offset
            table.append(pack("<3i", e["class"], 0, e["outer"]) + e["name"]
                         + pack("<iQ2iIi", e["archetype"], e["flags"], len(body), offset, 0, 0) + bytes(20))
            bodies.append(bytes(body))
            offset += len(body)
        rest = b"".join([names, imports, *table, depends, *bodies])
        guid = hashlib.md5(rest).digest()
        return self._summary(size, (start, at_imports, at_exports, at_depends), guid) + rest


# ------------------------------------------------------------------ static meshes

def _bulk_array(element_size, data):
    return pack("<2i", element_size, len(data) // element_size) + data


def _packed_normals(vectors, w):
    out = np.empty((len(vectors), 4), np.uint8)
    out[:, :3] = np.clip(vectors * 127.5 + 127.5, 0, 255)               # truncated, as UDK does
    out[:, 3] = w
    return out


def _collision_tree(positions, triangles):
    """Compact kDOP tree: returns (nodes, the triangles' indices in leaf order).

    A complete binary tree that halves the triangles, along the axis they spread most on, until a
    leaf holds at most 5. Leaves aren't stored. A node has one byte per side of its box (3 mins, 3
    maxs): at most one child is inset there, 128+q for the first and 127-q for the second, by q/127
    of the box's size. Rounding down keeps boxes slightly too big. A zeroed spare ends the array.
    """
    corners = positions[triangles].astype(np.float64)
    low, high, centers = corners.min(axis=1), corners.max(axis=1), corners.mean(axis=1)
    leaves = 1
    while leaves * MAX_LEAF_TRIANGLES < len(triangles):
        leaves *= 2
    nodes = np.zeros((leaves, 6), np.uint8)
    order = []

    def visit(node, ids, box):
        if node >= leaves - 1:
            order.append(ids)
            return
        spread = centers[ids]
        axis = int(np.argmax(spread.max(axis=0) - spread.min(axis=0)))
        ids = ids[np.argsort(spread[:, axis], kind="stable")]
        half = (len(ids) + 1) // 2
        halves = ids[:half], ids[half:]
        exact = [(low[h].min(axis=0), high[h].max(axis=0)) for h in halves]
        children = [[box[0].copy(), box[1].copy()] for _ in halves]
        for k in range(3):
            size = box[1][k] - box[0][k]
            for side in (0, 1):
                if size <= 0:
                    nodes[node, side * 3 + k] = 1                       # flat: any inset is zero
                    continue
                insets = [abs(e[side][k] - box[side][k]) for e in exact]
                child = 0 if insets[0] >= insets[1] else 1
                q = max(0, int(insets[child] / size * 127) - 1)
                nodes[node, side * 3 + k] = 128 + q if child == 0 else 127 - q
                children[child][side][k] += (1 - 2 * side) * size * q / 127
        for c in (0, 1):
            visit(2 * node + 1 + c, halves[c], children[c])

    visit(0, np.arange(len(triangles)), (low.min(axis=0), high.max(axis=0)))
    return nodes, np.concatenate(order)


def _streaming_factor(positions, uv, triangles):
    """World units per unit of UV, the way UDK picks it: the lower quartile over all triangles."""
    corners, coords = positions[triangles].astype(np.float64), uv[triangles].astype(np.float64)
    world = np.linalg.norm(corners[:, 1:] - corners[:, :1], axis=2)     # the two edges at the first corner
    texture = np.linalg.norm(coords[:, 1:] - coords[:, :1], axis=2)
    mapped = texture.prod(axis=1) > 1e-16
    if not mapped.any():
        return 0.0
    ratios = np.sort((world[mapped] / texture[mapped]).max(axis=1))[::-1]
    return float(ratios[int(len(ratios) * 0.75)])


def _static_mesh(mesh, guid, body=0, looks=()):
    """Native data of a StaticMesh, and where in it the bulk data header is. `looks`: references of the materials, if
    the mesh itself should have them."""
    positions, triangles = mesh.positions.astype("<f4"), mesh.triangles
    count, uvs = len(positions), mesh.uvs[:MAX_UV_CHANNELS]
    low, high = positions.min(axis=0), positions.max(axis=0)
    center = (low + high) / 2
    radius = float(np.linalg.norm(positions - center, axis=1).max())
    materials = np.repeat(np.arange(len(mesh.sections)), mesh.sections)
    nodes, order = _collision_tree(positions, triangles)
    tree = np.column_stack([triangles, materials])[order].astype("<u2")

    raw = np.zeros(len(triangles), RAW_TRIANGLE)
    raw["positions"] = positions[triangles]
    for channel, uv in enumerate(uvs):
        raw["uvs"][:, :, channel] = uv[triangles]
    raw["colors"] = 255 if mesh.colors is None else mesh.colors[triangles].reshape(-1, 12)
    raw["num_uvs"], raw["explicit_normals"] = len(uvs), 1
    raw["tangent_z"], raw["material"] = mesh.normals[triangles], materials
    raw = raw.tobytes()

    out = [
        pack("<7f", *center, *((high - low) / 2), radius),
        pack("<i", body),                                               # none if it collides per triangle
        pack("<6f", *low, *high), _bulk_array(6, nodes.tobytes()), _bulk_array(8, tree.tobytes()),
        pack("<i", 18), bytes(16),                                      # version, unused
        pack("<i", 1)]                                                  # one level of detail
    bulk_at = sum(map(len, out))
    out += [pack("<I3i", 0, len(triangles), len(raw), 0), raw, pack("<i", len(mesh.sections))]
    first = 0
    for index, size in enumerate(mesh.sections):
        used = triangles[first:first + size]
        # material (normally left to the components), collision x2, shadows, first index, triangles, vertex range, index
        out.append(pack("<9i", looks[index] if looks else 0, 1, 1, 1, first * 3, size, used.min(), used.max(), index))
        out.append(pack("<3iB", 1, first * 3, size, 0))                 # one fragment: all of it
        first += size

    stride = 8 + 4 * len(uvs)
    vertices = np.empty((count, stride), np.uint8)
    vertices[:, 0:4] = _packed_normals(mesh.tangents, 128)
    vertices[:, 4:8] = _packed_normals(mesh.normals, np.where(mesh.binormal_signs > 0, 255, 0))
    for channel, uv in enumerate(uvs):
        halves = np.ascontiguousarray(uv.astype("<f2"))
        vertices[:, 8 + 4 * channel:12 + 4 * channel] = halves.view(np.uint8).reshape(count, 4)
    colors = pack("<2i", 0, 0) if mesh.colors is None else (
        pack("<2i", 4, count) + _bulk_array(4, mesh.colors.astype(np.uint8).tobytes()))
    out += [pack("<2i", 12, count), _bulk_array(12, positions.tobytes()),
            pack("<4i", len(uvs), stride, count, 0), _bulk_array(stride, vertices.tobytes()),
            colors, pack("<i", count)]

    edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    edges = np.unique(np.sort(edges, axis=1), axis=0)
    # Only used by tessellated materials: corners, edges, corners again.
    adjacency = triangles[:, [0, 1, 2, 0, 1, 1, 2, 2, 0, 0, 1, 2]]
    out += [_bulk_array(2, i.astype("<u2").tobytes()) for i in (triangles, edges, adjacency)]

    factors = [_streaming_factor(positions, uv, triangles) for uv in uvs]
    out += [pack("<i", 1), bytes(24), guid, pack("<2i", 3, 4),
            pack("<4f", *(factors + [0.0] * 4)[:4]), pack("<3i", 1, 0, 0)]
    return b"".join(out), bulk_at


# ------------------------------------------------------------------ the map

def _empty_model(ref, polys, linked, guid):
    """Native data of a BSP model with nothing in it. Linked is set on the builder brush only."""
    return b"".join([
        bytes(28), pack("<6i", 12, 0, 12, 0, 64, 0), pack("<4i", ref, 0, 24, 0), pack("<3i", 4, 0, polys),
        pack("<4i", 4, 0, 4, 0), pack("<2i", 1, linked), pack("<2i", 4, 0), pack("<3i", 0, 36, 0),
        guid, pack("<i", 0)])


def _box_sides(extent):
    """The shape of a box for _brush_model. `extent` is half its size."""
    return BOX_CORNERS * np.array(extent, np.float64), BOX_SIDES, BOX_DIRECTIONS, BOX_SIDE_AXES


def _convex_sides(vertices, triangles):
    """The same for a convex shape: its triangles joined into flat sides."""
    vertices, sides, directions = np.asarray(vertices, np.float64), [], []
    normals, triangles, sizes = _outwards(vertices, triangles)
    left = normals.any(axis=1)
    while left.any():
        normal = normals[np.where(left, sizes, 0).argmax()]     # the largest triangle has the most exact one
        same = left & (normals @ normal > 1 - 1e-5)
        left &= ~same
        corners = np.unique(triangles[same])
        # Two directions in the plane of the side, that make a right-handed system with its normal
        u = np.cross(normal, np.eye(3)[np.abs(normal).argmin()])
        u /= np.linalg.norm(u)
        v = np.cross(normal, u)
        around = vertices[corners] - vertices[corners].mean(axis=0)
        sides.append(corners[np.argsort(np.arctan2(around @ v, around @ u))].tolist())
        directions += [normal, u, v]
    return vertices, sides, np.array(directions), [(3 * i, 3 * i + 1, 3 * i + 2) for i in range(len(sides))]


def _brush_model(ref, polys, shape, guid):
    """Native data of the Model of a convex brush, and of its Polys.

    `shape`: the corners, the corners of each side, directions, and for each side which of them are its normal and
    the U and V of its texture."""
    corners, sides, directions, side_axes = shape
    vectors = lambda values: np.asarray(values, "<f4").tobytes()
    normals = [directions[axes[0]] for axes in side_axes]
    distances = [float((corners[list(side)] @ normal).max()) for side, normal in zip(sides, normals)]
    low, high = corners.min(axis=0), corners.max(axis=0)
    center, last = (low + high) / 2, len(sides) - 1
    first = np.cumsum([0, *map(len, sides)]).tolist()

    nodes = b"".join(
        pack("<4f3i2Hi4i4B2i", *normal, distance, first[i], i, 0, 0, 0, 0, i + 1 if i < last else -1, -1, -1, -1,
             0, 0, len(sides[i]), 0, -1, -1) for i, (normal, distance) in enumerate(zip(normals, distances)))
    surfaces = b"".join(
        pack("<iI6i4ff2i", 0, VOLUME_FLAGS, side[0], *axes, -1, 0, *normal, distance, 32.0, 3, 0)
        for side, axes, normal, distance in zip(sides, side_axes, normals, distances))
    vertices = b"".join(pack("<2i4f", corner, -1, 0, 0, 0, 0) for side in sides for corner in side)
    hull = pack(f"<{len(sides) + 1}i", *range(len(sides)), -1) + vectors([low, high])
    model = b"".join([
        pack("<7f", *center, *((high - low) / 2), float(np.linalg.norm(corners - center, axis=1).max())),
        _bulk_array(12, vectors(directions)), _bulk_array(12, vectors(corners)), _bulk_array(64, nodes),
        pack("<2i", ref, len(sides)), surfaces, _bulk_array(24, vertices), pack("<3i", 4, 0, polys),
        _bulk_array(4, hull), pack("<2i", 4, 0), pack("<2i", 1, 0), pack("<2i", 4, 0), pack("<3i", 8, 36, 0),
        guid, pack("<i", 1), BOX_LIGHTMASS])

    def polygons(none):
        """`none`: the name None, which only the package can encode."""
        return pack("<3i", len(sides), len(sides), polys) + b"".join(b"".join([
            vectors(corners[side[0]]), vectors(directions[list(axes)]), pack("<i", len(side)),
            vectors(corners[list(side)]),
            pack("<Ii", VOLUME_FLAGS, 0), none, pack("<3i", 0, i, -1), pack("<fi", 32.0, 3), BOX_LIGHTMASS, none])
            for i, (side, axes) in enumerate(zip(sides, side_axes)))
    return model, polygons


def _box_collision(p, extent):
    """The BrushAggGeom property for the same box: one convex shape, with what PhysX and Unreal look up in it."""
    corners = BOX_CORNERS[[1, 7, 6, 2, 3, 5, 4, 0]] * np.array(extent, np.float64)
    triangles = [7, 2, 1, 7, 0, 2, 3, 7, 4, 3, 0, 7, 3, 2, 0, 3, 6, 2,
                 5, 3, 4, 5, 6, 3, 6, 1, 2, 6, 5, 1, 5, 7, 1, 5, 4, 7]
    # Planes are stored W first. Here they hold the corners' coordinates, 4 corners at a time.
    grouped = corners.reshape(2, 4, 3).transpose(0, 2, 1)[:, :, [3, 0, 1, 2]]
    faces = np.array([(1, 0, 0), (0, -1, 0), (0, 0, 1), (-1, 0, 0), (0, 1, 0), (0, 0, -1)], np.float64)
    planes = np.column_stack([np.abs(faces) @ np.array(extent), faces])
    floats = lambda name, values: p.array(name, len(values), np.asarray(values, "<f4").tobytes())
    shape = b"".join([
        floats("VertexData", corners), floats("PermutedVertexData", grouped.reshape(6, 4)),
        p.array("FaceTriData", 36, pack("<36i", *triangles)),
        floats("EdgeDirections", [(0, 0, 1), (0, 1, 0), (1, 0, 0)]), floats("FaceNormalDirections", faces[:3]),
        floats("FacePlaneData", planes),
        p.struct("ElemBox", "Box", pack("<6fB", *(-e for e in extent), *extent, 1)), p.name("None")])
    return p.struct("BrushAggGeom", "KAggregateGeom", [p.array("ConvexElems", 1, shape)])


def _distinct(directions, signed):
    """Without those that are the same, or opposite if not `signed`."""
    kept = np.empty((0, 3))
    for direction in directions:
        along = kept @ direction
        if not np.any((along if signed else np.abs(along)) > 1 - 1e-5):
            kept = np.vstack([kept, direction])
    return kept


def _outwards(vertices, triangles):
    """For the triangles of a convex shape, which may face either way: their normals, which point outwards or are 0 if
    there is no area, the triangles the way UDK has them, facing inwards, and twice their areas."""
    a, b, c = (vertices[triangles[:, k]] for k in range(3))
    normals = np.cross(b - a, c - a)
    size = np.linalg.norm(normals, axis=1)
    inwards = np.einsum("ij,ij->i", normals, a - vertices.mean(axis=0)) < 0
    triangles = np.where(inwards[:, None], triangles, triangles[:, ::-1])
    normals = np.where(inwards[:, None], -normals, normals) / np.maximum(size, 1e-12)[:, None]
    normals[size <= 1e-3] = 0
    return normals, triangles, size


def _convex_shape(p, vertices, triangles):
    """An element of ConvexElems. `triangles` may face either way."""
    vertices = np.asarray(vertices, np.float64)
    normals, triangles, _ = _outwards(vertices, triangles)
    solid = normals.any(axis=1)
    faces = _distinct(normals[solid], signed=True)

    sides = {}                                                  # {edge: the normals beside it}
    for triangle, normal in zip(triangles[solid], normals[solid]):
        for k in range(3):
            sides.setdefault(tuple(sorted((triangle[k], triangle[k - 1]))), []).append(normal)
    edges = np.array([vertices[one] - vertices[other] for (one, other), beside in sides.items()
                      if len(beside) != 2 or beside[0] @ beside[1] < 1 - 1e-5])
    edges /= np.linalg.norm(edges, axis=1)[:, None]

    # Planes are stored W first. Here they hold the vertices' coordinates, 4 vertices at a time.
    padded = np.vstack([vertices, np.repeat(vertices[-1:], -len(vertices) % 4, axis=0)])
    grouped = padded.reshape(-1, 4, 3).transpose(0, 2, 1)[:, :, [3, 0, 1, 2]].reshape(-1, 4)
    planes = np.column_stack([(vertices @ faces.T).max(axis=0), faces])
    floats = lambda name, values: p.array(name, len(values), np.asarray(values, "<f4").tobytes())
    return b"".join([
        floats("VertexData", vertices), floats("PermutedVertexData", grouped),
        p.array("FaceTriData", triangles.size, triangles.astype("<i4").tobytes()),
        floats("EdgeDirections", _distinct(edges, signed=False)),
        floats("FaceNormalDirections", _distinct(faces, signed=False)), floats("FacePlaneData", planes),
        p.struct("ElemBox", "Box", pack("<6fB", *vertices.min(axis=0), *vertices.max(axis=0), 1)), p.name("None")])


def _body_setup(p, mesh, mesh_ref):
    """The simple collision of a mesh, for what can't collide per triangle."""
    ref = p.export(p.class_("Engine", "RB_BodySetup"), mesh_ref, "RB_BodySetup_0", INNER)
    shapes = []
    if mesh.sphere:
        center, radius = mesh.sphere
        shapes.append(p.array("SphereElems", 1, b"".join([
            # A Matrix without a turn, and then the center, each plane with W first
            p.struct("TM", "Matrix", pack("<16f", 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 1, *center)),
            p.float("Radius", radius), p.bool("bNoRBCollision", False), p.bool("bPerPolyShape", False),
            p.name("None")])))
    if mesh.hulls:
        shapes.append(p.array("ConvexElems", len(mesh.hulls), b"".join(
            _convex_shape(p, *hull) for hull in mesh.hulls)))
    heavy = [p.bool("bEnableContinuousCollisionDetection", True), p.float("MassScale", 5000.0)] if mesh.heavy else []
    p.fill_object(ref, [
        *heavy, p.int("PreCachedPhysDataVersion", PHYSX_DATA_VERSION),
        p.struct("AggGeom", "KAggregateGeom", shapes)],
        pack("<i", 0))                                          # cooked PhysX data: none
    return ref


def _points(p, level, points, after):
    """Points in space, and those that can move, which are path nodes. Returns their references, and only those of
    path nodes. Like player spawns, these are links in a chain. `after`: what follows them there"""
    kinds = [("Engine", "PathNode_Dynamic") if point.moves else ("tagame", "PointInSpace_TA") for point in points]
    actors = [p.export(p.class_(*kind), level, f"{kind[1]}_{i}", ACTOR) for i, kind in enumerate(kinds)]
    chain = [ref for ref, point in zip(actors, points) if point.moves] + [after]
    for i, (point, ref, kind) in enumerate(zip(points, actors, kinds)):
        node, collision = [], []
        if point.moves:
            cylinder = p.export(p.class_("Engine", "CylinderComponent"), ref, f"CylinderComponent_{i}", INNER,
                                p.default(*kind, "CylinderComponent", "CollisionCylinder"))
            p.fill_component(cylinder, [p.object("ReplacementPrimitive", 0), p.lighting_channels("Dynamic")])
            node = [p.bool("bPathsChanged", True), p.object("nextNavigationPoint", chain[chain.index(ref) + 1]),
                    p.object("CylinderComponent", cylinder), p.guid("NavGuid")]
            collision = [p.object("CollisionComponent", cylinder)]
        if point.animated:
            node.append(p.enum("Physics", "EPhysics", "PHYS_Interpolating"))
        p.fill_actor(ref, [*node, p.vector("Location", point.location), p.rotator("Rotation", point.rotation),
                           p.name_("Tag", kind[1]), *collision])
    return actors, chain[:-1]


def _cameras(p, level, cameras):
    """Each has a model and lines that show what it sees, both only in UDK."""
    actors = []
    for i, camera in enumerate(cameras):
        actors.append(p.export(p.class_("Engine", "CameraActor"), level, f"CameraActor_{i}", ACTOR))
        lines, model = (p.export(p.class_("Engine", cls), actors[-1], f"{cls}_{i}", EDITOR_INNER,
                                 p.default("Engine", "CameraActor", cls, name))
                        for cls, name in (("DrawFrustumComponent", "DrawFrust0"), ("StaticMeshComponent", "CamMesh0")))
        shared = [p.object("ReplacementPrimitive", 0), p.lighting_channels("Dynamic")]
        p.fill_component(lines, [p.float("FrustumAngle", camera.angle), p.float("FrustumAspectRatio", 16 / 9),
                                 p.float("FrustumStartDist", 10.0), *shared])
        p.fill_component(model, [
            p.object("StaticMesh", p.asset("EditorMeshes", ("Engine", "StaticMesh", "MatineeCam_SM"))), *shared],
            pack("<i", 0))
        p.fill_actor(actors[-1], [
            p.float("FOVAngle", camera.angle), p.object("DrawFrustum", lines), p.object("MeshComp", model),
            p.vector("Location", camera.location), p.rotator("Rotation", camera.rotation),
            p.name_("Tag", "CameraActor")])
    return actors


def _cube_captures(p, level, captures):
    """Each has a ball that shows the picture, only in UDK."""
    def asset(kind, path):
        package, _, name = path.rpartition(".")
        return p.asset(package, ("Engine", kind, name))

    kind, actors = "SceneCaptureCubeMapActor", []
    for i, capture in enumerate(captures):
        actors.append(p.export(p.class_("Engine", kind), level, f"{kind}_{i}", ACTOR))
        ball, picture = (p.export(p.class_("Engine", cls), actors[-1], f"{cls}_{i}", INNER,
                                  p.default("Engine", kind, cls, cls + "0"))
                         for cls in ("StaticMeshComponent", "SceneCaptureCubeMapComponent"))
        p.fill_component(ball, [p.objects("Materials", [0]), p.object("ReplacementPrimitive", 0),
                                p.lighting_channels("Dynamic")], pack("<i", 0))
        chain = asset("PostProcessChain", capture.post_process) if capture.post_process else 0
        p.fill_component(picture, [
            p.object("TextureTarget", asset("TextureRenderTargetCube", capture.target)),
            p.float("NearPlane", capture.near_plane), p.float("FarPlane", capture.far_plane),
            *([p.float("MaxCaptureTime", capture.max_time)] if capture.max_time else []),
            p.bool("bEnablePostProcess", True), p.bool("bEnableFog", True), p.float("FrameRate", capture.frame_rate),
            *([p.object("PostProcess", chain)] if chain else [])])
        p.fill_actor(actors[-1], [p.object("StaticMesh", ball), p.object("SceneCapture", picture),
                                  p.vector("Location", capture.location), p.name_("Tag", kind)])
    return actors


def _fogs(p, level, fogs):
    kind, actors = "ExponentialHeightFog", []
    for i, fog in enumerate(fogs):
        actors.append(p.export(p.class_("Engine", kind), level, f"{kind}_{i}", ACTOR))
        component = p.export(p.class_("Engine", kind + "Component"), actors[-1], f"{kind}Component_{i}", INNER,
                             p.default("Engine", kind, kind + "Component", "HeightFogComponent0"))

        def number(name, value, default):
            return [p.float(name, value)] if abs(value - default) > 1e-6 else []

        def color(name, value, default):
            return [p.struct(name, "Color", bytes([*reversed(value), 0]))] if tuple(value) != default else []

        p.fill_component(component, [
            *([] if fog.enabled else [p.bool("bEnabled", False)]), p.float("FogHeight", fog.location[2]),
            *number("FogDensity", fog.density, 0.02), *number("FogHeightFalloff", fog.falloff, 0.2),
            *number("FogMaxOpacity", fog.max_opacity, 1.0), *number("StartDistance", fog.start_distance, 0.0),
            *number("LightTerminatorAngle", fog.angle, 45.0),
            *number("OppositeLightBrightness", fog.opposite_brightness, 0.2),
            *color("OppositeLightColor", fog.opposite_color, (177, 208, 255)),
            *number("LightInscatteringBrightness", fog.brightness, 1.0),
            *color("LightInscatteringColor", fog.color, (245, 212, 41))])
        p.fill_actor(actors[-1], [p.object("Component", component), p.vector("Location", fog.location),
                                  p.name_("Tag", kind)])
    return actors


def _emitters(p, level, emitters):
    actors = []
    for i, emitter in enumerate(emitters):
        actors.append(p.export(p.class_("Engine", "Emitter"), level, f"Emitter_{i}", ACTOR))
        kind = "ParticleSystemComponent"
        component = p.export(p.class_("Engine", kind), actors[-1], f"{kind}_{i}", INNER,
                             p.default("Engine", "Emitter", kind, kind + "0"))
        path, _, name = emitter.template.rpartition(".")
        p.fill_component(component, [
            p.object("Template", p.asset(path, ("Engine", "ParticleSystem", name))),
            p.object("ReplacementPrimitive", 0), p.lighting_channels("Dynamic")])
        props = [p.object(kind, component), p.vector("Location", emitter.location)]
        if any(emitter.rotation):
            props.append(p.rotator("Rotation", emitter.rotation))
        if any(abs(s - 1) > 1e-6 for s in emitter.scale):
            props.append(p.vector("DrawScale3D", emitter.scale))
        p.fill_actor(actors[-1], [*props, p.name_("Tag", "Emitter")])
    return actors


def _world_look(p, world):
    """What the map has instead of the defaults of PostProcessSettings."""
    white = 1.0, 1.0, 1.0
    return [
        *([] if world.bloom else [p.bool("bEnableBloom", False)]),
        *(p.float(name, value) for name, value in (
            ("Bloom_Scale", world.bloom_scale), ("Bloom_Threshold", world.bloom_threshold)) if value != 1.0),
        *([p.struct("Bloom_Tint", "Color", bytes([*reversed(world.bloom_tint), 255]))]              # B, G, R, A
          if tuple(world.bloom_tint) != (255, 255, 255) else []),
        *(p.vector(name, value) for name, value in (
            ("Scene_HighLights", world.scene_high_lights), ("Scene_MidTones", world.scene_mid_tones))
          if tuple(value) != white),
        p.vector("Scene_Shadows", world.scene_shadows)]


def _physical_materials(p, actors):
    """Returns a function that gives the reference of a Surface, and stores each once."""
    stored = {}
    meshes = {mesh.name.lower() for placed in actors for mesh in (placed.mesh, *placed.pieces)
              if not isinstance(mesh, GameMesh)}

    def physical_material(surface, heavy=False):
        """`surface` can be None for something heavy. What the game itself added to these is a second object inside."""
        if (id(surface), heavy) not in stored:
            base = "KActor" if not surface else f"{surface.name}_KActor" if heavy else surface.name
            name, number, taken = base, 1, meshes | p.assets()
            while name.lower() in taken:
                name, number = f"{base}_{number}", number + 1
            ref = stored[id(surface), heavy] = p.export(p.class_("Engine", "PhysicalMaterial"), 0, name, ASSET)
            own = p.export(p.class_("tagame", "PhysicalMaterialProperty_TA"), ref,
                           "PhysicalMaterialProperty_TA_0", ASSET)
            made, usual = surface or Surface(""), Surface("")

            def changed(*settings):
                return [write(name, getattr(made, field)) for write, name, field in settings
                        if getattr(made, field) != getattr(usual, field)]
            friction = changed((p.float, "Friction", "friction"))
            weight = [p.float(n, 1e11) for n in ("Density", "AngularDamping", "LinearDamping")] if heavy else []
            if heavy and not friction:
                friction = [p.float("Friction", 0.1)]                   # as in a map with working KActors
            p.fill_object(ref, [*friction, *weight, p.object("PhysicalMaterialProperty", own)])
            p.fill_object(own, changed(
                (p.float, "TireFrictionScale", "tire_friction"), (p.name_, "AkSwitchValue", "sound"),
                (p.bool, "bStickyWheels", "sticky"), (p.bool, "bConsiderForGround", "ground"),
                (p.float, "GroundToleranceZ", "ground_tolerance")))
        return stored[id(surface), heavy]
    return physical_material


def _brush(p, volume, i, component, extent, *settings, shape=None):
    """Fill the BrushComponent of a volume, and make its Model. Returns the Model. `extent`: half its size if it's a
    box, `shape`: (vertices, triangles) if it's another convex shape."""
    model = p.export(p.class_("Engine", "Model"), volume, f"Model_{i}", INNER)
    polys = p.export(p.class_("Engine", "Polys"), model, f"Polys_{i}", INNER)
    native, polygons = _brush_model(model, polys, _convex_sides(*shape) if shape else _box_sides(extent), p.new_guid())
    collision = _box_collision(p, extent) if not shape else p.struct(
        "BrushAggGeom", "KAggregateGeom", [p.array("ConvexElems", 1, _convex_shape(p, *shape))])
    p.fill_object(model, native=native)
    p.fill_object(polys, native=polygons(p.name("None")))
    p.fill_component(component, [p.object("Brush", model), collision,
                                 p.object("ReplacementPrimitive", 0), *settings], pack("<i", 0))
    return model


def _volumes(p, level, volumes, first, physical_material):
    """Reserve the volumes. Returns their references, and a function that fills them, for when `refer` knows
    everything that their settings refer to. `first`: the number of brushes so far."""
    package = lambda volume: "tagame" if volume.kind.endswith("_TA") else "Engine"
    refs = [p.export(p.class_(package(volume), volume.kind), level, f"{volume.kind}_{i}", ACTOR)
            for i, volume in enumerate(volumes)]

    def fill(refer):
        for i, (volume, ref) in enumerate(zip(volumes, refs), first):
            component = p.export(p.class_("Engine", "BrushComponent"), ref, f"BrushComponent_{i}", INNER,
                                 p.default(package(volume), volume.kind, "BrushComponent", "BrushComponent0"))
            channel = [p.enum("RBChannel", "ERBCollisionChannel", volume.channel)] if volume.channel else []
            surface = [p.object("PhysMaterialOverride", physical_material(volume.surface))] if volume.surface else []
            model = _brush(p, ref, i, component, volume.extent, *channel, *surface, shape=volume.shape)
            p.fill_actor(ref, [
                *(p.setting(*setting, refer) for setting in volume.settings),
                *([p.enum("Physics", "EPhysics", "PHYS_Interpolating")] if volume.animated else []),
                p.object("Brush", model),
                p.object("BrushComponent", component), p.vector("Location", volume.location),
                p.rotator("Rotation", volume.rotation), p.name_("Tag", volume.kind),
                p.object("CollisionComponent", component)])
    return refs, fill


def _goals(p, level, goals, points):
    """A goal is a volume, with settings that refer to points. `points`: the reference for each Point, by id."""
    actors = []
    for i, goal in enumerate(goals):
        volume = p.export(p.class_("tagame", "GoalVolume_TA"), level, f"GoalVolume_TA_{i}", ACTOR)
        settings = p.export(p.class_("tagame", "Goal_TA"), volume, f"Goal_TA_{i}", INNER,
                            p.default("tagame", "GoalVolume_TA", "Goal_TA", "DefaultGoal", "tagame"))
        component = p.export(p.class_("Engine", "BrushComponent"), volume, f"BrushComponent_{i}", INNER,
                             p.default("tagame", "GoalVolume_TA", "BrushComponent", "BrushComponent0"))
        model = _brush(p, volume, i, component, goal.extent)

        p.fill_actor(volume, [
            p.object("Goal", settings), p.object("Brush", model), p.object("BrushComponent", component),
            p.vector("Location", goal.location), p.rotator("Rotation", goal.rotation),
            p.name_("Tag", "GoalVolume_TA"), p.object("CollisionComponent", component)])
        p.fill_component(settings, [
            p.object("GoalOrientation", points[id(goal.orientation)]), p.byte("TeamNum", goal.team),
            # The game crashes on a goal if it's missing
            p.string("GoalIndicatorArchetype", "GoalIndicator_TA'gameinfo_soccar_SF.archetypes.Misc.GoalIndicator'"),
            p.bool("bNoGoalIndicator", not goal.indicator),
            p.bool("bOnlyGoalsFromDirection", goal.only_from_direction), p.bool("bEnabled", goal.enabled),
            p.object("GoalDirection", points[id(goal.direction)]), p.int("PointsToAward", goal.points)])
        actors.append(volume)
    return actors


def _boosts(p, level, boosts, materials):
    """A pickup, which refers to the actor with its effects, and a mesh that is only there for show."""
    actors = []
    for i, boost in enumerate(boosts):
        boost_type, delay, mesh = BOOSTS[boost.kind]
        archetypes, archetype = "HoopsStadium_P.archetypes.vehiclepickup", f"VehiclePickup_Boost{boost.kind}"
        pickup_archetype = ("tagame", "VehiclePickup_Boost_TA", archetype)
        placed = [p.rotator("Rotation", boost.rotation)]
        if any(abs(s - 1) > 1e-6 for s in boost.scale):
            placed.append(p.vector("DrawScale3D", boost.scale))

        effects = p.export(p.class_("tagame", "FXActor_TA"), level, f"FXActor_TA_{i}", ACTOR, p.asset(
            "Park_P.pickup_boost", ("tagame", "FXActor_TA", f"Boost{boost.kind}_FXActor")))
        no_delete = [p.bool("bNoDelete", True)] if boost.kind == "Pad" else []      # as in UDK's maps
        p.fill_actor(effects, [p.vector("Location", boost.effects), *placed, *no_delete,
                               p.name_("Tag", "FXActor_TA")])

        pickup = p.export(p.class_("tagame", "VehiclePickup_Boost_TA"), level, f"VehiclePickup_Boost_TA_{i}", ACTOR,
                          p.asset(archetypes, pickup_archetype))
        # Maps saved by UDK have both: the archetype's cylinder to collide with, and a plain one
        cylinders = [p.export(p.class_("Engine", "CylinderComponent"), pickup, f"CylinderComponent_{n}", INNER, parent)
                     for n, parent in enumerate((p.asset(archetypes, pickup_archetype, (
                         "Engine", "CylinderComponent", "DefaultCollisionCylinder")), 0))]
        for cylinder in cylinders:
            p.fill_component(cylinder, [p.object("ReplacementPrimitive", 0), p.lighting_channels("Dynamic")])
        p.fill_actor(pickup, [
            p.float("BoostAmount", boost.amount), p.enum("BoostType", "EBoostType", boost_type),
            p.float("RespawnDelay", delay), p.object("FXActor", effects), p.object("CylinderComponent", cylinders[1]),
            p.vector("Location", boost.pickup), *placed, p.name_("Tag", "VehiclePickup_Boost_TA"),
            p.object("CollisionComponent", cylinders[0])])

        base = p.export(p.class_("Engine", "StaticMeshActor"), level, f"BoostBase_{i}", ACTOR)
        component = p.export(p.class_("Engine", "StaticMeshComponent"), base, "StaticMeshComponent_0", INNER,
                             p.default("Engine", "StaticMeshActor", "StaticMeshComponent", "StaticMeshComponent0"))
        p.fill_actor(base, [p.object("StaticMeshComponent", component), p.vector("Location", boost.mesh), *placed,
                            p.name_("Tag", "StaticMeshActor"), p.object("CollisionComponent", component)])
        p.fill_component(component, [
            p.object("StaticMesh", p.asset("HoopsStadium_P.pickup_boost", ("Engine", "StaticMesh", mesh))),
            *([p.objects("Materials", [materials[id(boost.material)]])] if boost.material else []),
            p.object("ReplacementPrimitive", 0), p.bool("bAcceptsDynamicDecals", True),
            p.lighting_channels("Static", "Dynamic")], pack("<i", 0))
        actors += [pickup, effects, base]
    return actors


def _mesh_actors(p, level, actors, materials, physical_material, wrote):
    """Meshes and what's placed with them. Returns the actors' references."""
    stored = {}

    def store(mesh):
        """Each mesh once, however often it's placed."""
        if isinstance(mesh, GameMesh):
            path, _, name = mesh.path.rpartition(".")
            return p.asset(path, ("Engine", "StaticMesh", name))
        if id(mesh) not in stored:
            ref = stored[id(mesh)] = p.export(p.class_("Engine", "StaticMesh"), 0, mesh.name, ASSET)
            body = _body_setup(p, mesh, ref) if mesh.hulls or mesh.sphere else 0
            native, bulk_at = _static_mesh(mesh, p.new_guid(), body)
            # With simple collision but no shape for it, nothing collides
            p.fill_object(ref, [p.object("BodySetup", body)] if body else [p.bool(name, False) for name in (
                "UseSimpleRigidBodyCollision", "UseSimpleBoxCollision", "UseSimpleLineCollision") if mesh.solid],
                native, [bulk_at])
            wrote(mesh)
        return stored[id(mesh)]

    refs = [p.export(p.class_(MESH_ACTORS[placed.kind], placed.kind), level, f"{placed.kind}_{i}", ACTOR)
            for i, placed in enumerate(actors)]
    by_id = {id(placed): ref for placed, ref in zip(actors, refs)}

    for i, (placed, ref) in enumerate(zip(actors, refs)):
        kind = placed.kind
        is_static, is_kactor, is_tile = (kind == name for name in (
            "StaticMeshActor", "KActor", "BreakOutActor_Platform_TA"))
        component = p.export(p.class_("Engine", "StaticMeshComponent"), ref, f"StaticMeshComponent_{i}", INNER,
                             p.default(MESH_ACTORS[kind], kind, "StaticMeshComponent", "StaticMeshComponent0"))
        light = []
        if is_kactor or is_tile:
            environment = p.export(
                p.class_("Engine", "DynamicLightEnvironmentComponent"), ref, f"DynamicLightEnvironmentComponent_{i}",
                INNER, p.default("Engine", "KActor", "DynamicLightEnvironmentComponent", "MyLightEnvironment")
                if is_kactor else 0)
            p.fill_component(environment, [p.bool("bCastShadows" if is_kactor else "bEnabled", False)])
            light = [p.object("LightEnvironment", environment)]

        # The actor
        props = []
        if is_kactor:
            # So slow and heavy that only Kismet moves it
            props += [p.bool("bWakeOnLevelStart", True), p.bool("bLimitMaxPhysicsVelocity", True),
                      p.float("MaxPhysicsVelocity", 0.001)]
        if is_tile:
            collision, empty = (store(mesh) for mesh in placed.pieces)
            props += [
                p.bool("bHalfSize", False), p.int("TeamIndex", placed.team), p.int("MaxDamage", placed.max_damage),
                p.object("FXArchetype", p.asset("ShatterShot_VFX.breakout_fx.archetypes", (
                    "tagame", "FXActor_BreakoutPlatform_TA", "BreakOut_Tile"))),
                p.objects("Neighbors", [by_id[id(other)] for other in placed.neighbors]),
                p.object("ConnectedCollisionMesh", collision), p.object("ConnectedCollisionMesh_HalfSize", empty),
                p.object("DisconnectedCollisionMesh", empty), p.object("DisconnectedCollisionMesh_HalfSize", empty)]
        props += [p.object("StaticMeshComponent", component), *light, p.vector("Location", placed.location)]
        if any(placed.rotation):
            props.append(p.rotator("Rotation", placed.rotation))
        if any(abs(s - 1) > 1e-6 for s in placed.scale):
            props.append(p.vector("DrawScale3D", placed.scale))
        if is_kactor:
            props += [p.bool("bCollideComplex", True), p.bool("bBlockActors", False)]
        p.fill_actor(ref, [*props, p.name_("Tag", kind), p.object("CollisionComponent", component)])

        # Its mesh
        look = [materials[id(material)] for material in placed.materials]
        props = [p.object("StaticMesh", store(placed.mesh)), p.int("VertexPositionVersionNumber", 3),
                 *([p.objects("Materials", look)] if any(look) else []), p.object("ReplacementPrimitive", 0), *light]
        if is_static:
            # Always written, because placed meshes ignore cars and the ball unless told otherwise
            props += [p.bool("bAcceptsDynamicDecals", placed.ball_indicator),
                      p.bool("BlockRigidBody", placed.block_rigid_body),
                      p.bool("bDisableAllRigidBody", placed.disable_all_rigid_body)]
        if kind == "DynamicMeshActor_TA":                               # only there to be seen
            props += [p.bool("bUsePrecomputedShadows", False), p.bool("bAcceptsDynamicDecals", placed.ball_indicator),
                      p.bool("BlockRigidBody", False), p.bool("bDisableAllRigidBody", True), *(
                          p.bool(name, False) for name in ("CastShadow", "bCastDynamicShadow", "bCastStaticShadow"))]
        if is_kactor:
            props += [p.bool("BlockActors", False), p.struct(
                "RBCollideWithChannels", "RBCollisionChannelContainer", [p.bool(name, on) for name, on in (
                    ("Default", False), ("Vehicle", True), ("GameplayPhysics", False),
                    ("EffectPhysics", False), ("Ball", True), ("BlockingVolume", False))])]
        if is_tile:                                                     # as UDK saves them
            props.append(p.bool("bUsePrecomputedShadows", placed.precomputed_shadows))
            props += [p.bool("bAcceptsDynamicDecals", False)] if not placed.ball_indicator else []
            props += [p.bool("bSelfShadowOnly", True)] if placed.self_shadow_only else []
        if is_kactor or is_tile:
            shadows = placed.cast_shadow and is_tile
            props += [p.bool(name, on) for name, on in (
                ("BlockZeroExtent", False), ("CastShadow", shadows),
                ("bCastDynamicShadow", shadows and placed.dynamic_shadow),
                ("bCastStaticShadow", shadows and placed.static_shadow))]
        channel = "RBCC_Vehicle" if is_kactor else "RBCC_BallBlocker" if is_tile else placed.channel
        if channel != "RBCC_Default":
            props.append(p.enum("RBChannel", "ERBCollisionChannel", channel))
        if placed.hidden:
            props.append(p.bool("HiddenGame", True))
        if is_kactor or placed.surface:
            props.append(p.object("PhysMaterialOverride", physical_material(placed.surface, is_kactor)))
        if kind in {"StaticMeshActor", "InterpActor", "CarDemoActor_TA"}:
            props += [p.bool(name, on) for name, on, default in (
                ("CastShadow", placed.cast_shadow, True), ("bCastDynamicShadow", placed.dynamic_shadow, True),
                ("bCastStaticShadow", placed.static_shadow, True),
                ("bSelfShadowOnly", placed.self_shadow_only, False),
                ("bUsePrecomputedShadows", placed.precomputed_shadows, is_static)) if on not in (default, None)]
        channels = ["Static" if is_static else "Dynamic"] if placed.channels is None else placed.channels
        props.append(p.lighting_channels(*channels))
        if is_kactor or kind == "CarDemoActor_TA":                      # as UDK saves them
            props.append(p.enum("TickGroup", "ETickingGroup", "TG_DuringAsyncWork"))
        p.fill_component(component, props, pack("<i", 0))
    return refs


def _mesh_assets(p, assets, materials):
    refs = []
    for asset in assets:
        refs.append(p.export(p.class_("Engine", "StaticMesh"), 0, asset.name, ASSET))
        looks = [materials[id(look)] for look in asset.materials]
        body = _body_setup(p, asset.mesh, refs[-1]) if asset.mesh.hulls else 0
        native, bulk_at = _static_mesh(asset.mesh, p.new_guid(), body, looks)
        p.fill_object(refs[-1], [p.object("BodySetup", body)] if body else [p.bool(name, False) for name in (
            "UseSimpleRigidBodyCollision", "UseSimpleBoxCollision", "UseSimpleLineCollision")], native, [bulk_at])
    return refs


def _balls(p, balls, materials):
    """Archetypes for balls, in the way that UDK keeps those made in its Content Browser."""
    if not balls:
        return []
    folder = 0
    for part in BALL_FOLDER.split("."):
        folder = p.export(p.class_("Core", "Package"), folder, part, ASSET)
        p.fill_object(folder)
    refs = []
    for ball in balls:
        mesh = p.export(p.class_("Engine", "StaticMesh"), 0, ball.mesh.name, ASSET)
        body = _body_setup(p, ball.mesh, mesh)
        # The sample map's ball has no materials. So that they count either way, the mesh and its component get them
        looks = [materials[id(look)] for look in ball.materials]
        native, bulk_at = _static_mesh(ball.mesh, p.new_guid(), body, looks)
        p.fill_object(mesh, [p.object("BodySetup", body)], native, [bulk_at])

        package, _, base = ball.base.rpartition(".")
        base = "tagame", "Ball_TA", base
        ref = p.export(p.class_("tagame", "Ball_TA"), folder, ball.name, ARCHETYPE, p.asset(package, base))
        parts = [p.export(p.class_(*cls), ref, name, ARCHETYPE, archetype) for cls, name, archetype in (
            (("Engine", "StaticMeshComponent"), "DefaultMesh", 0),
            (("tagame", "BallCamTarget_TA"), "DefaultBallCamTarget", 0),
            (("tagame", "ReplayComponent_TA"), "ReplayComponent0", 0),
            (("tagame", "DamageComponent_X"), "LegacyTakeDamageComponent0", 0),
            (("Engine", "CylinderComponent"), "CollisionCylinder",
             p.asset(package, base, ("Engine", "CylinderComponent", "CollisionCylinder"))))]
        shape, camera, replay, damage, cylinder = parts
        p.fill_component(shape, [
            p.object("StaticMesh", mesh), *([p.objects("Materials", looks)] if any(looks) else []),
            p.object("ReplacementPrimitive", 0)], pack("<i", 0))
        for part in (camera, replay, damage):
            p.fill_component(part)
        p.fill_component(cylinder, [p.object("ReplacementPrimitive", 0)])
        p.fill_object(ref, [
            p.object("StaticMesh", shape), p.object("BallCamTarget", camera), p.object("Replay", replay),
            p.object("LegacyTakeDamageComponent", damage), p.object("CylinderComponent", cylinder),
            p.name_("Tag", "Ball_TA"), p.object("CollisionComponent", shape)])
        refs.append(ref)
    return refs


def _texture(p, texture):
    props = [p.int("SizeX", texture.width), p.int("SizeY", texture.height),
             p.int("OriginalSizeX", texture.width), p.int("OriginalSizeY", texture.height),
             p.enum("Format", "EPixelFormat", texture.format), p.int("MipTailBaseIdx", len(texture.mips) - 1),
             p.bool("SRGB", texture.srgb),
             # Always in full size. For anything else the level would need to say where each texture is used.
             p.bool("NeverStream", True)]
    if texture.normal:
        props += [p.float("UnpackMin", -1.0, i) for i in range(3)]
        props += [p.enum("CompressionSettings", "TextureCompressionSettings", "TC_Normalmap"),
                  p.enum("LODGroup", "TextureGroup", "TEXTUREGROUP_WorldNormalMap")]
    if not texture.mipmaps:
        props.append(p.enum("MipGenSettings", "TextureMipGenSettings", "TMGS_NoMipmaps"))
    props.append(p.guid("LightingGuid"))

    native, size, bulk = [], 0, []

    def add(data):
        nonlocal size
        native.append(data)
        size += len(data)

    def add_bulk(data):
        bulk.append(size)
        add(pack("<I3i", 0, len(data), len(data), 0))
        add(data)

    add_bulk(b"")                                                       # the source picture: left out
    add(pack("<i", len(texture.mips)))
    for width, height, data in texture.mips:
        add_bulk(data)
        add(pack("<2i", width, height))
    add(p.new_guid() + pack("<3i", 0, 0, 0))                            # cache id, no mips for mobile devices
    add_bulk(b"")
    add(pack("<i", 0))
    ref = p.export(p.class_("Engine", "Texture2D"), 0, texture.name, ASSET)
    p.fill_object(ref, props, b"".join(native), bulk)
    return ref


def _materials(p, materials):
    """Material instances and their textures, each stored once. Returns the instances' references by id."""
    refs, textures = {id(None): 0}, {}
    for material in materials:
        for value in material.values.values() if isinstance(material, Material) else ():
            if isinstance(value, Texture) and id(value) not in textures:
                textures[id(value)] = _texture(p, value)
            elif isinstance(value, GameTexture):
                path, _, name = value.path.rpartition(".")
                textures[id(value)] = p.asset(path, ("Engine", "Texture2D", name))
    for material in materials:
        if id(material) in refs:
            continue
        if isinstance(material, GameMaterial):
            path, _, name = material.path.rpartition(".")
            refs[id(material)] = p.asset(path, ("Engine", material.kind, name))
            continue
        parent = PARENT_MATERIALS[material.parent]
        ref = refs[id(material)] = p.export(p.class_("Engine", "MaterialInstanceConstant"), 0, material.name, MATERIAL)
        props = []
        for kind, write in ((SCALAR, p.float), (TEXTURE, lambda n, v: p.object(n, textures[id(v)])),
                            (VECTOR, lambda n, v: p.struct(n, "LinearColor", pack("<4f", *v)))):
            entries = [p.name_("ParameterName", name) + write("ParameterValue", material.values[name])
                       + p.known_guid("ExpressionGUID", parameter.guid) + p.name("None")
                       for name, parameter in parent.parameters.items()
                       if parameter.kind == kind and name in material.values]
            if entries:
                props.append(p.array(f"{kind}ParameterValues", len(entries), b"".join(entries)))
        p.fill_object(ref, [
            *props, p.object("Parent", p.asset("EngineDebugMaterials", ("Engine", "Material", material.parent))),
            p.known_guid("ParentLightingGuid", parent.guid), p.guid("LightingGuid")])
    return refs


def _streamed_levels(p, world, levels):
    """Levels that are always loaded. Returns their references."""
    p.levels = [level.name for level in levels]
    refs = []
    for i, level in enumerate(levels):
        ref = p.export(p.class_("Engine", "LevelStreamingAlwaysLoaded"), world, f"LevelStreamingAlwaysLoaded_{i}",
                       STREAMED)
        axes = level.axes or np.identity(3)
        props = [p.name_("PackageName", level.name)]
        if any(level.offset) or not np.allclose(axes, np.identity(3), atol=1e-6):
            # A matrix is four planes, each with its W first. The class also has an Offset, but this can do both
            props.append(p.struct("LevelTransform", "Matrix", b"".join(
                pack("<4f", w, *row) for w, row in zip((0, 0, 0, 1), (*axes, level.offset)))))
        p.fill_object(ref, props)
        refs.append(ref)
    return refs


# ------------------------------------------------------------------ Kismet

def _spread(count, most):
    """How far down UDK draws each of `count` connectors on a side, if the longer side has `most`."""
    step = 22 * most / max(count, 1)
    return [round(step * (i + 0.5)) + 3 for i in range(count)]


def _connector(p, y, delta, hidden, *props, axis="DrawY"):
    """What all kinds of connectors have in common, as elements of an array."""
    return b"".join([*props, p.int(axis, y + delta), p.bool("bHidden", hidden), p.bool("bClampedMax", False),
                     p.bool("bClampedMin", False), p.int("OverrideDelta", delta), p.name("None")])


def _impulses(p, property_name, impulses, most, y, refs):
    data = []
    for impulse, delta in zip(impulses, _spread(len(impulses), most)):
        props = [p.string("LinkDesc", impulse.name), p.bool("bHasImpulse", False)]
        if property_name == "InputLinks":
            props.append(p.int("QueuedActivations", 0))
        else:
            links = [b"".join([p.object("LinkedOp", refs[id(node)]), p.int("InputLinkIdx", i), p.name("None")])
                     for node, i in impulse.links]
            props.insert(0, p.array("Links", len(links), b"".join(links)))
        props += [p.bool("bDisabled", impulse.disabled), p.bool("bDisabledPIE", False),
                  p.object("LinkedOp", refs[id(impulse.inside)] if impulse.inside else 0),
                  p.float("ActivateDelay", impulse.delay)]
        data.append(_connector(p, y + 23, delta, impulse.hidden, *props))
    return p.array(property_name, len(data), b"".join(data))


def _animation(p, data, animation):
    """Write what a Matinee plays. Returns the settings of its InterpData that this takes."""
    point = {"array": {"struct": "InterpCurvePointFloat"}}
    mode = {"enum": "EInterpCurveMode"}
    groups = []
    for i, group in enumerate(animation.groups):
        owner = p.export(p.class_("Engine", "InterpGroup"), data, f"InterpGroup_{i}", INNER)
        move = p.export(p.class_("Engine", "InterpTrackMove"), owner, "InterpTrackMove_0", INNER)
        curves = []
        for k, curve in enumerate(group.curves):
            curves.append(p.export(p.class_("Engine", "InterpTrackMoveAxis"), move, f"InterpTrackMoveAxis_{k}", INNER))
            axis = "XYZ"[k % 3]
            p.fill_object(curves[-1], [
                *([p.enum("MoveAxis", "EInterpMoveAxis", f"AXIS_{'Rotation' if k > 2 else 'Translation'}{axis}")]
                  if k else []),
                p.setting("LookupTrack", {"struct": "InterpLookupTrack"}, [
                    ("Points", {"array": {"struct": "InterpLookupPoint"}}, [
                        [("GroupName", "name", None), ("Time", "float", time)] for time, _ in curve])], None),
                p.setting("FloatTrack", {"struct": "InterpCurveFloat"}, [("Points", point, [
                    [("InVal", "float", time), ("OutVal", "float", value), ("ArriveTangent", "float", 0.0),
                     ("LeaveTangent", "float", 0.0), ("InterpMode", mode, "CIM_Linear")]
                    for time, value in curve])], None),
                p.string("TrackTitle", axis)])
        parts = [[p.string("GroupName", name), p.objects("TrackIndices", indices), p.bool("bIsCollapsed", False)]
                 for name, indices in (("Translation", (0, 1, 2)), ("Rotation", (3, 4, 5)))]
        p.fill_object(move, [
            *([p.enum("MoveFrame", "EInterpTrackMoveFrame", "IMF_RelativeToInitial")] if animation.relative else []),
            p.objects("SubTracks", curves),
            p.array("SubTrackGroups", 2, b"".join(b"".join(part) + p.name("None") for part in parts))])
        p.fill_object(owner, [p.objects("InterpTracks", [move]), p.name_("GroupName", group.name)])
        groups.append(owner)
    editor = p.export(p.class_("Engine", "InterpCurveEdSetup"), data, "InterpCurveEdSetup_0", EDITOR_ONLY)
    p.fill_object(editor)
    return [p.float("InterpLength", animation.length), p.objects("InterpGroups", groups),
            p.object("CurveEdSetup", editor),
            p.object("SelectedFilter", p.default("Engine", "InterpData", "InterpFilter", "FilterAll")),
            p.float("EdSectionEnd", animation.length)]


def _kismet(p, outer, nodes, names, refer, refs):
    """Write the nodes of a sequence, and return their references. `names`: how many of each class it has so far."""
    own = []
    for node in nodes:
        number = names[node.kind] = names.get(node.kind, -1) + 1
        ref = p.export(p.class_(node.package, node.kind), outer, f"{node.kind}_{number}", INNER)
        refs[id(node)] = ref
        own.append(ref)
    for node, ref in zip(nodes, own):
        inside = _kismet(p, ref, node.nodes, {}, refer, refs)
        (x, y), most = node.location, max(len(node.inputs), len(node.outputs), 1)
        props = []
        for name, kind, value in node.settings:
            wanted = kind.get("object") if isinstance(kind, dict) else ""
            if wanted == "ParticleSystemComponent" and getattr(value, "kind", "") == "ParticleSystem":
                # The effect itself, which needs a component around it
                part = p.export(p.class_("Engine", "ParticleSystemComponent"), ref, "ParticleSystemComponent_0", INNER,
                                p.asset("Engine", ("Engine", "ParticleSystemComponent",
                                                   "Default__ParticleSystemComponent")))
                p.fill_component(part, [p.object("Template", refer(value)), p.object("ReplacementPrimitive", 0)])
                props.append(p.object(name, part))
            else:
                props.append(p.setting(name, kind, value, refer))
        if node.animation:
            props += _animation(p, ref, node.animation)
        if node.title:
            props.append(p.string("ObjName", node.title))
        if node.inputs:
            props.append(_impulses(p, "InputLinks", node.inputs, most, y, refs))
        if node.outputs:
            props.append(_impulses(p, "OutputLinks", node.outputs, most, y, refs))
        at, connectors = 0, []
        for variable in node.variables:
            width = 7 * len(variable.name) + 15
            connectors.append(_connector(
                p, x + 15, at + width // 2, variable.hidden,
                p.object("ExpectedType", p.class_(variable.kind_package, variable.kind)),
                p.objects("LinkedVariables", [refs[id(linked)] for linked in variable.links]),
                p.string("LinkDesc", variable.name),
                p.name_("LinkVar", p.name_of(refs[id(variable.inside)]) if variable.inside else "None"),
                p.name_("PropertyName", variable.setting or "None"), p.bool("bWriteable", variable.writes),
                p.bool("bSequenceNeverReadsOnlyWritesToThisVar", variable.never_read),
                p.bool("bModifiesLinkedObject", variable.modifies), p.int("MinVars", variable.least),
                p.int("MaxVars", variable.most), p.bool("bAllowAnyType", variable.any_kind), axis="DrawX"))
            at += width
        if connectors:
            props.append(p.array("VariableLinks", len(connectors), b"".join(connectors)))
        connectors = []
        for name, events in node.events:
            connectors.append(_connector(
                p, x + 15, at + 25, False, p.object("ExpectedType", p.class_("Engine", "SequenceEvent")),
                p.objects("LinkedEvents", [refs[id(event)] for event in events]), p.string("LinkDesc", name),
                axis="DrawX"))
            at += 50
        if connectors:
            props.append(p.array("EventLinks", len(connectors), b"".join(connectors)))
        if inside:
            props.append(p.objects("SequenceObjects", inside))
        props += [p.int("ObjInstanceVersion", node.version), p.object("ParentSequence", outer),
                  p.int("ObjPosX", x), p.int("ObjPosY", y)]
        if node.kind != "SequenceFrame":
            props += [p.int("DrawWidth", max(at + 30, 32)), p.int("DrawHeight", 22 * most + 40)]
        # A Matinee also keeps where things were before it moved them: nowhere yet
        p.fill_object(ref, props, pack("<i", 0) if node.is_matinee else b"")
    return own


def write_map(m, wrote=lambda mesh: None):
    """The bytes of a .udk file. `wrote` is called after each mesh in the level, which takes the most time."""
    p = _Package()
    engine, game = (lambda n: p.class_("Engine", n)), (lambda n: p.class_("tagame", n))
    channels = p.lighting_channels

    world = p.export(engine("World"), 0, "TheWorld", INNER)
    level = p.export(engine("Level"), world, "PersistentLevel", INNER)
    info = p.export(engine("WorldInfo"), level, "WorldInfo_0", ACTOR)
    sequence = p.export(engine("Sequence"), level, "Main_Sequence", INNER)

    # The level's BSP and the editor's builder brush, both empty. UDK expects both to exist.
    models = []
    for model_name, outer in (("Model_0", level), ("Brush", 0)):
        model = p.export(engine("Model"), outer, model_name, INNER)
        polys = p.export(engine("Polys"), outer, f"Polys_{len(models)}", INNER)
        p.fill_object(model, native=_empty_model(model, polys, outer == 0, p.new_guid()))
        p.fill_object(polys, native=pack("<3i", 0, 0, polys))
        models.append(model)
    brush = p.export(engine("Brush"), level, "Brush_0", EDITOR_ACTOR)
    brush_component = p.export(engine("BrushComponent"), brush, "BrushComponent_0", EDITOR_INNER,
                               p.default("Engine", "Brush", "BrushComponent", "BrushComponent0"))
    p.fill_actor(brush, [p.object("Brush", models[1]), p.object("BrushComponent", brush_component),
                         p.name_("Tag", "Brush"), p.object("CollisionComponent", brush_component)])
    p.fill_component(brush_component, [p.object("Brush", models[1]), p.object("ReplacementPrimitive", 0),
                                       channels("Dynamic")], pack("<i", 0))

    # Player spawns, linked in a chain that ends at the pylon
    def helper(owner, owner_class, cls, name, default, flags, *props):
        ref = p.export(engine(cls), owner, name, flags, p.default("tagame", owner_class, cls, default))
        p.fill_component(ref, [*props, p.object("ReplacementPrimitive", 0), channels("Dynamic")])
        return ref

    spawns = [p.export(game("PlayerStart_TA"), level, f"PlayerStart_TA_{i}", ACTOR) for i in range(len(m.spawns))]
    pylon = p.export(game("Pylon_Soccar_TA"), level, "Pylon_Soccar_TA_0", ACTOR) if m.pylon else 0
    points, path_nodes = _points(p, level, m.points, pylon)
    chain = [*spawns, *path_nodes, pylon]               # 0 if there is none, which also ends it
    for i, (spawn, placed) in enumerate(zip(spawns, m.spawns)):
        cylinder = helper(spawn, "PlayerStart_TA", "CylinderComponent", f"CylinderComponent_{i}",
                          "CollisionCylinder", INNER)
        p.fill_actor(spawn, [
            p.bool("bPrimaryStart", placed.primary), p.int("TeamIndex", placed.team),
            p.bool("bPathsChanged", True), p.object("nextNavigationPoint", chain[i + 1]),
            p.object("CylinderComponent", cylinder), p.guid("NavGuid"),
            p.vector("Location", placed.location), p.rotator("Rotation", placed.rotation),
            p.name_("Tag", "PlayerStart_TA"), p.object("CollisionComponent", cylinder)])

    if pylon:
        cylinder = helper(pylon, "Pylon_Soccar_TA", "CylinderComponent", f"CylinderComponent_{len(spawns)}",
                          "CollisionCylinder", INNER)
        preview = helper(pylon, "Pylon_Soccar_TA", "DrawPylonRadiusComponent", "DrawPylonRadiusComponent_0",
                         "DrawPylonRadius0", EDITOR_INNER, p.float("SphereRadius", 2048.0))
        rendering = helper(pylon, "Pylon_Soccar_TA", "NavMeshRenderingComponent", "NavMeshRenderingComponent_0",
                           "NavMeshRenderer", EDITOR_INNER)
        x, y, z = m.pylon.location
        p.fill_actor(pylon, [
            # Orientation and center as in maps that are known to work
            p.rotator("FieldOrientation", (0, 16384, 0)), p.vector("FieldSize", m.pylon.field_size),
            p.vector("FieldExtent", m.pylon.field_extent), p.vector("FieldCenter", (x, y, z + 47.0)),
            p.objects("SpawnPoints", spawns), p.object("PylonRadiusPreview", preview),
            p.object("RenderingComp", rendering), p.byte("NavMeshGenerator", 1), p.bool("bPathsChanged", True),
            p.object("CylinderComponent", cylinder), p.guid("NavGuid"), p.vector("Location", m.pylon.location),
            p.vector("DrawScale3D", (4.883315, 4.919111, 1.305626)),
            p.name_("Tag", "Pylon_Soccar_TA"), p.object("CollisionComponent", cylinder)],
            pack("<2i", 0, 0))                                          # no navigation mesh

    # Lights
    lights = []
    for i, light in enumerate(m.lights):
        kind = f"{light.kind}Component"
        actor = p.export(engine(light.kind), level, f"{light.kind}_{i}", ACTOR)
        component = p.export(engine(kind), actor, f"{kind}_{i}", INNER,
                             p.default("Engine", light.kind, kind, f"{kind}0"))
        size = [p.float("DrawScale", light.icon_scale)] if light.icon_scale != 1 else []
        p.fill_actor(actor, [p.object("LightComponent", component), p.vector("Location", light.location),
                             p.rotator("Rotation", light.rotation), *size, p.name_("Tag", light.kind)])
        props = [p.guid("LightGuid"), p.guid("LightmapGuid"), p.float("Brightness", light.brightness),
                 p.struct("LightColor", "Color", bytes([*reversed(light.color), 0])),     # B, G, R, A
                 p.bool("CastShadows", light.shadows),
                 p.bool("CastStaticShadows", light.shadows and light.static_shadows),
                 p.bool("CastDynamicShadows", light.shadows and light.dynamic_shadows),
                 p.enum("ShadowFilterQuality", "EShadowFilterQuality", light.shadow_quality),
                 p.struct("ModShadowColor", "LinearColor", pack(
                     "<4f", *(light.shadow_color if light.shadows else (1.0,) * 3), 1.0)),
                 p.struct("LightingChannels", "LightingChannelContainer", [
                     p.bool("bInitialized", True), *(p.bool(n, n in light.channels) for n in LIGHTING_CHANNELS)])]
        if not light.shadows:                                           # moving objects have another kind, too
            props += [p.bool("bCastCompositeShadow", False), p.bool("bAffectCompositeShadowDirection", False)]
        if light.kind != "DirectionalLight":
            props.append(p.float("Radius", light.radius))
        if light.kind == "SpotLight":
            props += [p.float("InnerConeAngle", light.inner_angle), p.float("OuterConeAngle", light.outer_angle)]
        if light.specular is not None:                                  # one of a set, as in UDK's template maps
            props += [
                p.struct("LightmassSettings", "LightmassDirectionalLightSettings", [p.float("LightSourceAngle", 1.0)]),
                p.enum("LightAffectsClassification", "ELightAffectsClassification", "LAC_USER_SELECTED"),
                p.float("ReflectionSpecularBrightness", light.specular)]
        p.fill_component(component, props)
        lights.append(actor)

    materials = _materials(p, [material for placed in m.actors for material in placed.materials]
                           + [boost.material for boost in m.boosts]
                           + [material for item in (*m.balls, *m.assets) for material in item.materials])

    physical_material = _physical_materials(p, m.actors)
    mesh_actors = _mesh_actors(p, level, m.actors, materials, physical_material, wrote)
    goals = _goals(p, level, m.goals, {id(point): ref for point, ref in zip(m.points, points)})
    boosts = _boosts(p, level, m.boosts, materials)
    volumes, fill_volumes = _volumes(p, level, m.volumes, len(m.goals), physical_material)

    cameras, captures = _cameras(p, level, m.cameras), _cube_captures(p, level, m.captures)
    fogs, emitters = _fogs(p, level, m.fogs), _emitters(p, level, m.emitters)
    balls, assets = _balls(p, m.balls, materials), _mesh_assets(p, m.assets, materials)
    levels = _streamed_levels(p, world, m.levels)
    world_settings = m.world
    map_info = p.export(game("MapInfo_TA"), info, "MapInfo_TA_0", INNER)
    p.fill_object(map_info, [p.enum("MirrorFieldType", "EMirrorFieldType", world_settings.mirror_type),
                             p.int("MirrorFieldXYRotation", world_settings.mirror_rotation),
                             p.bool("bCanMirrorTraining", world_settings.can_mirror_training)])
    folder, _, effects = world_settings.post_process.rpartition(".")
    p.fill_actor(info, [
        p.struct("DefaultPostProcessSettings", "PostProcessSettings", _world_look(p, world_settings)),
        *([p.object("WorldPostProcessChain", p.asset(folder, ("Engine", "PostProcessChain", effects)))]
          if effects else []),
        p.bool("bMapNeedsLightingFullyRebuilt", True), p.bool("bPathsRebuilt", True),
        *([p.objects("StreamingLevels", levels)] if levels else []),
        *(p.string(name, text) for name, text in (
            ("Title", world_settings.title), ("Author", world_settings.author)) if text),
        p.object("MyMapInfo", map_info), p.float("KillZ", world_settings.kill_z),
        p.float("SoftKill", world_settings.soft_kill), p.bool("bSoftKillZ", True), p.name_("Tag", "WorldInfo")])
    # Kismet comes last, because it refers to all of the above
    placed = {id(item): ref for items, refs in (
        (m.spawns, spawns), ([m.pylon] if pylon else [], [pylon]), (m.lights, lights), (m.actors, mesh_actors),
        (m.points, points), (m.goals, goals), (m.boosts, boosts[0::3]), (m.volumes, volumes),
        (m.cameras, cameras), (m.captures, captures), (m.fogs, fogs), (m.emitters, emitters),
        (m.balls, balls), (m.assets, assets))
        for item, ref in zip(items, refs)}

    def refer(value):
        if isinstance(value, Reference):
            path, _, object_name = value.path.rpartition(".")
            return p.asset(path, (value.package, value.kind, object_name))
        return placed[id(value)] if value else 0
    fill_volumes(refer)
    nodes = _kismet(p, sequence, m.kismet, {}, refer, {})
    p.fill_object(sequence, [p.objects("SequenceObjects", nodes), p.float("DefaultViewZoom", 1.0)] if nodes else ())
    route = [ref for ref in chain if ref] or [0]
    actors = [info, brush, *spawns, *([pylon] if pylon else []), *points, *goals, *volumes, *boosts, *lights,
              *cameras, *captures, *fogs, *emitters, *mesh_actors]      # the first two have fixed places
    p.fill_object(level, native=b"".join([
        pack(f"<{len(actors) + 2}i", level, len(actors), *actors),
        _fstring("unreal"), _fstring(""), _fstring(m.name), _fstring(""), pack("<3i", 0, 7777, 1),      # URL
        pack("<4i", models[0], 0, 1, sequence),
        pack("<2i", 0, 0), pack("<5i", 16, 0, 0, 12, 0),                # texture streaming, unknown: empty
        # Cooked PhysX collision: empty, the game builds it from the meshes when the map loads
        pack("<2i", 1, 0), pack("<4i", 0, 0, 0, 0), pack("<2i", 0, PHYSX_DATA_VERSION), pack("<3i", 0, 0, 0),
        pack("<6i", route[0], route[-1], 0, 0, pylon, pylon),           # navigation, cover and pylon lists
        bytes(16), bytes(4), bytes(73)]))                               # cross-level links, baked lighting: none
    p.fill_object(world, native=pack("<2i", level, 0) + pack("<3f3if", 0, 0, 1000, 0, 0, 0, 10000) * 4 + bytes(8))
    return p.to_bytes()
