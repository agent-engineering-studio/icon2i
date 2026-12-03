"""Where the library keeps the files it downloads.

The rule of the Limen libraries (:func:`limen_common.data_dir`): the folder the
caller passes; else ``$ICON2I_DATA_DIR``; else ``$DATA_ROOT/icon2i``, the root
shared with Limen and the other libraries; else ``./data/icon2i``. Nothing is
created until a file is written.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from limen_common import data_dir

PACKAGE: Final = "icon2i"


def default_directory(directory: Path | None = None) -> Path:
    """The library's folder: see the module."""
    return data_dir(PACKAGE, directory).expanduser()


__all__ = ["PACKAGE", "default_directory"]
