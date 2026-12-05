from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from icon2i import Icon2iError, Manifest
from icon2i.manifest import lock, sha256, sidecar

RUN = datetime(2026, 12, 2, 12, tzinfo=UTC)


def manifest(path: Path) -> Manifest:
    return Manifest(
        variable="TOT_PREC",
        run=RUN,
        file=path.name,
        bytes=path.stat().st_size,
        sha256=sha256(path),
        status="complete",
        leads=[0, 1],
        missing=[],
        origin="downloaded",
        retrieved_at=RUN,
    )


def test_round_trip(tmp_path: Path) -> None:
    data = tmp_path / "a.grib"
    data.write_bytes(b"abc")
    written = manifest(data)
    written.write(data)
    assert sidecar(data).name == "a.grib.json"
    assert Manifest.read(data) == written and written.matches(data)
    data.write_bytes(b"abd")
    assert not written.matches(data)
    data.unlink()
    assert not written.matches(data)


def test_broken_manifests(tmp_path: Path) -> None:
    data = tmp_path / "a.grib"
    assert Manifest.read(data) is None
    sidecar(data).write_text("{not json")
    assert Manifest.read(data) is None
    with pytest.raises(Icon2iError, match="not an icon2i"):
        Manifest.from_dict({"schema": "other"})
    with pytest.raises(Icon2iError, match="broken"):
        Manifest.from_dict({"schema": "icon2i-manifest/1", "run": "2026-12-02T12:00Z"})
    with pytest.raises(Icon2iError, match="without its run"):
        Manifest.from_dict({"schema": "icon2i-manifest/1", "run": None})
    sidecar(data).write_text(json.dumps({"schema": "icon2i-manifest/1"}))
    assert Manifest.read(data) is None


async def test_the_lock_is_one_writer_at_a_time(tmp_path: Path) -> None:
    target = tmp_path / "f.grib"
    order: list[str] = []

    async def writer(name: str) -> None:
        async with lock(target, poll_s=0.01):
            order.append(f"{name}+")
            await asyncio.sleep(0.02)
            order.append(f"{name}-")

    await asyncio.gather(writer("a"), writer("b"))
    assert order in (["a+", "a-", "b+", "b-"], ["b+", "b-", "a+", "a-"])
    assert not (tmp_path / "f.grib.lock").exists()


async def test_a_stale_lock_is_taken_over_and_a_live_one_waited(tmp_path: Path) -> None:
    target = tmp_path / "f.grib"
    held = tmp_path / "f.grib.lock"
    held.write_text("123")
    old = time.time() - 4000
    os.utime(held, (old, old))
    async with lock(target):
        assert held.exists()
    held.write_text("456")
    with pytest.raises(Icon2iError, match="locked"):
        async with lock(target, poll_s=0.01, wait_s=0.03):
            pass


def test_the_sync_lock(tmp_path: Path) -> None:
    from icon2i.manifest import lock_sync

    target = tmp_path / "pins.json"
    with lock_sync(target):
        assert (tmp_path / "pins.json.lock").exists()
        with pytest.raises(Icon2iError, match="locked"), lock_sync(target, wait_s=0.02):
            pass
    assert not (tmp_path / "pins.json.lock").exists()
    held = tmp_path / "pins.json.lock"
    held.write_text("1")
    old = time.time() - 4000
    os.utime(held, (old, old))
    with lock_sync(target):  # a stale lock is taken over
        pass
