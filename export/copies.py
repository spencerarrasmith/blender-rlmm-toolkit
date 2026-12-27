# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the modifiers of markers put them.

A mesh is exported as its modifiers leave it. That isn't enough for a boost pad or a particle system: the game draws
those itself, so all that counts is where they are. If modifiers make several of them, each has to become an actor.
To find these places, this compares the points of a marker's mesh before and after its modifiers."""
import contextlib
import itertools

import numpy as np
from mathutils import Matrix

from ..objects.add import (BLOCKING_VOLUME, DROPSHOT_TILE, DYNAMIC_TRIGGER_VOLUME, FORCE_VOLUME, GOAL, GRAVITY_VOLUME,
                           POST_PROCESS_VOLUME, TRIGGER_VOLUME, TYPE_KEY)

# Markers whose mesh is their shape in the game, so modifiers can change that, too
_SHAPED = {BLOCKING_VOLUME, DROPSHOT_TILE, DYNAMIC_TRIGGER_VOLUME, FORCE_VOLUME, GOAL, GRAVITY_VOLUME,
           POST_PROCESS_VOLUME, TRIGGER_VOLUME}

# Modifiers that move points, but keep their number and order
_MOVING = {'ARMATURE', 'CAST', 'CLOTH', 'CORRECTIVE_SMOOTH', 'CURVE', 'DISPLACE', 'HOOK', 'LAPLACIANDEFORM',
           'LAPLACIANSMOOTH', 'LATTICE', 'MESH_CACHE', 'MESH_DEFORM', 'MESH_SEQUENCE_CACHE', 'SHRINKWRAP',
           'SIMPLE_DEFORM', 'SMOOTH', 'SOFT_BODY', 'SURFACE_DEFORM', 'VOLUME_DISPLACE', 'WARP', 'WAVE'}
_COPYING = {'ARRAY', 'MIRROR'}
_EXACT = 1e-3                           # how far off points can be, compared to the size of the mesh


def _fit(points, moved):
    """The Matrix that takes points to where they moved, and whether it does so exactly. If not, because they were
    bent, it's the closest one without shearing."""
    middle, goal = points.mean(axis=0), moved.mean(axis=0)
    a, b = points - middle, moved - goal
    size = max(np.abs(a).max(), 1e-9)
    _, spread, axes = np.linalg.svd(a, full_matrices=False)
    rank = int((spread > 1e-5 * max(spread[0], 1e-9)).sum())
    turn = np.eye(3)                                            # its rows are where the axes go
    if rank >= 2:
        turn = np.linalg.lstsq(a, b, rcond=1e-5)[0]
        if rank == 2:                                           # flat: its normal goes along
            first, second = axes[0] @ turn, axes[1] @ turn
            normal = np.cross(first, second)
            length = max(np.linalg.norm(normal), 1e-12)
            turn += np.outer(np.cross(axes[0], axes[1]), normal / np.sqrt(length))
    exact = bool(np.abs(a @ turn - b).max() <= _EXACT * size)
    if not exact and rank >= 2:
        u, s, v = np.linalg.svd(a.T @ b)
        flip = np.array([1.0, 1.0, np.sign(np.linalg.det(u @ v)) * (np.sign(np.linalg.det(turn)) or 1.0)])
        turn = (u * flip) @ v * float((s * flip).sum() / (a * a).sum())
    turn = turn.round(5)                                        # without the noise of 32-bit coordinates
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = turn.T, (goal - middle @ turn).round(5)
    return Matrix(result.tolist()), exact


def _node_input(modifier, name):
    """The owner, key and value of a switch on a modifier with geometry nodes, or None."""
    for item in modifier.node_group.interface.items_tree:
        if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name == name:
            if item.socket_type != 'NodeSocketBool':
                return None
            if properties := getattr(modifier, "properties", None):     # since Blender 5.2
                return getattr(properties.inputs, item.identifier)
            return modifier, item.identifier
    return None


class _Marker:
    def __init__(self, obj):
        self.obj, self.modifiers = obj, [m for m in obj.modifiers if m.show_viewport]
        self.nodes = [m for m in self.modifiers if m.type == 'NODES' and m.node_group]
        self.shaped = obj[TYPE_KEY] in _SHAPED
        self.copying = [m for m in self.modifiers if m.type in _COPYING]
        self.moving = [m for m in self.modifiers if m.type in _MOVING]
        self._before = [(m, "show_viewport", True) for m in self.modifiers]

    def separate(self):
        """Keep the copies whole: nothing merged, added at the ends or left as an instance."""
        for modifier in self.modifiers:
            if modifier.type == 'ARRAY':
                self._change(modifier, use_merge_vertices=False, start_cap=None, end_cap=None)
            elif modifier.type == 'MIRROR':
                self._change(modifier, use_mirror_merge=False)
        for modifier in self.nodes:
            if modifier.node_group.name.partition(".")[0] != "Array":       # Blender's own
                continue
            for name, value in (("Merge", False), ("Realize Instances", True)):
                found = _node_input(modifier, name)
                if isinstance(found, tuple):
                    self._before.append((*found, found[0][found[1]]))
                    found[0][found[1]] = value
                elif found:
                    self._change(found, value=value)
        self.obj.update_tag()

    def _change(self, owner, **values):
        for name, value in values.items():
            self._before.append((owner, name, getattr(owner, name)))
            setattr(owner, name, value)

    def show(self, modifiers):
        for modifier in self.modifiers:
            if modifier.show_viewport != (modifier in modifiers):
                modifier.show_viewport = modifier in modifiers

    def restore(self):
        for owner, name, value in self._before:
            if name.startswith("Socket_"):                      # an input of geometry nodes
                owner[name] = value
            else:
                setattr(owner, name, value)
        self.obj.update_tag()

    def first(self):
        """The number of the first modifier that decides about places."""
        found = self.copying if self.shaped else self.copying + self.moving
        return min(map(self.modifiers.index, found), default=None)


def _read(mesh):
    points = np.empty(3 * len(mesh.vertices), np.float32)
    mesh.vertices.foreach_get("co", points)
    return points.reshape(-1, 3).astype(np.float64)


def _points(context, markers):
    """{object: its points as an array}, with those of the instances that its modifiers make."""
    depsgraph = context.evaluated_depsgraph_get()
    found = {}
    for marker in markers:
        evaluated = marker.obj.evaluated_get(depsgraph)
        found[marker.obj] = [_read(evaluated.to_mesh())]        # .data has no modifiers in Edit Mode
        evaluated.to_mesh_clear()
    if any(marker.nodes for marker in markers):
        for instance in depsgraph.object_instances:
            if not instance.is_instance or (obj := instance.parent.original) not in found \
                    or instance.object.type != 'MESH' or instance.object.original != obj:
                continue
            place = np.array(instance.parent.matrix_world.inverted_safe() @ instance.matrix_world)
            found[obj].append(_read(instance.object.data) @ place[:3, :3].T + place[:3, 3])
    return {obj: np.concatenate(parts) for obj, parts in found.items()}


def _places(points, moved):
    """[(Matrix, whether it's exact)] for each copy of the points, or None if these aren't copies of them."""
    if not len(points) or len(moved) % len(points):
        return None
    return [_fit(points, part) for part in moved.reshape(-1, *points.shape)]


def _sort_nodes(context, markers):
    """Find out which geometry nodes make copies, or only move things, by trying each alone."""
    markers = [marker for marker in markers if marker.nodes]
    if not markers:
        return
    for marker in markers:
        marker.show(())
    before = _points(context, markers)
    for tried in itertools.zip_longest(*(marker.nodes for marker in markers)):
        for marker, modifier in zip(markers, tried):
            marker.show((modifier,))
        after = _points(context, markers)
        for marker, modifier in zip(markers, tried):
            places = _places(before[marker.obj], after[marker.obj]) if modifier else None
            if places and len(places) > 1 and all(exact for _, exact in places):
                marker.copying.append(modifier)
            elif places is not None and len(places) < 2:
                marker.moving.append(modifier)


@contextlib.contextmanager
def found(context, skip=()):
    """While this lasts, markers have none of the modifiers that decide where they are. Gives {object: [the Matrix of
    each of its copies, in the object's own space]}, only for objects with such modifiers, and warnings."""
    objects = {instance.object.original: None for instance in context.evaluated_depsgraph_get().object_instances}
    markers = [_Marker(obj) for obj in objects if obj.get(TYPE_KEY) and obj.type == 'MESH' and obj not in skip
               and any(m.show_viewport for m in obj.modifiers)]
    result, warnings = {}, []
    try:
        if markers:
            for marker in markers:
                marker.separate()
            _sort_nodes(context, markers)
            for marker in markers:
                marker.show(marker.modifiers[:marker.first()])
            before = _points(context, markers)
            for marker in markers:
                start = marker.first()
                marker.show([m for i, m in enumerate(marker.modifiers)
                             if start is None or i < start or m in marker.copying or m in marker.moving])
            after = _points(context, markers)
            for marker in markers:
                start = marker.first()
                if start is None:
                    continue
                places = _places(before[marker.obj], after[marker.obj])
                if places is None:
                    warnings.append(f"{marker.obj.name}: can't tell its copies apart, exported without its modifiers")
                else:
                    result[marker.obj] = [place for place, _ in places]
                marker.show([m for i, m in enumerate(marker.modifiers)
                             if m not in marker.copying and (i < start or m not in marker.moving)])
        yield result, warnings
    finally:
        for marker in markers:
            marker.restore()
