"""The archive: runs kept for science, apart from the hot cache.

:meth:`~icon2i.MeteoHub.newest` keeps a *hot cache*: the last two runs of a
variable in the data folder, the older deleted. That stays as it was. A study
(a backtest, a case to replay, an audit) needs runs that stay. The archive is
their place:

``$DATA_ROOT/icon2i/archive/<YYYYMMDDHH>/<file>.grib`` with the manifest of
each file next to it (:mod:`icon2i.manifest`), and three files of its own:

* ``pins.json``: the runs pinned, never removed by :meth:`Archive.retain`;
* ``observations.json``: when this library first saw each file listed on
  MeteoHub (:meth:`Archive.observe`), so ``first_seen`` is the first sighting
  and not the download;
* the ``.lock`` of each file it writes, so two processes do not collide.

Nothing is deleted unless asked: :meth:`Archive.retain` is a dry run unless
``apply=True``. Replaying a run reads the archive only, with no network
(:meth:`Archive.run`, :meth:`Archive.surface`); :meth:`Archive.restore`
copies a run back into the hot cache, checked against its hash.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from limen_common import atomic_write

from icon2i.errors import Icon2iError
from icon2i.local import default_directory
from icon2i.manifest import Manifest, lock_sync, sha256, sidecar
from icon2i.meteohub import TOT_PREC, Listed, MeteoHub, choose, file_name, run_name
from icon2i.run import Run
from icon2i.surface import Surface

#: The folder of the archive inside the library's data folder.
FOLDER: Final = "archive"
PINS: Final = "pins.json"
OBSERVATIONS: Final = "observations.json"


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _run_of(name: str) -> datetime:
    try:
        return datetime.strptime(name, "%Y%m%d%H").replace(tzinfo=UTC)
    except ValueError as exc:
        raise Icon2iError(f"a run is YYYYMMDDHH, not {name!r}") from exc


@dataclass(frozen=True)
class Entry:
    """One file of the archive and its manifest."""

    path: Path
    manifest: Manifest

    @property
    def run(self) -> datetime:
        """The run of the file."""
        return self.manifest.run


@dataclass(frozen=True)
class Plan:
    """What :meth:`Archive.retain` removes and keeps; done only if ``applied``."""

    remove: list[Path] = field(default_factory=list)
    keep: list[datetime] = field(default_factory=list)
    pinned: list[datetime] = field(default_factory=list)
    applied: bool = False

    @property
    def bytes(self) -> int:
        """The bytes the removal frees (files and manifests)."""
        return sum(p.stat().st_size for p in self.remove if p.exists())


@dataclass(frozen=True)
class Check:
    """The verdict on one file of the archive: does it still match its manifest."""

    path: Path
    ok: bool
    reason: str = ""


class Archive:
    """The archive under ``root`` (default ``<data folder>/archive``): see the module."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_directory() / FOLDER

    def __repr__(self) -> str:
        return f"Archive({self.root})"

    def folder(self, run: datetime) -> Path:
        """The folder of a run: ``archive/2026120512``."""
        return self.root / run_name(run)

    def path(self, run: datetime, variable: str = TOT_PREC, level: str | None = None) -> Path:
        """Where a file of a run is kept in the archive."""
        return self.folder(run) / file_name(run, variable, level)

    # -- what is there --------------------------------------------------------------

    def entries(self) -> list[Entry]:
        """Every file of the archive with a readable manifest, the newest run first."""
        found: list[Entry] = []
        if not self.root.exists():
            return found
        for manifest_path in sorted(self.root.glob("??????????/*.grib.json"), reverse=True):
            data = manifest_path.with_name(manifest_path.name.removesuffix(".json"))
            manifest = Manifest.read(data)
            if manifest is not None and data.exists():
                found.append(Entry(data, manifest))
        return found

    def runs(self) -> list[datetime]:
        """The runs that have a folder in the archive, the newest first."""
        if not self.root.exists():
            return []
        names = [p.name for p in self.root.iterdir() if p.is_dir() and p.name.isdigit()]
        return sorted((_run_of(n) for n in names if len(n) == 10), reverse=True)

    def size(self) -> dict[datetime, int]:
        """The bytes each run takes in the archive (files and manifests)."""
        return {
            run: sum(p.stat().st_size for p in self.folder(run).iterdir() if p.is_file())
            for run in self.runs()
        }

    # -- pins ---------------------------------------------------------------------

    def _read(self, name: str) -> Any:
        try:
            return json.loads((self.root / name).read_text())
        except FileNotFoundError:
            return None
        except ValueError as exc:
            raise Icon2iError(f"{self.root / name} is not JSON: {exc}") from exc

    def _write(self, name: str, value: Any) -> None:
        text = json.dumps(value, indent=2, sort_keys=True) + "\n"
        atomic_write(self.root / name, text.encode())

    def pinned(self) -> list[datetime]:
        """The runs pinned, the newest first."""
        return sorted((_run_of(n) for n in self._read(PINS) or []), reverse=True)

    def pin(self, run: datetime) -> None:
        """Keep ``run`` through every :meth:`retain`."""
        with lock_sync(self.root / PINS):
            names = set(self._read(PINS) or []) | {run_name(run)}
            self._write(PINS, sorted(names))

    def unpin(self, run: datetime) -> None:
        """Let ``run`` go at the next :meth:`retain` that asks it."""
        with lock_sync(self.root / PINS):
            names = set(self._read(PINS) or []) - {run_name(run)}
            self._write(PINS, sorted(names))

    # -- first sightings ------------------------------------------------------------

    def observe(self, run: datetime, variable: str, listed: Iterable[Listed], at: datetime) -> int:
        """Write down that the files of ``listed`` were seen at ``at``: the first sighting stays.

        Returns how many files were seen for the first time.
        """
        with lock_sync(self.root / OBSERVATIONS):
            return self._observe(run, variable, listed, at)

    def _observe(self, run: datetime, variable: str, listed: Iterable[Listed], at: datetime) -> int:
        seen: dict[str, Any] = self._read(OBSERVATIONS) or {}
        new = 0
        for one in listed:
            key = f"{run_name(run)}/{variable}/{one.name}"
            if key in seen:
                continue
            new += 1
            seen[key] = {
                "first_seen": _iso(at),
                "server_modified": _iso(one.modified) if one.modified else None,
                "size": one.size,
                "level": one.level,
            }
        if new:
            self._write(OBSERVATIONS, seen)
        return new

    def first_seen(self, run: datetime, variable: str, name: str) -> datetime | None:
        """When this library first saw the file ``name`` listed; ``None`` if never observed."""
        found = (self._read(OBSERVATIONS) or {}).get(f"{run_name(run)}/{variable}/{name}")
        if not found:
            return None
        return datetime.fromisoformat(str(found["first_seen"]).replace("Z", "+00:00"))

    # -- from MeteoHub ------------------------------------------------------------------

    async def inventory(
        self, hub: MeteoHub, variables: Iterable[str] = (TOT_PREC,)
    ) -> dict[datetime, dict[str, list[Listed]]]:
        """What MeteoHub lists now, run by run and variable by variable; nothing downloaded.

        Each file is written down as seen (:meth:`observe`): run it on a
        schedule and ``first_seen`` is the first sighting, not the download.
        """
        at = hub.now()
        out: dict[datetime, dict[str, list[Listed]]] = {}
        for run in await hub.runs():
            for variable in variables:
                listed = await hub.listing(run, variable)
                self.observe(run, variable, listed, at)
                out.setdefault(run, {})[variable] = listed
        return out

    async def acquire(
        self,
        hub: MeteoHub,
        run: datetime,
        variable: str = TOT_PREC,
        *,
        level: str | None = None,
        allow_partial: bool = False,
    ) -> Path:
        """A file of a run into the archive: listed, observed, downloaded once, checked.

        Idempotent: a file already archived and still matching its manifest is
        not downloaded again. Its manifest carries the first sighting
        (:meth:`observe`) and the download time, each under its own name.
        """
        listed = await hub.listing(run, variable)
        if not listed:
            raise Icon2iError(f"MeteoHub has no {variable} for the run {run_name(run)} (yet)")
        self.observe(run, variable, listed, hub.now())
        chosen = choose(listed, variable, level)
        return await hub.fetch(
            run,
            variable,
            folder=self.folder(run),
            level=level,
            allow_partial=allow_partial,
            first_seen=self.first_seen(run, variable, chosen.name),
        )

    # -- retention, checks, replay ----------------------------------------------------

    def retain(self, keep: int, *, apply: bool = False) -> Plan:
        """Keep the newest ``keep`` runs and every pinned one; the rest is to remove.

        A dry run unless ``apply=True``: the :class:`Plan` says what would go.
        Idempotent: a second call finds nothing more to remove.
        """
        if keep < 0:
            raise Icon2iError(f"keep is zero or more, not {keep}")
        runs = self.runs()
        pinned = set(self.pinned())
        kept = list(runs[:keep]) + [r for r in runs[keep:] if r in pinned]
        remove = [
            p
            for r in runs
            if r not in kept
            for p in sorted(self.folder(r).iterdir())
            if p.is_file() and not p.name.endswith(".lock")
        ]
        plan = Plan(remove, sorted(kept, reverse=True), sorted(pinned, reverse=True), apply)
        if apply:
            for r in runs:
                if r not in kept:
                    shutil.rmtree(self.folder(r), ignore_errors=True)
        return plan

    def verify(self) -> list[Check]:
        """Each file of the archive against its manifest: present, same size, same hash."""
        out: list[Check] = []
        if not self.root.exists():
            return out
        for data in sorted(self.root.glob("??????????/*.grib")):
            manifest = Manifest.read(data)
            if manifest is None:
                out.append(Check(data, False, "no manifest"))
            elif manifest.matches(data):
                out.append(Check(data, True))
            else:
                out.append(Check(data, False, "size or SHA-256 differ from the manifest"))
        return out

    def _checked(self, run: datetime, variable: str, level: str | None) -> Path:
        path = self.path(run, variable, level)
        manifest = Manifest.read(path)
        if not path.exists() or manifest is None:
            raise Icon2iError(f"the archive has no {variable} of the run {run_name(run)}")
        if not manifest.matches(path):
            raise Icon2iError(f"{path} no longer matches its manifest")
        return path

    def run(self, run: datetime) -> Run:
        """The ``TOT_PREC`` of a run from the archive, checked, with no network."""
        return Run(self._checked(run, TOT_PREC, None))

    def surface(self, run: datetime, variable: str, level: str | None = None) -> Surface:
        """A surface field of a run from the archive, checked, with no network."""
        return Surface(self._checked(run, variable, level), variable)

    def restore(
        self, run: datetime, variable: str = TOT_PREC, level: str | None = None, *, to: Path
    ) -> Path:
        """Copy a file of the archive (and its manifest) into the hot cache ``to``, checked."""
        source = self._checked(run, variable, level)
        target = to / source.name
        part = target.with_name(target.name + ".part")
        to.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, part)
        manifest = Manifest.read(source)
        if manifest is None or sha256(part) != manifest.sha256:  # pragma: no cover - a race
            part.unlink(missing_ok=True)
            raise Icon2iError(f"{source} changed while it was copied")
        part.replace(target)
        shutil.copyfile(sidecar(source), sidecar(target))
        return target


__all__ = ["FOLDER", "OBSERVATIONS", "PINS", "Archive", "Check", "Entry", "Plan"]
