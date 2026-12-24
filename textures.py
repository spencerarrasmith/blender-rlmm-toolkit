# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns pictures into textures: power of two sizes, mipmaps and DXT1 compression. Knows nothing about
Blender. Pictures are (height, width, 3) arrays of uint8 with the top row first.
"""
import numpy as np

from .udk_classes import Texture
from .udk_definitions import MAX_TEXTURE_SIZE

_BLOCKS_AT_ONCE = 1 << 15               # keeps the memory it takes in check


# ------------------------------------------------------------------ colors

def _to_linear(values):
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


def _to_srgb(values):
    return np.where(values <= 0.0031308, values * 12.92, 1.055 * np.maximum(values, 1e-9) ** (1 / 2.4) - 0.055)


def to_bytes(values, srgb=False):
    """uint8 from floats of 0 to 1, or from linear light if they should become sRGB."""
    values = np.clip(values, 0.0, 1.0)
    return ((_to_srgb(values) if srgb else values) * 255 + 0.5).astype(np.uint8)


_LINEAR = _to_linear(np.arange(256) / 255).astype(np.float32)


# ------------------------------------------------------------------ sizes

def texture_size(width, height, limit=MAX_TEXTURE_SIZE):
    """The nearest power of two for each side, from 4 to `limit`, which has to be one too."""
    return tuple(min(max(1 << round(float(np.log2(side))), 4), limit) for side in (width, height))


def _halved(picture, axis):
    size = picture.shape[axis] // 2 * 2
    picture = np.moveaxis(picture, axis, 0)[:size]
    return np.moveaxis((picture[0::2] + picture[1::2]) / 2, 0, axis)


def _resized(picture, axis, size):
    """One side of a float picture resampled. The texture repeats, so its edges blend into each other."""
    while picture.shape[axis] >= size * 2:
        picture = _halved(picture, axis)
    old = picture.shape[axis]
    if old == size:
        return picture
    at = (np.arange(size) + 0.5) * old / size - 0.5
    first = np.floor(at).astype(int)
    shape = [1, 1, 1]
    shape[axis] = size
    part = (at - first).astype(np.float32).reshape(shape)
    return picture.take(first % old, axis) * (1 - part) + picture.take((first + 1) % old, axis) * part


# ------------------------------------------------------------------ DXT1

def _pack565(colors):
    """The nearest 16-bit colors, and what they look like as floats of 0 to 255."""
    levels = np.array([31, 63, 31], np.float32)
    parts = np.clip(np.round(colors * levels / 255), 0, levels).astype(np.int32)
    return parts[..., 0] << 11 | parts[..., 1] << 5 | parts[..., 2], parts * (255 / levels)


def _single_table(levels):
    """For every byte: the two values of a channel for which 2/3 of one and 1/3 of the other come closest."""
    values = np.arange(levels + 1) * 255 / levels
    mixed = (2 * values[:, None] + values[None, :]) / 3
    # Of equally good pairs, take the closest together
    cost = np.abs(mixed[None] - np.arange(256)[:, None, None]) + np.abs(values[:, None] - values[None, :])[None] * 1e-3
    best = cost.reshape(256, -1).argmin(axis=1)
    return best // (levels + 1), best % (levels + 1)


_SINGLE_5, _SINGLE_6 = _single_table(31), _single_table(63)


def _blocks(picture):
    """(blocks, 16, 3): the pixels of each 4x4 block. Pictures smaller than a block are repeated."""
    height, width = picture.shape[:2]
    if height < 4 or width < 4:
        picture = np.tile(picture, (-(-4 // height), -(-4 // width), 1))[:max(height, 4), :max(width, 4)]
        height, width = picture.shape[:2]
    return picture.reshape(height // 4, 4, width // 4, 4, 3).swapaxes(1, 2).reshape(-1, 16, 3)


def _fit(pixels, ends):
    """Quantize both ends of each block's line of colors, and pick the nearest of its four colors per pixel."""
    codes, colors = _pack565(ends)
    first, second = colors[:, 0], colors[:, 1]
    palette = np.stack([first, second, (2 * first + second) / 3, (first + 2 * second) / 3], axis=1)
    distance = ((pixels[:, :, None] - palette[:, None]) ** 2).sum(axis=3)
    chosen = distance.argmin(axis=2)
    return codes, chosen, np.take_along_axis(distance, chosen[:, :, None], 2)[:, :, 0].sum(axis=1)


def _encode(pixels):
    """8 bytes for each block of (blocks, 16, 3) floats."""
    middle = pixels.mean(axis=1, keepdims=True)
    offsets = pixels - middle
    spread = np.einsum("bpi,bpj->bij", offsets, offsets)
    axis = spread[np.arange(len(spread)), np.einsum("bii->bi", spread).argmax(axis=1)] + 1e-6
    for _ in range(4):                                          # towards the direction the colors vary most in
        axis = np.einsum("bij,bj->bi", spread, axis) + 1e-6
        axis /= np.abs(axis).max(axis=1, keepdims=True)
    axis /= np.linalg.norm(axis, axis=1, keepdims=True)
    along = np.einsum("bpi,bi->bp", offsets, axis)
    reach = np.stack([along.max(axis=1), along.min(axis=1)], axis=1)
    ends = np.clip(middle + reach[:, :, None] * axis[:, None], 0, 255)
    codes, chosen, error = _fit(pixels, ends)

    # With the choices made, solve for the two ends that suit them best. Keep that where it's better.
    weight = np.array([1, 0, 2 / 3, 1 / 3], np.float32)[chosen]
    aa, bb, ab = (weight ** 2).sum(1), ((1 - weight) ** 2).sum(1), (weight * (1 - weight)).sum(1)
    left, right = (np.einsum("bp,bpi->bi", w, pixels) for w in (weight, 1 - weight))
    scale = aa * bb - ab ** 2
    solvable = scale > 1e-3
    scale = np.where(solvable, scale, 1)[:, None]
    solved = np.clip(np.stack([(left * bb[:, None] - right * ab[:, None]) / scale,
                               (right * aa[:, None] - left * ab[:, None]) / scale], axis=1), 0, 255)
    new_codes, new_chosen, new_error = _fit(pixels, np.where(solvable[:, None, None], solved, ends))
    better = new_error < error
    codes[better], chosen[better] = new_codes[better], new_chosen[better]

    # Blocks of one color can come closer than the 16-bit colors do, by mixing two of them
    single = (pixels == pixels[:, :1]).all(axis=(1, 2))
    red, green, blue = pixels[single, 0].astype(np.uint8).T
    codes[single] = np.stack([_SINGLE_5[end][red] << 11 | _SINGLE_6[end][green] << 5 | _SINGLE_5[end][blue]
                              for end in (0, 1)], axis=1)
    chosen[single] = 2

    # The larger code has to come first, or the block would have only three colors
    swapped = codes[:, 0] < codes[:, 1]
    codes[swapped] = codes[swapped][:, ::-1]
    chosen[swapped] ^= 1
    chosen[codes[:, 0] == codes[:, 1]] = 0
    out = np.empty(len(pixels), np.dtype([("codes", "<u2", 2), ("chosen", "<u4")]))
    out["codes"] = codes
    out["chosen"] = (chosen.astype(np.uint32) << (2 * np.arange(16, dtype=np.uint32))).sum(axis=1)
    return out.tobytes()


def dxt1(picture):
    blocks = _blocks(picture)
    return b"".join(_encode(blocks[i:i + _BLOCKS_AT_ONCE].astype(np.float32))
                    for i in range(0, len(blocks), _BLOCKS_AT_ONCE))


# ------------------------------------------------------------------ textures

def texture(name, picture, srgb=True, normal=False, mipmaps=True, resize=True, limit=MAX_TEXTURE_SIZE):
    """A picture as a udk_classes.Texture. Its size becomes a power of two.

    Without `resize`, other sizes stay as they are, if neither side is over `limit`. Those can't have mipmaps, and only
    a multiple of 4 can be compressed."""
    height, width = picture.shape[:2]
    if (width, height) != texture_size(width, height) and not resize and max(width, height) <= limit:
        if width % 4 == height % 4 == 0:
            return Texture(name, width, height, "PF_DXT1", [(width, height, dxt1(picture))], srgb, normal, False)
        pixels = np.dstack([picture[:, :, ::-1], np.full((height, width), 255, np.uint8)])
        return Texture(name, width, height, "PF_A8R8G8B8", [(width, height, pixels.tobytes())], srgb, normal, False)
    width, height = texture_size(width, height, limit)
    resize = (height, width) != picture.shape[:2]
    # Averages only look right in linear light
    levels = [] if resize else [picture]
    current = None
    if resize or mipmaps:
        current = _LINEAR[picture] if srgb else picture.astype(np.float32) / 255
        current = _resized(_resized(current, 0, height), 1, width)

    def finished(values):
        if normal:
            values = values * 2 - 1
            values = values / np.maximum(np.linalg.norm(values, axis=2, keepdims=True), 1e-6) / 2 + 0.5
        return to_bytes(values, srgb)

    if resize:
        levels.append(finished(current))
    while mipmaps and max(current.shape[:2]) > 1:
        for axis in (0, 1):
            if current.shape[axis] > 1:
                current = _halved(current, axis)
        levels.append(finished(current))
    mips = [(max(level.shape[1], 4), max(level.shape[0], 4), dxt1(level)) for level in levels]      # as UDK does
    return Texture(name, width, height, "PF_DXT1", mips, srgb, normal, mipmaps)


def plain_texture(name, color, srgb=True, normal=False):
    """One color, exactly."""
    size, (red, green, blue) = 8, (int(value) for value in color)
    return Texture(name, size, size, "PF_A8R8G8B8", [(size, size, bytes([blue, green, red, 255]) * size * size)],
                   srgb, normal, False)
