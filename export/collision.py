# SPDX-License-Identifier: GPL-3.0-or-later
"""Simple collision: convex shapes, and the objects that hold them.

As in an FBX file for UDK, an object called UCX_Wall is the collision of the object called Wall. There can be more of
them, as UCX_Wall_01 or Blender's own UCX_Wall.001. Each of their separate pieces should be convex.
"""
import math
import re

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

from ..objects.add import TYPE_KEY

PREFIX = "UCX_"
MESH_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}       # everything that has faces
MAX_FACES = 256                         # what PhysX allows for a convex shape. The same goes for its corners
HULL_DIRECTIONS = 128                   # that many corners never make more than MAX_FACES triangles
FLAT_DEPTH = 64.0                       # how thick the convex collision of something flat gets, away from its top


# ------------------------------------------------------------------ shapes

def hull(positions, exact=False):
    """The convex shape around `positions`: (vertices, triangles). Something flat gets some depth.

    With more than HULL_DIRECTIONS of them it's simplified. `exact`: only if it would be too much for PhysX."""
    points = np.unique(np.round(positions.astype(np.float64), 3), axis=0)
    if len(points) > HULL_DIRECTIONS and not exact:             # keep those that are furthest out in some direction
        turns = np.arange(HULL_DIRECTIONS) + 0.5
        height, around = 1 - 2 * turns / HULL_DIRECTIONS, turns * math.pi * (1 + math.sqrt(5))
        flat = np.sqrt(1 - height ** 2)
        points = points[np.unique(np.argmax(
            points @ np.array([flat * np.cos(around), flat * np.sin(around), height]), axis=0))]
    _, sizes, axes = np.linalg.svd(points - points.mean(axis=0), full_matrices=False)
    if len(points) < 4 or sizes[2] / math.sqrt(len(points)) < 0.5:
        down = -axes[2] if axes[2][2] > 0 else axes[2]
        points = np.concatenate([points, points + down * FLAT_DEPTH])
    shape = bmesh.new()
    try:
        bmesh.ops.convex_hull(shape, input=[shape.verts.new(point) for point in points])
        used = [vert for vert in shape.verts if vert.link_faces]
        shape.verts.index_update()
        index = {vert: i for i, vert in enumerate(used)}
        triangles = [[index[loop.vert] for loop in corners] for corners in shape.calc_loop_triangles()]
        vertices = np.array([vert.co for vert in used], np.float64)
    finally:
        shape.free()
    if exact and max(len(vertices), len(triangles)) > MAX_FACES:
        return hull(positions)
    return vertices, np.array(triangles, np.int32)


def automatic(positions, faces):
    """The convex shape for a mesh with this many faces, simplified if they are too many."""
    return hull(positions, exact=faces <= MAX_FACES)


def is_convex(points, polygons):
    """Whether all points are on one side of each polygon."""
    margin = 1e-3 * max(np.ptp(points, axis=0).max(), 1e-6)
    for polygon in polygons:
        corners = points[polygon]
        middle = corners.mean(axis=0)
        normal = np.cross(corners - middle, np.roll(corners, -1, axis=0) - middle).sum(axis=0)
        beyond = (points - middle) @ (normal / max(np.linalg.norm(normal), 1e-12))
        if beyond.max() > margin and beyond.min() < -margin:
            return False
    return True


def geometry(mesh):
    """(points, polygons) of a Blender mesh, without what isn't part of a face."""
    polygons = [list(polygon.vertices) for polygon in mesh.polygons]
    used = sorted({i for polygon in polygons for i in polygon})
    index = {vertex: i for i, vertex in enumerate(used)}
    return np.array([mesh.vertices[i].co for i in used]).reshape(-1, 3), [[index[i] for i in p] for p in polygons]


def _convex_pieces(points, polygons):
    """The same for each separate piece. If that leaves shapes that aren't convex, corners in the same place count as
    joined, too."""
    pieces = list(_pieces(points, polygons, range(len(points))))
    if all(len(faces) > 3 and is_convex(corners, faces) for corners, faces in pieces):
        return pieces
    _, same = np.unique(np.round(points, 5), axis=0, return_inverse=True)
    return list(_pieces(points, polygons, same.ravel().tolist()))


def _pieces(points, polygons, same):
    """same: a number for each point, equal for those that count as joined."""
    group = list(range(len(same)))

    def root(i):
        while group[i] != i:
            group[i] = i = group[group[i]]
        return i
    for polygon in polygons:
        for i in polygon[1:]:
            group[root(same[i])] = root(same[polygon[0]])
    found = {}
    for polygon in polygons:
        found.setdefault(root(same[polygon[0]]), []).append(polygon)
    for faces in found.values():
        used = sorted({i for polygon in faces for i in polygon})
        index = {vertex: i for i, vertex in enumerate(used)}
        yield points[used], [[index[i] for i in polygon] for polygon in faces]


# ------------------------------------------------------------------ objects

def is_collision(obj):
    return obj.type in MESH_TYPES and obj.name.upper().startswith(PREFIX) and TYPE_KEY not in obj


def partner(obj):
    """The object that a UCX_ object is the collision of, or None."""
    name = obj.name[len(PREFIX):]
    for tail in ("", r"_\d+", r"\.\d+", r"_\d+\.\d+"):
        found = bpy.data.objects.get(re.sub(tail + "$", "", name))
        if found and found.type in MESH_TYPES and not is_collision(found):
            return found
    return None


def has_shapes(obj):
    """Whether there is a UCX_ object for this one, or for another one with the same mesh."""
    return any(is_collision(other) and (mesh := partner(other)) and (mesh == obj or mesh.data == obj.data)
               for other in bpy.data.objects)


def sphere(positions):
    """The sphere as wide as something: (center, radius)."""
    low, high = positions.min(axis=0), positions.max(axis=0)
    return tuple(map(float, (low + high) / 2)), float((high - low).max() / 2)


class Pairs:
    """Which objects have others for their collision."""

    def __init__(self, context, scale):
        self.depsgraph, self.scale, self.warnings = context.evaluated_depsgraph_get(), scale, []
        self.found, self.by_mesh = {}, {}
        in_scene = set(context.scene.objects)
        for obj in sorted(filter(is_collision, bpy.data.objects), key=lambda obj: obj.name):
            if mesh := partner(obj):
                self.found.setdefault(mesh, []).append(obj)
            elif obj in in_scene:
                self.warnings.append(f"{obj.name}: there is no mesh called {obj.name[len(PREFIX):]}, left out")
        for obj in self.found:
            self.by_mesh.setdefault(obj.data, obj)

    def owner(self, obj):
        """The object whose collision this one has: its own, or that of another one with the same mesh."""
        return obj if obj in self.found else self.by_mesh.get(obj.data)

    def is_arranged(self, owner):
        """Whether modifiers make several of its shapes. Then these are for all of its instances together."""
        return any(modifier.show_viewport and modifier.type in {'ARRAY', 'NODES'}
                   for obj in self.found[owner] for modifier in obj.modifiers)

    def _geometry(self, obj):
        """geometry() of the object as its modifiers leave it, with the instances that geometry nodes make."""
        evaluated = obj.evaluated_get(self.depsgraph)
        points, polygons = geometry(evaluated.to_mesh())
        evaluated.to_mesh_clear()
        if any(modifier.type == 'NODES' for modifier in obj.modifiers):
            for instance in self.depsgraph.object_instances:
                if not instance.is_instance or not obj == instance.parent.original == instance.object.original:
                    continue
                more, sides = geometry(instance.object.data)
                place = np.array(instance.parent.matrix_world.inverted_safe() @ instance.matrix_world)
                polygons = [*polygons, *([i + len(points) for i in side] for side in sides)]
                points = np.concatenate([points, more @ place[:3, :3].T + place[:3, 3]])
        return points, polygons

    def shapes(self, owner, matrix, place=Matrix()):
        """The convex shapes for an owner, in Unreal's units and axes: [(vertices, triangles)]. `matrix` is what its
        mesh is exported with, `place` where the mesh is in the object's own space."""
        result = []
        for obj in self.found[owner]:
            points, polygons = self._geometry(obj)
            if not polygons:
                self.warnings.append(f"{obj.name}: has no faces, left out")
                continue
            total = np.array(matrix.to_3x3().to_4x4() @ place.inverted_safe() @
                             owner.matrix_world.inverted_safe() @ obj.matrix_world)
            points = (points @ total[:3, :3].T + total[:3, 3]) * (self.scale, -self.scale, self.scale)
            for corners, faces in _convex_pieces(points, polygons):
                if not is_convex(corners, faces):
                    self.warnings.append(f"{obj.name}: collision has to be convex, exported as the convex shape around "
                                         "each piece")
                result.append(automatic(corners, sum(len(face) - 2 for face in faces)))
        return result
