# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser for Dummy Assets, in the same kind of shelf as the prefabs.

Blender can only show assets from its own files. So library.py makes one for each folder that is opened, with a stand-in
for everything that the folder's packages have. What a stand-in refers to is what counts for the export.

    contents    which folders, packages and assets there are, without any Blender code
    looks       what materials look like, as far as Dummy Assets tell
    thumbnails  the pictures
    library     the Blender files, and what is in them
    shelf       the shelf, its settings, and the work in the background
"""
