"""icon2i: the rain of the next hours over Italy from ICON-2I, the model of the Agenzia ItaliaMeteo.

ICON-2I is the national weather model: 2.2 km over Italy, run at 00 and 12
UTC, 72 hours ahead. Its runs are open data on MeteoHub (CC BY 4.0, no key).
This library downloads them (:class:`MeteoHub`) and reads the rain of their
hours, as grids or at points (:class:`Run`). It is a forecast, not a
measure: for the rain that fell, a radar or a rain gauge.
"""

from importlib.metadata import PackageNotFoundError, version

from icon2i.errors import Icon2iError
from icon2i.local import default_directory
from icon2i.meteohub import BASE, CREDIT, TOT_PREC, MeteoHub
from icon2i.run import HOUR, Field, Run

try:
    __version__ = version("icon2i")
except PackageNotFoundError:  # pragma: no cover - a source checkout without metadata
    __version__ = "0.0.0"

__all__ = [
    "BASE",
    "CREDIT",
    "HOUR",
    "TOT_PREC",
    "Field",
    "Icon2iError",
    "MeteoHub",
    "Run",
    "__version__",
    "default_directory",
]
