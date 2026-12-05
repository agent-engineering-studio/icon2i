"""MeteoHub, where the Agenzia ItaliaMeteo publishes the runs of ICON-2I as open data.

The runs are folders ``YYYYMMDDHH`` under :data:`BASE`, one a run (00 and 12
UTC), each with one folder a variable holding the GRIB2 files of the run: one
for most variables, one a level for some (``W_SO`` has four, by depth). No key,
no account: the data are CC BY 4.0, credit "Agenzia ItaliaMeteo". MeteoHub
keeps the runs of the last few days.

:class:`MeteoHub` lists the runs, lists the files of a variable and downloads
them, with the retry policy of the Limen libraries
(:func:`limen_common.http.send`). It does not read the clock to choose: "the
newest run" is the newest one MeteoHub lists. The clock is read only to write
down when a file was seen and downloaded (:mod:`icon2i.manifest`).

A download is checked before it is kept (:meth:`MeteoHub.fetch`): its size
against the listing, then what it holds (:func:`icon2i.grib.inspect`): the
run asked, the parameter of its folder, the grid of ICON-2I, every hour. A file
that fails is set aside in ``quarantine/`` and downloaded again, a bounded
number of times; the file already kept is never replaced by a worse one.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Final

import httpx
from limen_common import atomic_write
from limen_common.http import RetryPolicy, send

from icon2i.errors import Icon2iError, PartialRunError
from icon2i.grib import PARAMETERS, Expected, Inventory, inspect, is_accumulation
from icon2i.local import default_directory
from icon2i.manifest import CREDIT, Manifest, lock, sha256, sidecar

#: The open data of ICON-2I on MeteoHub: surface fields and pressure levels.
BASE: Final = "https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS"
#: The precipitation since the start of the run, in kg/m² (mm).
TOT_PREC: Final = "TOT_PREC"
#: How many invalid files set aside are kept in ``quarantine/``, the newest.
QUARANTINE_KEEP: Final = 4

_RUN = re.compile(r'href="(\d{10})/"')
_GRIB = re.compile(r'href="([^"/]+\.grib2?)"')
_ENTRY = re.compile(
    r'href="([^"/]+\.grib2?)"[^>]*>.*?</a>\s+(\d{2})-(\w{3})-(\d{4}) (\d{2}):(\d{2})\s+(\d+|-)'
)
_LEVEL = re.compile(r"_\d{10}_([^_/]+)\.grib2?$")
_VARIABLE = re.compile(r"^[A-Z0-9_]+$")
_MONTHS: Final = {
    m: k + 1
    for k, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    )
}


def _now() -> datetime:
    return datetime.now(UTC)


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


@dataclass(frozen=True)
class Listed:
    """A file in a folder listing: its name, its level, and what the server says of it."""

    name: str
    #: The level in the name: ``surface-0``, ``heightAboveGround-2``, ``depthBelowLandLayer-1``.
    level: str | None
    #: The modification time the listing gives (UTC, to the minute); ``None`` if absent.
    modified: datetime | None = None
    #: The size the listing gives, in bytes; ``None`` if absent.
    size: int | None = None


def level_of(name: str) -> str | None:
    """The level in a MeteoHub file name; ``None`` if the name does not say one."""
    found = _LEVEL.search(name)
    return found.group(1) if found else None


def parse_listing(html: str) -> list[Listed]:
    """The GRIB files of a listing with their level, time and size (nginx's format)."""
    detail: dict[str, Listed] = {}
    for name, day, month, year, hour, minute, size in _ENTRY.findall(html):
        modified = None
        if month in _MONTHS:
            modified = datetime(
                int(year), _MONTHS[month], int(day), int(hour), int(minute), tzinfo=UTC
            )
        detail[name] = Listed(name, level_of(name), modified, None if size == "-" else int(size))
    return [detail.get(name, Listed(name, level_of(name))) for name in parse_files(html)]


def file_name(run: datetime, variable: str, level: str | None = None) -> str:
    """Where :meth:`MeteoHub.fetch` keeps a variable of a run.

    ``TOT_PREC_2026120212.grib``; with a level, ``W_SO-depthBelowLandLayer-1_2026120212.grib``.
    """
    head = variable if level is None else f"{variable}-{level}"
    return f"{head}_{run_name(run)}.grib"


def choose(listed: list[Listed], variable: str, level: str | None) -> Listed:
    """The one file of a variable: the one of ``level``, or the only one.

    :class:`Icon2iError` if there is none, or several and no level says which.
    """
    if level is not None:
        for one in listed:
            if one.level == level:
                return one
        have = ", ".join(str(one.level) for one in listed) or "none"
        raise Icon2iError(f"{variable} has no file of the level {level!r} (levels: {have})")
    if len(listed) > 1:
        have = ", ".join(str(one.level) for one in listed)
        raise Icon2iError(f"{variable} has {len(listed)} files, one a level ({have}): name one")
    return listed[0]


class MeteoHub:
    """The ICON-2I open data on MeteoHub.

    Give it your ``httpx.AsyncClient`` and timeouts and proxies stay yours;
    give it none and it opens (and closes) its own. ``expected`` is what a
    downloaded file must hold (every hour of the run on the grid of ICON-2I);
    ``attempts`` how many times a file that fails the check is downloaded
    before giving up; ``clock`` the time written in the manifests.
    """

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        base: str = BASE,
        policy: RetryPolicy | None = None,
        timeout_s: float = 600.0,
        expected: Expected | None = None,
        attempts: int = 2,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._own = client is None
        self._client = client or httpx.AsyncClient(follow_redirects=True)
        self._base = base.rstrip("/")
        self._policy = policy or RetryPolicy()
        self._timeout_s = timeout_s
        self._expected = expected or Expected()
        self._attempts = max(1, attempts)
        self._clock = clock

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

    def now(self) -> datetime:
        """The time of the clock given to this instance (UTC by default)."""
        return self._clock()

    async def runs(self) -> list[datetime]:
        """The runs MeteoHub keeps, the newest first."""
        return parse_runs((await self._get(f"{self._base}/")).text)

    def url(self, run: datetime, variable: str = TOT_PREC) -> str:
        """The folder of a variable of a run."""
        if not _VARIABLE.match(variable):
            raise Icon2iError(f"a variable is a short name such as TOT_PREC, not {variable!r}")
        return f"{self._base}/{run_name(run)}/{variable}/"

    async def listing(self, run: datetime, variable: str = TOT_PREC) -> list[Listed]:
        """The files of a variable of a run, with level, time and size; empty while written."""
        try:
            response = await self._get(self.url(run, variable))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return []
            raise
        return parse_listing(response.text)

    async def files(self, run: datetime, variable: str = TOT_PREC) -> list[str]:
        """The GRIB files of a variable of a run; empty while the run is being written."""
        return [one.name for one in await self.listing(run, variable)]

    async def download(
        self, run: datetime, variable: str = TOT_PREC, *, level: str | None = None
    ) -> bytes:
        """The GRIB file of a variable of a run, as published, unchecked.

        ``level`` names the file when the variable has one a level.
        :class:`Icon2iError` if the run has no file for it (yet), or several
        and no level.
        """
        listed = await self.listing(run, variable)
        if not listed:
            raise Icon2iError(f"MeteoHub has no {variable} for the run {run_name(run)} (yet)")
        one = choose(listed, variable, level)
        response = await self._get(self.url(run, variable) + one.name, timeout=self._timeout_s)
        return response.content

    def verify(
        self, path: Path, run: datetime, variable: str, *, allow_partial: bool = False
    ) -> Inventory:
        """Check a file of a variable of a run: :class:`Icon2iError` with the reason if it fails."""
        inventory = inspect(path, self._expected)
        if inventory.start != run:
            raise Icon2iError(
                f"{path.name} is the run {run_name(inventory.start)}, not {run_name(run)}"
            )
        want = PARAMETERS.get(variable)
        if want is not None and inventory.parameter != want:
            raise Icon2iError(f"{path.name} holds {inventory.parameter}, not {variable} {want}")
        if variable == TOT_PREC and not is_accumulation(inventory):
            raise Icon2iError(f"{path.name}: not the accumulation since the start of the run")
        if inventory.status != "complete" and not allow_partial:
            hours = [int(m.total_seconds() // 3600) for m in inventory.missing]
            raise PartialRunError(f"{path.name} is partial: hours {hours} missing")
        return inventory

    async def fetch(
        self,
        run: datetime,
        variable: str = TOT_PREC,
        *,
        folder: Path | None = None,
        level: str | None = None,
        verify: bool = True,
        allow_partial: bool = False,
        first_seen: datetime | None = None,
    ) -> Path:
        """The file of a variable of a run on disk, downloaded if it is not there, checked.

        The download is written aside (``<file>.part``), checked
        (:meth:`verify`), hashed, given its manifest (``<file>.json``) and
        only then renamed into place: a reader never sees half a file nor an
        unchecked one. Two callers fetching the same file wait for each other
        (:func:`icon2i.manifest.lock`). A file already on disk is kept if it
        still matches its manifest; one without a manifest (an older version
        of the library) is checked and adopted; one that fails is set aside in
        ``quarantine/`` and downloaded again. ``verify=False`` is the old
        behaviour: a file on disk is trusted as it is.

        ``folder`` defaults to the library's
        (:func:`icon2i.local.default_directory`). ``first_seen`` is when the
        file was first seen listed, if known earlier than this call
        (:meth:`icon2i.Archive.observe`).
        """
        target = (folder if folder is not None else default_directory()) / file_name(
            run, variable, level
        )
        if not verify and target.exists():
            return target
        async with lock(target):
            if target.exists():
                if not verify or self._still_good(target, run, variable, level, allow_partial):
                    return target
                quarantine(target)
            await self._acquire(target, run, variable, level, allow_partial, first_seen)
        return target

    def _still_good(
        self, target: Path, run: datetime, variable: str, level: str | None, allow_partial: bool
    ) -> bool:
        manifest = Manifest.read(target)
        if manifest is not None:
            return manifest.matches(target) and (allow_partial or manifest.status == "complete")
        try:
            inventory = self.verify(target, run, variable, allow_partial=allow_partial)
        except Icon2iError:
            return False
        _manifest(target, inventory, variable, level, origin="adopted").write(target)
        return True

    async def _acquire(
        self,
        target: Path,
        run: datetime,
        variable: str,
        level: str | None,
        allow_partial: bool,
        first_seen: datetime | None,
    ) -> None:
        seen = first_seen or self._clock()
        listed = await self.listing(run, variable)
        if not listed:
            raise Icon2iError(f"MeteoHub has no {variable} for the run {run_name(run)} (yet)")
        one = choose(listed, variable, level)
        url = self.url(run, variable) + one.name
        staged = target.with_name(target.name + ".part")
        reasons: list[str] = []
        for _ in range(self._attempts):
            response = await self._get(url, timeout=self._timeout_s)
            retrieved = self._clock()
            data = response.content
            try:
                if one.size is not None and len(data) != one.size:
                    raise Icon2iError(
                        f"{one.name}: {len(data)} bytes, the listing says {one.size} (truncated)"
                    )
                atomic_write(staged, data)
                inventory = self.verify(staged, run, variable, allow_partial=allow_partial)
            except Icon2iError as exc:
                reasons.append(str(exc))
                if staged.exists():
                    quarantine(staged)
                if isinstance(exc, PartialRunError):
                    break  # the server's file is partial: another download gives the same
                continue
            manifest = _manifest(
                staged,
                inventory,
                variable,
                level,
                origin="downloaded",
                source=url,
                upstream=one.name,
                server_modified=one.modified,
                first_seen=seen,
                retrieved_at=retrieved,
            )
            staged.replace(target)
            manifest.write(target)
            return
        error = PartialRunError if reasons and "partial" in reasons[-1] else Icon2iError
        raise error(f"{one.name} failed its check: {'; '.join(reasons)}")

    async def newest(
        self,
        variable: str = TOT_PREC,
        *,
        folder: Path | None = None,
        keep: int = 2,
        level: str | None = None,
    ) -> Path | None:
        """The newest complete run of the variable, on disk; the older files beyond ``keep`` go.

        A run still being written (no file yet, or a file without every hour)
        is skipped for the one before. Older files are deleted only after the
        new one is checked and in place, and only those of this variable (and
        level). ``None`` if no run listed has a complete file.
        """
        where = folder if folder is not None else default_directory()
        for run in await self.runs():
            if not await self.listing(run, variable):
                continue
            try:
                found = await self.fetch(run, variable, folder=where, level=level)
            except PartialRunError:
                continue
            pattern = file_name(run, variable, level).replace(run_name(run), "?" * 10)
            for old in sorted(where.glob(pattern), reverse=True)[max(keep, 1) :]:
                old.unlink(missing_ok=True)
                sidecar(old).unlink(missing_ok=True)
            return found
        return None


def quarantine(path: Path, keep: int = QUARANTINE_KEEP) -> Path:
    """Set a file that failed its check aside in ``quarantine/``; only the newest ``keep`` stay."""
    folder = path.parent / "quarantine"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    moved = folder / f"{path.name}.{stamp}"
    path.replace(moved)
    with contextlib.suppress(OSError):
        sidecar(path).unlink(missing_ok=True)
    for old in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)[keep:]:
        old.unlink(missing_ok=True)
    return moved


def _manifest(
    path: Path,
    inventory: Inventory,
    variable: str,
    level: str | None,
    *,
    origin: str,
    source: str | None = None,
    upstream: str | None = None,
    server_modified: datetime | None = None,
    first_seen: datetime | None = None,
    retrieved_at: datetime | None = None,
) -> Manifest:
    summary = inventory.to_dict()
    return Manifest(
        variable=variable,
        level=level,
        run=inventory.start,
        file=path.name.removesuffix(".part"),
        bytes=path.stat().st_size,
        sha256=sha256(path),
        status=inventory.status,
        leads=summary["leads"],
        missing=summary["missing"],
        origin="adopted" if origin == "adopted" else "downloaded",
        source=source,
        upstream=upstream,
        parameter=summary["parameter"],
        unit=summary["unit"],
        server_modified=server_modified,
        first_seen=first_seen,
        retrieved_at=retrieved_at,
    )


__all__ = [
    "BASE",
    "CREDIT",
    "QUARANTINE_KEEP",
    "TOT_PREC",
    "Listed",
    "MeteoHub",
    "choose",
    "file_name",
    "level_of",
    "parse_files",
    "parse_listing",
    "parse_runs",
    "quarantine",
    "run_name",
]
