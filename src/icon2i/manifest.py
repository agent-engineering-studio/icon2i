"""The manifest of a file on disk: what it is, where it came from, when, and its hash.

Each file :meth:`~icon2i.MeteoHub.fetch` keeps has a sidecar
``<file>.json`` (:func:`sidecar`), schema ``icon2i-manifest/1``. The times in
it say only what this library saw, each under its own name:

* ``server_modified``: the time MeteoHub's folder listing gave the file. It is
  the server's modification time, the nearest thing to when the agency made
  the file available that the source publishes; it is not a guarantee of it.
* ``first_seen``: when this library first saw the file listed.
* ``retrieved_at``: when this library downloaded it.

A file found on disk without a manifest (written by an older version) is
``origin: adopted``: checked, hashed, and its three times left ``null``,
because when it was first published or downloaded is no longer known. The
download time is never written as the time the data became available.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal

from limen_common import atomic_write

from icon2i.errors import Icon2iError

SCHEMA: Final = "icon2i-manifest/1"
#: The licence of the data, as SPDX.
LICENSE: Final = "CC-BY-4.0"
#: Who to credit wherever the data are shown.
CREDIT: Final = "Agenzia ItaliaMeteo, ICON-2I, CC BY 4.0"

Origin = Literal["downloaded", "adopted"]


def sidecar(path: Path) -> Path:
    """The manifest of a file: ``TOT_PREC_2026120212.grib.json``."""
    return path.with_name(path.name + ".json")


def sha256(path: Path, chunk: int = 1 << 20) -> str:
    """The SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat().replace("+00:00", "Z")


def _time(value: Any) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


@dataclass(frozen=True)
class Manifest:
    """See the module."""

    variable: str
    run: datetime
    file: str
    bytes: int
    sha256: str
    status: str
    leads: list[int]
    missing: list[int]
    origin: Origin
    level: str | None = None
    source: str | None = None
    upstream: str | None = None
    parameter: list[int] | None = None
    unit: str | None = None
    server_modified: datetime | None = None
    first_seen: datetime | None = None
    retrieved_at: datetime | None = None
    pinned: bool = False
    license: str = LICENSE
    credit: str = CREDIT
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """The JSON object of the sidecar."""
        out = asdict(self)
        for key in ("run", "server_modified", "first_seen", "retrieved_at"):
            out[key] = _iso(getattr(self, key))
        return {"schema": SCHEMA, **out}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Manifest:
        """A manifest from its JSON object; :class:`Icon2iError` if it is not one."""
        if data.get("schema") != SCHEMA:
            raise Icon2iError(f"not an {SCHEMA} manifest: {data.get('schema')!r}")
        values = {k: v for k, v in data.items() if k != "schema"}
        try:
            run = _time(values.pop("run"))
            if run is None:
                raise Icon2iError("a manifest without its run")
            return cls(
                run=run,
                server_modified=_time(values.pop("server_modified", None)),
                first_seen=_time(values.pop("first_seen", None)),
                retrieved_at=_time(values.pop("retrieved_at", None)),
                **values,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise Icon2iError(f"a broken manifest: {exc}") from exc

    def write(self, path: Path) -> Path:
        """Write the manifest of ``path`` (the data file) next to it, atomically."""
        text = json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n"
        return atomic_write(sidecar(path), text.encode())

    @classmethod
    def read(cls, path: Path) -> Manifest | None:
        """The manifest of the data file ``path``; ``None`` if it has none or it is unreadable."""
        try:
            return cls.from_dict(json.loads(sidecar(path).read_text()))
        except (OSError, ValueError, Icon2iError):
            return None

    def matches(self, path: Path) -> bool:
        """Whether ``path`` is still the file this manifest describes (size and hash)."""
        try:
            return path.stat().st_size == self.bytes and sha256(path) == self.sha256
        except OSError:
            return False


def _try_lock(target: Path, stale_s: float) -> bool:
    """Take ``target`` if free or stale; ``False`` if another writer holds it."""
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - target.stat().st_mtime
        except FileNotFoundError:
            return False
        if age > stale_s:
            target.unlink(missing_ok=True)
        return False
    with os.fdopen(fd, "w") as handle:
        handle.write(str(os.getpid()))
    return True


@contextlib.contextmanager
def lock_sync(
    path: Path, *, stale_s: float = 1800.0, poll_s: float = 0.05, wait_s: float = 60.0
) -> Iterator[None]:
    """:func:`lock` for code that is not async: a small file read, changed and written."""
    target = path.with_name(path.name + ".lock")
    target.parent.mkdir(parents=True, exist_ok=True)
    waited = 0.0
    while not _try_lock(target, stale_s):
        if waited >= wait_s:
            raise Icon2iError(f"{path.name} is locked by another writer ({target})")
        time.sleep(poll_s)
        waited += poll_s
    try:
        yield
    finally:
        target.unlink(missing_ok=True)


@contextlib.asynccontextmanager
async def lock(
    path: Path, *, stale_s: float = 1800.0, poll_s: float = 0.2, wait_s: float = 3600.0
) -> AsyncIterator[None]:
    """Hold ``<path>.lock``: one writer of a file at a time, across tasks and processes.

    The lock is a file created exclusively, so it works wherever the folder is
    shared. A lock older than ``stale_s`` (a crashed writer) is taken over;
    :class:`Icon2iError` after ``wait_s`` of waiting.
    """
    target = path.with_name(path.name + ".lock")
    target.parent.mkdir(parents=True, exist_ok=True)
    waited = 0.0
    while not _try_lock(target, stale_s):
        if waited >= wait_s:
            raise Icon2iError(f"{path.name} is locked by another writer ({target})")
        await asyncio.sleep(poll_s)
        waited += poll_s
    try:
        yield
    finally:
        target.unlink(missing_ok=True)


__all__ = [
    "CREDIT",
    "LICENSE",
    "SCHEMA",
    "Manifest",
    "Origin",
    "lock",
    "lock_sync",
    "sha256",
    "sidecar",
]
