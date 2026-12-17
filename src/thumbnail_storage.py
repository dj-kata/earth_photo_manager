"""Relocate only Earth Photo Manager's sharded JPEG caches, never the album."""

from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import suppress
import errno
import filecmp
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from typing import Callable, Iterator


CUSTOM_CACHE_FOLDER = "earth_photo_manager_thumbnails"
_CACHE_NAME = re.compile(r"[A-Za-z0-9_.-]+_([0-9a-f]{16})\.jpg")
_SHARD = re.compile(r"[0-9a-f]{2}")


def _is_link(info: os.stat_result) -> bool:
    # lstat also exposes Windows junctions on Python 3.11.
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _require_directory(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or _is_link(info):
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), path)


def _cache_files(root: Path) -> Iterator[Path]:
    try:
        _require_directory(root)
    except FileNotFoundError:
        return  # No thumbnails have been generated yet.
    for shard in root.iterdir():
        if not _SHARD.fullmatch(shard.name):
            continue
        info = shard.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            continue
        for path in shard.iterdir():
            match = _CACHE_NAME.fullmatch(path.name)
            if match is None or not match[1].startswith(shard.name):
                continue
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and not _is_link(info):
                yield path.relative_to(root)


def _copy_cache_file(source: Path, target: Path) -> bool:
    """Never overwrite a destination file, even when resuming a partial move."""
    try:
        output = target.open("xb")
    except FileExistsError:
        info = target.lstat()
        if (
            _is_link(info)
            or not stat.S_ISREG(info.st_mode)
            or not filecmp.cmp(source, target, shallow=False)
        ):
            raise
        return False
    try:
        with output, source.open("rb") as data:
            shutil.copyfileobj(data, output)
        if not filecmp.cmp(source, target, shallow=False):
            raise OSError(errno.EIO, os.strerror(errno.EIO), target)
    except Exception:
        with suppress(OSError):
            target.unlink()
        raise
    return True


def relocate_thumbnail_cache(
    source: Path,
    destination: Path,
    *,
    migrate: bool,
    save_location: Callable[[Path], None],
    progress: Callable[[int, int], None] = lambda done, total: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> int:
    """Copy before committing the location, then remove only verified originals.

    Call after active thumbnail jobs finish, with new jobs paused.
    A nonzero result counts old copies we could not safely remove.
    """
    if source == destination:
        return 0
    old, new = source.resolve(), destination.resolve()
    if old == new or old in new.parents or new in old.parents:
        raise ValueError("overlap")

    destination.mkdir(parents=True, exist_ok=True)
    _require_directory(destination)
    with tempfile.TemporaryFile(dir=destination):
        pass
    for shard in destination.iterdir():
        if _SHARD.fullmatch(shard.name):
            _require_directory(shard)

    files: list[Path] = []
    created: list[Path] = []
    try:
        if migrate:
            for relative in _cache_files(source):
                if cancelled():
                    raise CancelledError
                files.append(relative)
            for index, relative in enumerate(files, 1):
                if cancelled():
                    raise CancelledError
                target = destination / relative
                target.parent.mkdir(exist_ok=True)
                _require_directory(target.parent)
                if _copy_cache_file(source / relative, target):
                    created.append(target)
                if index % 32 == 0 or index == len(files):
                    progress(index, len(files))
        if cancelled():
            raise CancelledError
        save_location(destination)
    except Exception:
        for path in created:
            with suppress(OSError):
                path.unlink()
        raise

    # Never undo the new setting after this point. A locked file, a changed
    # source, or a disconnected drive must not lead to deleting the only copy.
    remaining = 0
    for index, relative in enumerate(files, 1):
        original, target = source / relative, destination / relative
        try:
            _require_directory(original.parent)
            _require_directory(target.parent)
            if (
                _is_link(original.lstat())
                or _is_link(target.lstat())
                or not filecmp.cmp(original, target, shallow=False)
            ):
                remaining += 1
            else:
                original.unlink()
        except OSError:
            remaining += 1
        if index % 32 == 0 or index == len(files):
            progress(len(files) + index, len(files))
    for shard in {relative.parent for relative in files}:
        with suppress(OSError):
            (source / shard).rmdir()  # Only if empty; never remove an album tree.
    return remaining
