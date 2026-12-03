"""The one error of the library."""

from __future__ import annotations


class Icon2iError(Exception):
    """Something the library cannot answer: a run without the file, a file it cannot read."""


__all__ = ["Icon2iError"]
