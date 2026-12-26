# SPDX-License-Identifier: GPL-3.0-or-later
"""Which Dropshot tiles are neighbors.

The ball damages the neighbors of the tile it hits, and when it's fully charged, their neighbors, too."""
import numpy as np

from .add import DROPSHOT_TILE, DROPSHOT_TILE_WIDTH, TYPE_KEY


def is_tile(obj):
    return obj.get(TYPE_KEY) == DROPSHOT_TILE


def near(i, places, sizes, teams, width=DROPSHOT_TILE_WIDTH):
    """The automatic neighbors of tile number i, as numbers: those of the same team one tile away.

    places, sizes and teams are arrays of all tiles. width is that of a tile of size 1."""
    reach = 1.05 * width * np.maximum(sizes, sizes[i])
    found = (np.linalg.norm(places - places[i], axis=1) < reach) & (teams == teams[i])
    found[i] = False
    return np.flatnonzero(found)


class Neighbors:
    """The neighbors of the tiles that are visible in a view layer. Instances of tiles aren't included."""

    def __init__(self, view_layer):
        self.tiles = [obj for obj in view_layer.objects if is_tile(obj) and obj.visible_get(view_layer=view_layer)]
        self._numbers = {obj: i for i, obj in enumerate(self.tiles)}
        self._arrays = (np.array([obj.matrix_world.translation for obj in self.tiles]),
                        np.array([max(obj.matrix_world.to_scale()) for obj in self.tiles]),
                        np.array([obj.rlmm.tile_team for obj in self.tiles]))

    def automatic(self, tile):
        return [self.tiles[i] for i in near(self._numbers[tile], *self._arrays)] if tile in self._numbers else []

    def of(self, tile):
        if tile.rlmm.tile_neighbor_mode == 'AUTO':
            return self.automatic(tile)
        return [item.object for item in tile.rlmm.tile_neighbors if item.object in self._numbers]
