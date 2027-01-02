# SPDX-License-Identifier: GPL-3.0-or-later
"""Pictures of assets and folders, as (SIZE, SIZE, 4) arrays of floats from 0 to 1. Their first row is at the top.

Drawn with NumPy, because that works without a window, and takes a fraction of the time of a render."""
import functools

import numpy as np

from . import contents

SIZE = 128
STRIP = 6                               # pixels at the bottom that tell what kind of asset it is, as in UDK
COLORS = {contents.STATIC_MESH: (0.15, 0.75, 0.80), contents.SKELETAL_MESH: (0.80, 0.35, 0.75),
          contents.MATERIAL: (0.25, 0.75, 0.30), contents.TEXTURE: (0.85, 0.25, 0.20),
          contents.PARTICLE_SYSTEM: (0.95, 0.85, 0.35), contents.SOUND: (0.30, 0.45, 0.95)}

_CAMERA = np.array((0.5, -0.75, 0.45)) / np.linalg.norm((0.5, -0.75, 0.45))     # where it is, seen from the mesh
_RIGHT = np.cross((0.0, 0.0, 1.0), _CAMERA) / np.linalg.norm(np.cross((0.0, 0.0, 1.0), _CAMERA))
_UP = np.cross(_CAMERA, _RIGHT)
_LIGHT = np.array((0.15, -0.55, 0.82)) / np.linalg.norm((0.15, -0.55, 0.82))
_DENSITY = 4.0                          # points on each pixel of a triangle
_MAX_POINTS = 120_000
_GRAY = 0.78


def finish(picture, kind):
    """Add the strip."""
    picture = picture.copy()
    picture[-STRIP:] = (*COLORS[kind], 1.0)
    return picture


def mesh(geometry):
    """A mesh in Unreal space. It's drawn as many points, of which the closest counts, so no triangle needs a loop."""
    flip = np.array((1.0, -1.0, 1.0))                           # Unreal's Y points the other way
    positions, normals = geometry.positions * flip, geometry.normals * flip
    triangles = geometry.triangles
    flat = np.column_stack([positions @ _RIGHT, positions @ _UP])
    used = flat[np.unique(triangles)]
    low, high = used.min(axis=0), used.max(axis=0)
    room = SIZE - STRIP
    scale = 0.9 * room / max((high - low).max(), 1e-6)
    flat = (flat - (low + high) / 2) * scale + (SIZE / 2, room / 2 + STRIP)

    a, b, c = (flat[triangles[:, i]] for i in range(3))
    (ux, uy), (vx, vy) = (b - a).T, (c - a).T
    areas = (ux * vy - uy * vx) / 2
    if (areas > 0).any():                                       # what faces away would only shine through
        triangles, areas = triangles[areas > 0], areas[areas > 0]
    wanted = np.abs(areas) * _DENSITY + 1
    counts = np.ceil(wanted * min(1.0, _MAX_POINTS / wanted.sum())).astype(int)
    chosen = triangles[np.repeat(np.arange(len(triangles)), counts)]
    random = np.random.default_rng(0).random((len(chosen), 2)).astype(np.float32)
    root = np.sqrt(random[:, 0])
    weights = np.column_stack([1 - root, root * (1 - random[:, 1]), root * random[:, 1]])

    def spread(values):
        return np.einsum("ij,ij...->i...", weights, values[chosen])

    x, y = np.clip(spread(flat).astype(int), 0, SIZE - 1).T
    order = np.argsort(spread(positions @ _CAMERA), kind="stable")      # the last one to be written stays
    normal = spread(normals)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-6)
    light = _GRAY * (0.35 + 0.65 * np.clip(normal @ _LIGHT, 0.0, 1.0))
    picture = np.zeros((SIZE, SIZE, 4), np.float32)
    picture[SIZE - 1 - y[order], x[order]] = np.column_stack([light] * 3 + [np.ones(len(light))])[order]
    return _without_holes(picture)


def _without_holes(picture):
    """Fill pixels that no point has hit, if most of those around them were."""
    around = sum(np.roll(picture, (down, right), (0, 1)) for down in (-1, 0, 1) for right in (-1, 0, 1)
                 if down or right)
    holes = (picture[:, :, 3] == 0) & (around[:, :, 3] >= 5)
    picture[holes] = around[holes] / around[holes][:, 3:]
    return picture


def texture(pixels):
    """Without its transparency, which often is something else. `pixels` may be None, if it has none."""
    if pixels is None:
        pixels = np.full((1, 1, 4), 128, np.uint8)
    height, width = pixels.shape[:2]
    room = SIZE - STRIP
    scale = room / max(height, width)
    down, across = max(1, round(height * scale)), max(1, round(width * scale))
    rows = np.arange(down) * height // down
    columns = np.arange(across) * width // across
    picture = np.zeros((SIZE, SIZE, 4), np.float32)
    top, left = (room - down) // 2, (SIZE - across) // 2
    picture[top:top + down, left:left + across, :3] = pixels[rows[:, None], columns, :3] / 255
    picture[top:top + down, left:left + across, 3] = 1.0
    return picture


@functools.cache
def _ball():
    """(which pixels are on it, how bright each is, its rows and columns in a texture)"""
    room, radius = SIZE - STRIP, 0.46 * (SIZE - STRIP)
    y, x = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
    x, y = (x - SIZE / 2 + 0.5) / radius, (room / 2 - 0.5 - y) / radius
    on = x * x + y * y < 1
    depth = np.sqrt(np.clip(1 - x * x - y * y, 0, 1))
    light = 0.3 + 0.8 * np.clip(-0.4 * x + 0.6 * y + 0.69 * depth, 0, 1)
    column, row = np.arctan2(x, depth) / np.pi + 0.5, 0.5 - np.arcsin(np.clip(y, -1, 1)) / np.pi
    return on, light[on], row[on], column[on]


def material(look):
    """A ball with a texture or a color, as looks.py finds them."""
    on, light, row, column = _ball()
    if look is None:                                            # unknown, which the checkers of its surface also show
        color = np.where((np.floor(row * 8) + np.floor(column * 8)) % 2, 0.45, 0.65)[:, None].repeat(3, axis=1)
    elif isinstance(look, np.ndarray):
        height, width = look.shape[:2]
        color = look[(row * height).astype(int) % height, (column * 2 * width).astype(int) % width, :3] / 255
    else:
        color = np.tile(np.array(look, np.float32), (len(light), 1))
    picture = np.zeros((SIZE, SIZE, 4), np.float32)
    picture[on] = np.column_stack([np.clip(color * light[:, None], 0, 1), np.ones(len(light))])
    return picture


# ------------------------------------------------------------------ symbols

def _symbol(draw):
    """A cached picture from a function of x and y, from -1 to 1 and up. It returns [(where, color)], the last on top.
    Drawn in twice the size for smooth edges."""
    @functools.wraps(draw)
    def made():
        y, x = np.mgrid[0:2 * SIZE, 0:2 * SIZE].astype(np.float32)
        room = 2 * (SIZE - STRIP)
        picture = np.zeros((2 * SIZE, 2 * SIZE, 4), np.float32)
        for where, color in draw((x + 0.5) / SIZE - 1, 1 - (y + 0.5) / (room / 2)):
            picture[where] = (*color, 1.0)
        alpha = picture[:, :, 3:]
        total = (picture * alpha).reshape(SIZE, 2, SIZE, 2, 4).sum(axis=(1, 3))
        count = np.maximum(alpha.reshape(SIZE, 2, SIZE, 2, 1).sum(axis=(1, 3)), 1e-6)
        return np.concatenate([total[:, :, :3] / count, total[:, :, 3:] / 4], axis=2)
    return functools.cache(made)


@_symbol
def empty_mesh(x, y):
    """A cube, for meshes without any faces."""
    top = np.abs(x) / 0.62 + np.abs(y - 0.33) / 0.33 < 1
    side = (np.abs(x) < 0.62) & (y < 0.33 - 0.33 * (1 - np.abs(x) / 0.62)) & (y > -0.33 - 0.33 * (1 - np.abs(x) / 0.62))
    return [(side & (x < 0), (0.55,) * 3), (side & (x >= 0), (0.38,) * 3), (top, (0.75,) * 3)]


@_symbol
def particle_system(x, y):
    found = []
    for i, (size, light) in enumerate(((0.16, 1.0), (0.11, 0.9), (0.13, 0.75), (0.08, 0.95), (0.1, 0.8), (0.07, 0.7),
                                       (0.12, 0.6), (0.06, 0.9), (0.09, 0.65))):
        turn, far = i * 2.4, 0.26 * i ** 0.5
        where = np.hypot(x - far * np.cos(turn), y - far * np.sin(turn)) < size
        found.append((where, (light, 0.85 * light, 0.4 * light)))
    return found


@_symbol
def sound(x, y):
    gray, far = (0.8,) * 3, np.hypot(x + 0.15, y)
    horn = (x > -0.45) & (x < -0.05) & (np.abs(y) < 0.18 + 0.75 * np.clip(x + 0.35, 0, 1))
    waves = (np.abs(y) < 0.8 * (x + 0.15)) & ((np.abs(far - 0.42) < 0.05) | (np.abs(far - 0.66) < 0.05))
    return [((x > -0.65) & (x < -0.4) & (np.abs(y) < 0.18), gray), (horn, gray), (waves, gray)]


def _folder(x, y):
    back, front = (0.62, 0.48, 0.20), (0.90, 0.72, 0.34)
    return [((np.abs(x + 0.35) < 0.35) & (np.abs(y - 0.45) < 0.12), back),
            ((np.abs(x) < 0.7) & (np.abs(y) < 0.45), back), ((np.abs(x) < 0.7) & (np.abs(y + 0.1) < 0.4), front)]


@_symbol
def folder(x, y):
    return _folder(x, y)


@_symbol
def folder_up(x, y):
    dark = (0.25, 0.18, 0.05)
    return [*_folder(x, y), ((np.abs(x) < 0.07) & (np.abs(y + 0.15) < 0.2), dark),
            ((np.abs(x) < 0.22 - (y + 0.02)) & (y > -0.02) & (y < 0.2), dark)]
