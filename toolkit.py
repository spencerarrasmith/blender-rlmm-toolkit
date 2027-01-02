# SPDX-License-Identifier: GPL-3.0-or-later
"""The folders that the user has set in RLMM Toolkit, the Windows program.

Its plugin for this add-on writes them to a file: https://github.com/spencerarrasmith/blender-rlmm-toolkit-plugin
They can change at any time, so get them when they are needed, and expect that there are none.
"""
import json
import os
from pathlib import Path

# The keys in the file
ROCKET_LEAGUE = "rocketLeague"          # has TAGame in it
DUMMY_ASSETS = "dummyAssets"            # has .upk files in it, also in subfolders

FOLDERS = ((ROCKET_LEAGUE, "Rocket League"), (DUMMY_ASSETS, "Dummy Assets"))


def folder(key):
    """One of the folders above as a Path, or None if it isn't set or doesn't exist anymore."""
    try:
        file = Path(os.environ["LOCALAPPDATA"], "RLMMToolkit", "BlenderToolkit", "folders.json")
        path = Path(json.loads(file.read_text("utf-8"))[key])
        return path if path.is_dir() else None
    except (OSError, ValueError, KeyError, TypeError):      # no toolkit, no such folder, or a damaged file
        return None
