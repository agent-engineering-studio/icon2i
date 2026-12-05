"""icon2i: the rain of the next hours over Italy from ICON-2I, the model of the Agenzia ItaliaMeteo.

ICON-2I is the national weather model: 2.2 km over Italy, run at 00 and 12
UTC, 72 hours ahead. Its runs are open data on MeteoHub (CC BY 4.0, no key).
This library downloads them (:class:`MeteoHub`), checks what they hold
(:func:`inspect`) and reads the rain of their hours, as grids or at points
(:class:`Run`), and the audited surface fields: temperature, dew point, wind,
soil moisture (:class:`Surface`). It is a forecast, not a measure: for the rain that fell, a
radar or a rain gauge.
"""

from importlib.metadata import PackageNotFoundError, version

from icon2i.archive import Archive
from icon2i.errors import Icon2iError, PartialRunError
from icon2i.grib import Expected, Inventory, inspect
from icon2i.local import default_directory
from icon2i.manifest import Manifest
from icon2i.meteohub import BASE, CREDIT, TOT_PREC, MeteoHub
from icon2i.run import HOUR, TOLERANCE_MM, Field, Run
from icon2i.surface import (
    SURFACE,
    UNAVAILABLE,
    Surface,
    SurfaceField,
    relative_humidity,
    wind,
)

try:
    __version__ = version("icon2i")
except PackageNotFoundError:  # pragma: no cover - a source checkout without metadata
    __version__ = "0.0.0"

__all__ = [
    "BASE",
    "CREDIT",
    "HOUR",
    "SURFACE",
    "TOLERANCE_MM",
    "TOT_PREC",
    "UNAVAILABLE",
    "Archive",
    "Expected",
    "Field",
    "Icon2iError",
    "Inventory",
    "Manifest",
    "MeteoHub",
    "PartialRunError",
    "Run",
    "Surface",
    "SurfaceField",
    "__version__",
    "default_directory",
    "inspect",
    "relative_humidity",
    "wind",
]
