"""MeteoHub, where the Agenzia ItaliaMeteo publishes the runs of ICON-2I as open data.

The runs are folders ``YYYYMMDDHH`` under :data:`BASE`, one a run (00 and 12
UTC), each with one folder a variable holding one GRIB2 file with every hour of
the run. No key, no account: the data are CC BY 4.0, credit
"Agenzia ItaliaMeteo". MeteoHub keeps the runs of the last few days.

:class:`MeteoHub` lists the runs, lists the files of a variable and downloads
them, with the retry policy of the Limen libraries
(:func:`limen_common.http.send`). It does not read the clock: "the newest run"
is the newest one MeteoHub lists.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Final

import httpx
from limen_common import atomic_write
from limen_common.http import RetryPolicy, send

from icon2i.errors import Icon2iError
from icon2i.local import default_directory

#: The open data of ICON-2I on MeteoHub: surface fields and pressure levels.
BASE: Final = "https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS"
#: The precipitation since the start of the run, in kg/m² (mm).
TOT_PREC: Final = "TOT_PREC"
#: Who to credit wherever the data are shown.
CREDIT: Final = "Agenzia ItaliaMeteo, ICON-2I, CC BY 4.0"

_RUN = re.compile(r'href="(\d{10})/"')
_GRIB = re.compile(r'href="([^"/]+\.grib2?)"')
_VARIABLE = re.compile(r"^[A-Z0-9_]+$")


def run_name(run: datetime) -> str:
    """The folder of a run: ``2026120212``."""
    return f"{run.astimezone(UTC):%Y%m%d%H}"


def parse_runs(html: str) -> list[datetime]:
    """The runs in a MeteoHub folder listing, the newest first."""
    found = {datetime.strptime(m, "%Y%m%d%H").replace(tzinfo=UTC) for m in _RUN.findall(html)}
    return sorted(found, reverse=True)


def parse_files(html: str) -> list[str]:
    """The GRIB files in a MeteoHub folder listing, in the order listed."""
    return list(dict.fromkeys(_GRIB.findall(html)))


def file_name(run: datetime, variable: str) -> str:
    """Where :meth:`MeteoHub.fetch` keeps a variable of a run: ``TOT_PREC_2026120212.grib``."""
    return f"{variable}_{run_name(run)}.grib"


class MeteoHub:
    """The ICON-2I open data on MeteoHub.

    Give it your ``httpx.AsyncClient`` and timeouts and proxies stay yours;
    give it none and it opens (and closes) its own.
    """

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        base: str = BASE,
        policy: RetryPolicy | None = None,
        timeout_s: float = 600.0,
    ) -> None:
        self._own = client is None
        self._client = client or httpx.AsyncClient(follow_redirects=True)
        self._base = base.rstrip("/")
        self._policy = policy or RetryPolicy()
        self._timeout_s = timeout_s

    async def __aenter__(self) -> MeteoHub:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the HTTP client if this instance opened it."""
        if self._own:
            await self._client.aclose()

    async def _get(self, url: str, timeout: float = 30.0) -> httpx.Response:
        response = await send(self._client, "GET", url, policy=self._policy, timeout=timeout)
        response.raise_for_status()
        return response

    async def runs(self) -> list[datetime]:
        """The runs MeteoHub keeps, the newest first."""
        return parse_runs((await self._get(f"{self._base}/")).text)

    def url(self, run: datetime, variable: str = TOT_PREC) -> str:
        """The folder of a variable of a run."""
        if not _VARIABLE.match(variable):
            raise Icon2iError(f"a variable is a short name such as TOT_PREC, not {variable!r}")
        return f"{self._base}/{run_name(run)}/{variable}/"

    async def files(self, run: datetime, variable: str = TOT_PREC) -> list[str]:
        """The GRIB files of a variable of a run; empty while the run is being written."""
        try:
            listing = await self._get(self.url(run, variable))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return []
            raise
        return parse_files(listing.text)

    async def download(self, run: datetime, variable: str = TOT_PREC) -> bytes:
        """The GRIB file of a variable of a run, as published.

        :class:`Icon2iError` if the run has no file for it (yet).
        """
        names = await self.files(run, variable)
        if not names:
            raise Icon2iError(f"MeteoHub has no {variable} for the run {run_name(run)} (yet)")
        response = await self._get(self.url(run, variable) + names[0], timeout=self._timeout_s)
        return response.content

    async def fetch(
        self, run: datetime, variable: str = TOT_PREC, *, folder: Path | None = None
    ) -> Path:
        """The file of a variable of a run on disk, downloaded if it is not there yet.

        Written through a temporary file and a rename: a crash never leaves
        half a file. ``folder`` defaults to the library's
        (:func:`icon2i.local.default_directory`).
        """
        target = (folder if folder is not None else default_directory()) / file_name(run, variable)
        if not target.exists():
            atomic_write(target, await self.download(run, variable))
        return target

    async def newest(
        self, variable: str = TOT_PREC, *, folder: Path | None = None, keep: int = 2
    ) -> Path | None:
        """The newest run that has the variable, on disk; the older files beyond ``keep`` go.

        A run still being written is skipped for the one before. ``None`` if
        no run listed has the file.
        """
        where = folder if folder is not None else default_directory()
        for run in await self.runs():
            if not await self.files(run, variable):
                continue
            found = await self.fetch(run, variable, folder=where)
            for old in sorted(where.glob(f"{variable}_*.grib"), reverse=True)[max(keep, 1) :]:
                old.unlink(missing_ok=True)
            return found
        return None


__all__ = [
    "BASE",
    "CREDIT",
    "TOT_PREC",
    "MeteoHub",
    "file_name",
    "parse_files",
    "parse_runs",
    "run_name",
]
