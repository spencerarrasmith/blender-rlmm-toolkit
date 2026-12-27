# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender's NLA tracks as the animation of Matinees, the Kismet nodes that move things.

A Matinee plays one track by its name. If several objects have a track with that name, it moves all of them, and time
starts where the first strip of these tracks does. Blender does the evaluating, one frame at a time, so everything
that moves an object counts: any interpolation, several strips, repeats, modifiers, parents and constraints. What
isn't part of the track stands still meanwhile.

A Matinee turns with angles around three axes, and between its keys it moves in straight lines. Keys that such a line
goes through anyway are left out.
"""
import contextlib
import math

import numpy as np
from bpy_extras.anim_utils import action_get_channelbag_for_slot
from mathutils import Matrix, Vector

from ..udk import classes as udk

MIRROR = Matrix.Diagonal((1, -1, 1))    # from Blender's axes to Unreal's
PLACE_ERROR, TURN_ERROR = 0.05, 0.02    # how far off keys may be, in Unreal units and in degrees
SAME = 1e-5                             # what doesn't differ by more doesn't move
JUST_BEFORE = 0.01                      # in frames: where a jump starts
JUMP = 4                                # how many times more than in the frames around it something moves in a jump
_TRANSFORMS = ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")


# ------------------------------------------------------------------ tracks

def tracks(scene, name=None):
    """[(object, track)] of all NLA tracks, or those with a name."""
    return [(obj, track) for obj in scene.objects if obj.animation_data for track in obj.animation_data.nla_tracks
            if name is None or track.name == name]


def track_names(scene):
    return sorted({track.name for _, track in tracks(scene) if track.strips})


def span(scene, name):
    """(first frame, last frame, how many objects have it) of the tracks with a name. None if there are none."""
    found = tracks(scene, name)
    strips = [strip for _, track in found for strip in track.strips if not strip.mute]
    if not strips:
        return None
    return min(strip.frame_start for strip in strips), max(strip.frame_end for strip in strips), len(found)


def seconds(scene, frames):
    return frames * scene.render.fps_base / scene.render.fps


# ------------------------------------------------------------------ evaluation

def _strips(strips):
    for strip in strips:
        yield strip
        yield from _strips(strip.strips)                        # of a meta strip


def _values(obj):
    """[(data path, value)] of all that the object's animation changes."""
    animation, actions = obj.animation_data, []
    if animation.action:
        actions.append((animation.action, animation.action_slot))
    for track in animation.nla_tracks:
        actions += [(strip.action, strip.action_slot) for strip in _strips(track.strips) if strip.action]
    paths = dict.fromkeys(_TRANSFORMS)
    for action, slot in actions:
        if slot and (bag := action_get_channelbag_for_slot(action, slot)):
            paths.update(dict.fromkeys(curve.data_path for curve in bag.fcurves))
    values = []
    for path in paths:
        with contextlib.suppress(ValueError):                   # it animates something that isn't there
            value = obj.path_resolve(path)
            values.append((path, value[:] if hasattr(value, "__len__") and not isinstance(value, str) else value))
    return values


def _put(obj, values):
    for path, value in values:
        with contextlib.suppress(AttributeError, TypeError, ValueError, KeyError):              # read-only
            _put_one(obj, path, value)


def _put_one(obj, path, value):
    owner, dot, name = path.rpartition(".")
    if path.endswith("]") and '["' in path:                     # a custom property
        owner, _, name = path.rpartition('["')
        (obj.path_resolve(owner) if owner else obj)[name[:-2]] = value
    else:
        setattr(obj.path_resolve(owner) if dot else obj, name, value)


@contextlib.contextmanager
def _untouched(scene):
    """Puts back all that changes when a track is played on its own."""
    frame, kept = (scene.frame_current, scene.frame_subframe), []
    for obj in scene.objects:
        if (animation := obj.animation_data) and obj.is_editable:
            kept.append((obj, animation, animation.use_nla, animation.action, animation.action_slot,
                         [(track, track.mute, track.is_solo) for track in animation.nla_tracks], _values(obj)))
    try:
        yield [(obj, animation, values) for obj, animation, *_, values in kept]
    finally:
        for obj, animation, use_nla, action, slot, states, values in kept:
            for track, mute, solo in states:
                if track.is_solo != solo:
                    track.is_solo = solo
                track.mute = mute
            animation.use_nla = use_nla
            if action:
                animation.action = action
                animation.action_slot = slot
            _put(obj, values)
        scene.frame_set(frame[0], subframe=frame[1])


def _only(animated, name):
    """Leave nothing but the tracks with a name."""
    for obj, animation, values in animated:
        animation.action = None
        _put(obj, values)                                       # what the track doesn't change, but another one did
        animation.use_nla = True
        for track in animation.nla_tracks:
            if track.is_solo:
                track.is_solo = False
            track.mute = track.name != name


def _play(context, first, last, objects):
    """(frames, {object: [its matrix in each of them]}), with an extra frame just before each jump."""
    scene = context.scene

    def matrices(frame):
        scene.frame_set(math.floor(frame), subframe=frame - math.floor(frame))
        depsgraph = context.evaluated_depsgraph_get()
        return {obj: obj.evaluated_get(depsgraph).matrix_world.copy() for obj in objects}
    frames = [*(first + i for i in range(math.ceil(last - first))), last]
    found = [matrices(frame) for frame in frames]
    jumps = set()
    for obj in objects:
        spots = np.array([made[obj] for made in found])
        steps = np.abs(np.diff(spots, axis=0)).max(axis=(1, 2))
        around = np.maximum(np.r_[0, steps[:-1]], np.r_[steps[1:], 0])
        jumps |= set(np.nonzero(steps > np.maximum(JUMP * around, 0.05))[0] + 1)
    for i in sorted(jumps, reverse=True):
        frames.insert(i, frames[i] - JUST_BEFORE)
        found.insert(i, matrices(frames[i]))
    return frames, {obj: [made[obj] for made in found] for obj in objects}


# ------------------------------------------------------------------ keys

def angles(forward, up, vertical_yaw=0.0):
    """(pitch, yaw, roll) in radians of what has its X axis along `forward` and its Z axis along `up`, both in Unreal
    space. vertical_yaw: the yaw for something that points straight up or down, where any would do."""
    x = forward.normalized()
    z = (up - x * up.dot(x)).normalized()
    y = z.cross(x)
    flat = math.hypot(x.x, x.y)
    pitch = math.atan2(x.z, flat)
    yaw = math.atan2(x.y, x.x) if flat > 1e-6 else vertical_yaw
    level_y = Vector((-math.sin(yaw), math.cos(yaw), 0.0))      # the Y axis if there were no roll
    roll = math.atan2(z.dot(level_y), y.dot(level_y))
    return pitch, yaw, roll


def _axes(rotation):
    """The matrix of a rotator, with the axes of what it turns as columns. The opposite of angles()."""
    (sp, cp), (sy, cy), (sr, cr) = ((math.sin(part * math.tau / 65536), math.cos(part * math.tau / 65536))
                                    for part in rotation)
    return Matrix(((cp * cy, sr * sp * cy - cr * sy, -cr * sp * cy - sr * sy),
                   (cp * sy, sr * sp * sy + cr * cy, cy * sr - cr * sp * sy),
                   (sp, -sr * cp, cr * cp)))


def _nearest(turn, last):
    """(roll, pitch, yaw) in degrees for a matrix, as the full turns and the way around that are closest to `last`."""
    pitch, yaw, roll = map(math.degrees, angles(turn.col[0], turn.col[2], math.radians(last[2])))
    ways = [[angle + 360 * round((before - angle) / 360) for angle, before in zip(way, last)]
            for way in ((roll, pitch, yaw), (roll + 180, 180 - pitch, yaw + 180))]
    return min(ways, key=lambda way: sum(abs(angle - before) for angle, before in zip(way, last)))


def _fewest(times, values, error):
    """[(time, value)] of the keys that straight lines between them need to stay within `error`."""
    if np.ptp(values) <= error:
        return [(0.0, float(values[0]))]
    keep, parts = {0, len(times) - 1}, [(0, len(times) - 1)]
    while parts:
        start, end = parts.pop()
        if end - start < 2:
            continue
        inside = slice(start + 1, end)
        off = np.abs(values[inside] - np.interp(times[inside], times[[start, end]], values[[start, end]]))
        if off.max() > error:
            middle = start + 1 + int(off.argmax())
            keep.add(middle)
            parts += [(start, middle), (middle, end)]
    return [(float(times[i]), float(values[i])) for i in sorted(keep)]


def _keys(times, matrices, placed, item, scale, relative):
    """The six curves of an actor. placed: its object's matrix when the actor was made from it."""
    origin, start, _ = placed.decompose()
    axes, middle = _axes(item.rotation), Vector(item.location)
    base = MIRROR @ origin * scale
    rows, last = [], (0.0, 0.0, 0.0)
    for matrix in matrices:
        spot, turn, _ = matrix.decompose()
        moved = MIRROR @ (turn @ start.inverted()).to_matrix() @ MIRROR
        place, turned = MIRROR @ spot * scale + moved @ (middle - base), moved @ axes
        if relative:                                            # to where it is in the map
            place, turned = axes.transposed() @ (place - middle), axes.transposed() @ turned
        last = _nearest(turned, last)
        rows.append((*place, *last))
    return [_fewest(times, values, PLACE_ERROR if i < 3 else TURN_ERROR)
            for i, values in enumerate(np.array(rows, dtype=np.float64).T)]


def _can_move(item):
    if isinstance(item, udk.MeshActor):
        return item.kind == "InterpActor"
    return isinstance(item, udk.Camera) or isinstance(item, udk.Point) and item.moves or \
        isinstance(item, udk.Volume) and item.kind.startswith("Dynamic")


def animations(context, wanted, bodies, scale, identifier):
    """{(track, relative): udk.Animation} and warnings, for a set of such pairs.
    bodies: {object: [(a copy's matrix, its place in the object or None, [what it is in the map])]}.
    identifier: makes a name from text that isn't in a set of others yet."""
    scene, made, warnings = context.scene, {}, []
    spans = {name: found for name in sorted({name for name, _ in wanted}) if (found := span(scene, name))}
    if not spans:
        return made, warnings
    if scene.is_nla_tweakmode:
        return made, ["Matinees can't be exported while a strip is in tweak mode. Press Tab in the NLA Editor to "
                      "leave it"]
    objects = [obj for obj in bodies if obj.name in scene.objects]
    with _untouched(scene) as animated:
        for name, (first, last, _) in spans.items():
            _only(animated, name)
            frames, played = _play(context, first, last, objects)
            times = np.array([seconds(scene, frame - first) for frame in frames])
            moving = [obj for obj, matrices in played.items()
                      if np.ptp(np.array(matrices), axis=0).max() > SAME]
            still = {obj.name for obj in moving if not any(
                _can_move(item) for *_, items in bodies[obj] for item in items)}
            if still:
                warnings.append(f"The track {name} moves what can't move in the game, such as StaticMeshActors: "
                                + ", ".join(sorted(still)))
            grown = [obj.name for obj in moving if obj.name not in still and np.ptp(
                np.array([matrix.to_scale() for matrix in played[obj]]), axis=0).max() > 1e-3]
            if grown:
                warnings.append(f"The track {name} changes the scale, which isn't exported: " + ", ".join(grown))
            for relative in (relative for track, relative in sorted(wanted) if track == name):
                animation = made[name, relative] = udk.Animation(float(times[-1]), relative)
                names = {"data"}                              # another connector of a Matinee
                for obj, (placed, place, items) in ((obj, body) for obj in moving for body in bodies[obj]):
                    items = [item for item in items if _can_move(item)]
                    if items:                                   # the parts of a mesh that was split move as one
                        path = [matrix @ place for matrix in played[obj]] if place else played[obj]
                        animation.groups.append(udk.AnimationGroup(identifier(obj.name, names), items, _keys(
                            times, path, placed, items[0], scale, relative)))
                    for item in items:
                        if isinstance(item, (udk.Point, udk.Volume)):
                            item.animated = True
    return made, warnings
