"""Regenerable photo analysis data. SQLite is accessed only on the analysis worker."""
from __future__ import annotations

from contextlib import closing, nullcontext
import logging
import os
from pathlib import Path
from queue import SimpleQueue
import sqlite3
from threading import Event
from time import perf_counter
from zlib import crc32

from PySide6.QtCore import QSize

from src.analysis_profile import Profile, current, timed
from src.app_paths import data_dir
from src.photo_culling import Sample, sample_image, sample_pixels
from src.settings import THUMBNAIL_SIZES
from src.thumbnail_cache import (
    ThumbnailCache, legacy_thumbnail, load_thumbnail_for_display, read_thumbnail, thumbnail_lock,
)

# v1 could persist an unverified legacy JPEG under a replacement file’s identity.
VERSION = 2
BATCH = 128


def cache_path() -> Path:
    return data_dir() / "analysis.sqlite3"


def _connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=0.2)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS samples (
            path TEXT PRIMARY KEY, signature TEXT NOT NULL, pixels BLOB NOT NULL,
            brightness REAL NOT NULL, checksum INTEGER NOT NULL
        )""")
    except sqlite3.Error:
        db.close()
        raise
    return db


def _open_cache():
    try:
        path = cache_path()
        try:
            return closing(_connect(path))
        except sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", None) not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise
            # Quarantine only the disposable database, never the tag database.
            path.replace(path.with_suffix(".sqlite3.bad"))
            return closing(_connect(path))
    except (OSError, sqlite3.Error):
        logging.warning("Analysis cache unavailable", exc_info=True)
        return nullcontext(None)


def forget_samples(paths: set[Path]) -> None:
    try:
        if not cache_path().is_file():
            return
        with _open_cache() as db:
            if db is not None:
                with db:
                    db.executemany("DELETE FROM samples WHERE path=?", ((_key(p),) for p in paths))
    except (OSError, sqlite3.Error):
        logging.warning("Could not invalidate analysis cache", exc_info=True)


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _signature(info: os.stat_result) -> str:
    return f"{info.st_size}:{info.st_mtime_ns}:{info.st_dev}:{info.st_ino}:{info.st_ctime_ns}:{VERSION}"


@timed("stat")
def _stat(path):
    return path.stat()


@timed("cache_lookup")
def _lookup(db, paths):
    if db is None:
        return {}
    keys = [_key(p) for p in paths]
    params = ",".join("?" for _ in keys)
    rows = db.execute(
        f"SELECT path, signature, pixels, brightness, checksum FROM samples WHERE path IN ({params})",
        keys,
    )
    return {
        key: Sample(pixels, value, sig)
        for key, sig, pixels, value, checksum in rows
        if isinstance(sig, str) and isinstance(pixels, bytes) and len(pixels) == 3072
        and isinstance(value, (float, int)) and 0 <= value <= 255
        and _checksum(pixels, value) == checksum
    }


def _checksum(pixels: bytes, value: float) -> int:
    return crc32(pixels + str(value).encode())


@timed("cache_write")
def _write(db, rows):
    with db:
        db.executemany("INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?)", rows)


@timed("thumbnail_lookup")
def _cached(cache, path, info, legacy):
    if legacy:
        size = cache.thumbnail_size
        return legacy_thumbnail(cache.cache_dir, path, info, size.width(), size.height())
    return cache.cached_path_for(path, info)


def _sample(path, info, caches, allow_legacy=True) -> tuple[Sample | None, bool]:
    """Return pixels and whether their provenance allows persistent storage."""
    with thumbnail_lock(path):
        # Prefer an identity-bound JPEG of any size over a legacy one.
        for legacy in ((False, True) if allow_legacy else (False,)):
            for cache in caches:
                candidate = _cached(cache, path, info, legacy)
                if candidate is None:
                    continue
                image = read_thumbnail(str(candidate))
                if not image.isNull():
                    profile = current.get()
                    if profile:
                        profile.counts["thumbnail_hits"] += 1
                        if legacy:
                            profile.counts["legacy_hits"] += 1
                    return sample_pixels(image), not legacy
        cache = caches[0]
        size = cache.thumbnail_size
        decoded = []
        try:
            _, image = load_thumbnail_for_display(
                path, cache.cache_dir, size.width(), size.height(), decode=True, decoded=decoded,
                allow_legacy=False,
            )
        except OSError:
            image = None
        if image is not None:
            return sample_pixels(image), True
        if decoded:
            return (None if decoded[0].isNull() else sample_pixels(decoded[0])), True
    return sample_image(path), True


class AnalysisJob:
    def __init__(self, paths: list[Path], cache: ThumbnailCache, cancel: Event,
                 profile: Profile | None = None, memory: dict[Path, Sample | None] | None = None):
        self.paths = paths
        self.cancel = cancel
        self.profile = profile
        self.done = 0
        self.recheck = Event()
        self.memory = memory or {}
        self.updates: SimpleQueue[tuple[Path, Sample | None]] = SimpleQueue()
        # Snapshot the current settings; never touch a mutable GUI cache on a worker.
        sizes = [QSize(cache.thumbnail_size)]
        sizes.extend(QSize(*s) for s in reversed(THUMBNAIL_SIZES.values()) if QSize(*s) != sizes[0])
        self.caches = [ThumbnailCache(size, cache.cache_dir) for size in sizes]
        self.submitted = perf_counter()

    def run(self) -> dict[Path, Sample | None]:
        token = current.set(self.profile)
        try:
            if self.profile:
                self.profile.seconds["executor_wait"] = perf_counter() - self.submitted
            results = {}
            pending = []
            # Re-enabling the feature validates in-memory entries off the GUI
            # thread. Slider and tag changes never reach this loop.
            for path in self.paths:
                if self.cancel.is_set():
                    return results
                sample = self.memory.get(path)
                if sample is not None:
                    try:
                        if sample.signature == _signature(_stat(path)):
                            if self.profile:
                                self.profile.counts["memory_hits"] += 1
                            self._publish(results, path, sample)
                            continue
                    except OSError:
                        pass
                pending.append(path)
            if pending:
                with _open_cache() as db:
                    self._run(db, pending, results)
            # A second feature may have been enabled after some photos were
            # read. Coalesce requests on this same worker, without decoding
            # unchanged images a second time.
            while self.recheck.is_set() and not self.cancel.is_set():
                self.recheck.clear()
                changed = []
                for path, sample in results.items():
                    if self.cancel.is_set():
                        return results
                    try:
                        if sample is None or sample.signature != _signature(_stat(path)):
                            changed.append(path)
                    except OSError:
                        changed.append(path)
                if changed:
                    with _open_cache() as db:
                        self._run(db, changed, results)
            return results
        finally:
            current.reset(token)

    def _publish(self, results, path, sample):
        results[path] = sample
        self.updates.put((path, sample))
        self.done = len(results)

    def _read(self, path, saved, writes):
        info = _stat(path)
        key, sig = _key(path), _signature(info)
        row = saved.get(key)
        if row and row.signature == sig:
            if self.profile:
                self.profile.counts["persistent_hits"] += 1
            return row

        # Never use an unbound JPEG if we already know the source changed
        # without changing size or mtime. A version-only upgrade is safe to try.
        previous = row or self.memory.get(path)
        old = previous.signature if previous else None
        replaced = (old and old.split(":")[:2] == sig.split(":")[:2]
                    and old.rsplit(":", 1)[0] != sig.rsplit(":", 1)[0])
        sample, verified = _sample(path, info, self.caches, not replaced)
        if sample is None or _signature(_stat(path)) != sig:
            return None
        if verified and writes is not None:
            checksum = _checksum(sample.pixels, sample.brightness)
            writes.append((key, sig, sample.pixels, sample.brightness, checksum))
        return Sample(sample.pixels, sample.brightness, sig)

    def _run(self, db, pending, results):
        for start in range(0, len(pending), BATCH):
            if self.cancel.is_set():
                break
            paths = pending[start:start + BATCH]
            try:
                saved = _lookup(db, paths)
            except sqlite3.Error:
                logging.warning("Analysis lookup failed", exc_info=True)
                saved, db = {}, None
            writes = [] if db is not None else None
            for path in paths:
                if self.cancel.is_set():
                    break
                try:
                    sample = self._read(path, saved, writes)
                except Exception:
                    logging.warning("Could not analyze %s", path, exc_info=True)
                    sample = None
                if sample is None and self.profile:
                    self.profile.counts["failures"] += 1
                self._publish(results, path, sample)
            if writes:
                try:
                    _write(db, writes)
                except sqlite3.Error:
                    logging.warning("Analysis write failed", exc_info=True)
                    db = None
