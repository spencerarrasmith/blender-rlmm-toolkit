# SPDX-License-Identifier: GPL-3.0-or-later
"""A progress bar in the middle of Blender's status bar.

Blender can't draw while an operator runs, unless the operator asks for it. That's what this does."""
import contextlib
import io
import time

import bpy

# Between two updates. Each draws the whole window, which can take a while in large scenes
_PAUSE = 0.1                    # at least this many seconds
_REST = 4                       # and this many times as long as the last one took
_WIDTH = 2.0                    # in buttons


class Progress:
    """Used in a `with` statement. Without a context or a window, as in scripts, it shows nothing."""

    def __init__(self, context=None):
        self._context, self._visible = context, bool(context and context.window) and not bpy.app.background
        self._share, self._text, self._next = 0.0, "", time.monotonic() + _PAUSE
        self._start, self._end, self._done, self._total = 0.0, 0.0, 0.0, 1.0

    def __enter__(self):
        return self

    def __exit__(self, *error):
        if self._visible:
            self._context.workspace.status_text_set(None)

    def stage(self, text, end, total):
        """Go on to the next part of the work, which fills the bar up to `end`. `total`: the sum of its steps."""
        self._start, self._end, self._done, self._total = self._end, end, 0.0, total or 1.0
        self._text = text
        self.step(0)

    def step(self, size):
        self._done += size
        self._share = self._start + (self._end - self._start) * min(self._done / self._total, 1.0)
        if time.monotonic() > self._next:
            self._update(self._text)

    def before(self, text):
        """Say what comes next, if that takes long by itself."""
        self._update(text)

    def _update(self, text):
        if not self._visible:
            return

        def draw(header, context):
            layout = header.layout
            layout.separator_spacer()
            row = layout.row()
            row.scale_x = _WIDTH
            row.progress(text=text, factor=self._share)
            layout.separator_spacer()

        self._context.workspace.status_text_set(draw)           # also makes Blender draw the status bar again
        start = time.monotonic()
        with contextlib.redirect_stdout(io.StringIO()):         # it says how long it took
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
        self._next = time.monotonic() + max(_PAUSE, _REST * (time.monotonic() - start))
