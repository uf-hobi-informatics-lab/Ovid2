"""Full-screen terminal interfaces of the installer (Textual).

- :mod:`.app` — the installer itself: the same questions and the same steps as
  line mode (:mod:`ovid2.installer.plain`), drawn full screen.
- :mod:`.profile_editor` — ``ovid2 profile edit``: a settings profile as a form
  or as YAML.
- :mod:`.manual_panel` — the manual as a help side panel, shared by both.

Nothing here decides anything: the flow is :class:`ovid2.installer.flow.FlowEngine`,
the steps are :mod:`ovid2.installer.install`, the profile rules are
:mod:`ovid2.profiles`. Use :func:`available` before importing the apps.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys

__all__ = ["MIN_COLUMNS", "MIN_ROWS", "available"]

MIN_COLUMNS = 80
MIN_ROWS = 24


def available() -> bool:
    """Tell whether a full-screen interface can run here.

    Needs a real terminal on both ends, at least 80 x 24 cells, a terminal that
    is not ``dumb``, and the ``textual`` package.
    """
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    if os.environ.get("TERM", "").lower() in {"", "dumb"}:
        return False
    size = shutil.get_terminal_size((0, 0))
    if size.columns < MIN_COLUMNS or size.lines < MIN_ROWS:
        return False
    return importlib.util.find_spec("textual") is not None
