"""The errors of the library."""

from __future__ import annotations


class Icon2iError(Exception):
    """Something the library cannot answer: a run without the file, a file it cannot read."""


class PartialRunError(Icon2iError):
    """A file that holds only some of the hours of its run: the run is still being written."""


__all__ = ["Icon2iError", "PartialRunError"]
