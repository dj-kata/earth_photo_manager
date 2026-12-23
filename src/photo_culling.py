from __future__ import annotations

import logging
import os
import stat
from collections import Counter
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Callable

import numpy as np
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QImageReader

from src.analysis_profile import read_original, timed
from src.models import RAW_EXTENSIONS, ImageFile


@dataclass(frozen=True)
class Sample:
    pixels: bytes
    brightness: float
    signature: str | None = field(default=None, compare=False, repr=False)


def sample_image(path: Path) -> Sample | None:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > 128:
        reader.setScaledSize(size.scaled(QSize(128, 128), Qt.KeepAspectRatio))
    image = read_original(reader)
    if image.isNull():
        logging.warning("Cannot decode %s: %s", path, reader.errorString())
        return None
    return sample_pixels(image)


@timed("resize")
def _rgb_pixels(image: QImage) -> bytes:
    small = image.scaled(32, 32, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    # 32 RGB pixels per row require no alignment padding.
    rgb = small.convertToFormat(QImage.Format_RGB888)
    return bytes(rgb.constBits())


@timed("brightness")
def _brightness(pixels: bytes) -> float:
    luma = sum(weight * sum(pixels[i::3]) for i, weight in enumerate((299, 587, 114)))
    return luma / (1000 * 32 * 32)


def sample_pixels(image: QImage) -> Sample:
    pixels = _rgb_pixels(image)
    return Sample(pixels, _brightness(pixels))


def analyze(paths: list[Path], cancel: Event) -> dict[Path, Sample | None]:
    results = {}
    for path in paths:
        if cancel.is_set():
            break
        try:
            results[path] = sample_image(path)
        except CancelledError:
            raise
        except Exception:
            logging.exception("Image analysis failed for %s", path)
            results[path] = None
    return results


@timed("similarity")
def similar_neighbors(paths: list[Path], samples: dict[Path, Sample | None]) -> set[Path]:
    matches = set()
    # Overlap chunks by one image so comparisons across boundaries are included.
    for start in range(0, len(paths) - 1, 256):
        chunk = paths[start:start + 257]
        rows = [samples.get(path) for path in chunk]
        valid = np.array([row is not None for row in rows])
        pixels = np.frombuffer(
            b"".join(row.pixels if row else bytes(3072) for row in rows),
            dtype=np.uint8,
        ).reshape(len(rows), 3072)
        delta = np.subtract(pixels[1:], pixels[:-1], dtype=np.int16)
        sad = np.abs(delta, out=delta).sum(axis=1, dtype=np.int32)
        for i in np.flatnonzero(valid[1:] & valid[:-1] & (sad <= 10 * 3072)):
            matches.update((chunk[i], chunk[i + 1]))
    return matches


@dataclass(frozen=True)
class FileIdentity:
    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _check_directory(folder: Path) -> os.stat_result:
    info = folder.lstat()
    if _linked(info) or not stat.S_ISDIR(info.st_mode):
        raise OSError(f"Unsafe directory: {folder}")
    return info


def _identity(path: Path) -> FileIdentity:
    for parent in reversed(path.absolute().parents):
        _check_directory(parent)
    info = path.lstat()
    if _linked(info) or not stat.S_ISREG(info.st_mode) or not info.st_ino:
        raise OSError(f"Cannot identify regular file: {path}")
    return FileIdentity(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(frozen=True)
class RawTarget:
    jpeg: Path
    raw: Path
    jpeg_id: FileIdentity
    raw_id: FileIdentity

    def unchanged(self) -> bool:
        try:
            return _identity(self.jpeg) == self.jpeg_id and _identity(self.raw) == self.raw_id
        except OSError:
            logging.warning("Cannot verify %s and %s", self.jpeg, self.raw, exc_info=True)
            return False


class _DirectoryIndex:
    """One approved scan. Only our own removals may change its membership."""

    def __init__(self) -> None:
        self.entries: dict[Path, dict[str, int]] = {}
        self.stamps: dict[Path, tuple[int, ...]] = {}
        self.handles: dict[Path, int] = {}
        self.checking: Path | None = None
        self.inconsistent = False

    def close(self) -> None:
        if os.name == "nt":
            for handle in self.handles.values():
                _kernel.FindCloseChangeNotification(handle)
        self.handles.clear()
        self.entries.clear()
        self.stamps.clear()
        self.checking = None
        self.inconsistent = False

    def begin(self, folder: Path) -> dict[str, int]:
        if folder not in self.entries:
            self.stamps[folder] = _stamp(folder)
            if os.name == "nt":
                # Windows st_ctime is creation time. Watch file and directory names
                # before enumerating, without following reparse points recursively.
                handle = _kernel.FindFirstChangeNotificationW(str(folder), False, 3)
                if handle not in (None, ctypes.c_void_p(-1).value):
                    self.handles[folder] = handle
        # Overlapping JPEG scopes must never write into an earlier listing.
        snapshot: dict[str, int] = {}
        self.entries.setdefault(folder, snapshot)
        return snapshot

    def changed(self, removed: Path | None, cancel: Event) -> bool:
        if self.inconsistent:
            return True
        if removed is not None:
            self.entries[removed.parent].pop(removed.name, None)
        for folder, previous in self.entries.items():
            if cancel.is_set():
                raise CancelledError()
            self.checking = folder
            stamp = _stamp(folder)
            check = stamp != self.stamps[folder] or (
                removed is not None and folder == removed.parent
            )
            if os.name == "nt":
                handle = self.handles.get(folder)
                if handle is None:
                    check = True  # Unsupported share: enumerate conservatively.
                else:
                    status = _kernel.WaitForSingleObject(handle, 0)
                    if status == 0:
                        if not _kernel.FindNextChangeNotification(handle):
                            raise ctypes.WinError()
                        check = True
                    elif status != 258:  # WAIT_TIMEOUT
                        raise ctypes.WinError()
            elif stamp[2] % 1_000_000_000 == 0:
                # A second-resolution change timestamp can hide rapid additions.
                check = True
            if not check:
                continue
            # Re-read only the affected level. Compare names and kinds, not just
            # counts: deleting A.nef and adding B.cr3 leaves the count unchanged.
            count = 0
            with os.scandir(folder) as entries:
                for entry in entries:
                    if cancel.is_set():
                        raise CancelledError()
                    if previous.get(entry.name) != _entry_kind(entry):
                        return True
                    count += 1
            if count != len(previous):
                return True
            self.stamps[folder] = stamp
        return False


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.FindFirstChangeNotificationW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
    _kernel.FindFirstChangeNotificationW.restype = wintypes.HANDLE
    _kernel.FindNextChangeNotification.argtypes = [wintypes.HANDLE]
    _kernel.FindCloseChangeNotification.argtypes = [wintypes.HANDLE]
    _kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel.WaitForSingleObject.restype = wintypes.DWORD


def _stamp(path: Path) -> tuple[int, ...]:
    info = _check_directory(path)
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_mode


def _entry_kind(entry: os.DirEntry) -> int:
    if os.name == "nt":
        info = entry.stat(follow_symlinks=False)
        return 0 if _linked(info) else stat.S_IFMT(info.st_mode)
    if entry.is_symlink():
        return 0
    if entry.is_dir(follow_symlinks=False):
        return stat.S_IFDIR
    return stat.S_IFREG if entry.is_file(follow_symlinks=False) else 0


def _scan_folder(
    folder: Path, stems: set[str], cancel: Event, index: _DirectoryIndex | None
) -> dict[str, list[Path]]:
    found = {stem: [] for stem in stems}
    pending = [folder]
    for parent in reversed(folder.absolute().parents):
        _check_directory(parent)
    while pending:
        if cancel.is_set():
            raise CancelledError()
        current = pending.pop()
        _check_directory(current)
        snapshot = index.begin(current) if index else None
        with os.scandir(current) as entries:
            for entry in entries:
                if cancel.is_set():
                    raise CancelledError()
                info = entry.stat(follow_symlinks=False)
                if snapshot is not None:
                    snapshot[entry.name] = 0 if _linked(info) else stat.S_IFMT(info.st_mode)
                if _linked(info):
                    continue
                path = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode) and path.suffix.lower() in RAW_EXTENSIONS:
                    stem = path.stem.casefold()
                    if stem in found:
                        found[stem].append(path)
        if index is not None and snapshot != index.entries[current]:
            # Even if timestamps agree, these candidates span different listings.
            index.inconsistent = True
    return found


def raw_targets(
    images: list[ImageFile], cancel: Event | None = None, *, index: _DirectoryIndex | None = None
) -> dict[Path, RawTarget]:
    cancel = cancel or Event()
    groups: dict[Path, dict[str, list[Path]]] = {}
    for image in images:
        path = image.path
        if path.suffix.lower() in {".jpg", ".jpeg"}:
            groups.setdefault(path.parent, {}).setdefault(path.stem.casefold(), []).append(path)

    candidates = []
    references: Counter[FileIdentity] = Counter()
    failed = []
    for folder, stems in groups.items():
        if cancel.is_set():
            raise CancelledError()
        try:
            found = _scan_folder(folder, set(stems), cancel, index)
            for stem, raws in found.items():
                # Count even ambiguous forward matches in the reverse lookup.
                for raw in raws:
                    if cancel.is_set():
                        raise CancelledError()
                    raw_id = _identity(raw)
                    references[raw_id] += len(stems[stem])
                    if len(raws) == len(stems[stem]) == 1:
                        jpeg = stems[stem][0]
                        try:
                            jpeg_id = _identity(jpeg)
                        except OSError:
                            logging.warning("Cannot verify JPEG %s", jpeg, exc_info=True)
                            continue
                        if jpeg_id != raw_id:
                            candidates.append(RawTarget(jpeg, raw, jpeg_id, raw_id))
        except OSError:
            logging.exception("Incomplete RAW scan under %s", folder)
            failed.append(folder)

    if index and failed:
        # Never compare a partial snapshot from a failed subtree.
        for path in list(index.entries):
            if any(path.is_relative_to(folder) for folder in failed):
                del index.entries[path]
    return {
        pair.raw: pair for pair in candidates
        if references[pair.raw_id] == 1
        and not any(pair.raw.is_relative_to(folder) for folder in failed)
    }


def _membership_changed(
    index: _DirectoryIndex,
    removed: Path | None,
    cancel: Event,
    verified: dict[Path, RawTarget],
) -> bool:
    """Permanently drop unverified scopes, then check the independent ones."""
    while verified:
        index.checking = None
        try:
            return index.changed(removed, cancel)
        except OSError:
            failed = index.checking
            logging.exception("Cannot verify RAW directory membership: %s", failed)
            if failed is None or failed not in index.entries:
                verified.clear()
                break
            for raw, pair in list(verified.items()):
                scope = pair.jpeg.parent
                if failed.is_relative_to(scope) or scope.is_relative_to(failed):
                    del verified[raw]
            # The failed subtree can no longer contribute to any surviving pair.
            for folder in list(index.entries):
                if folder.is_relative_to(failed):
                    del index.entries[folder]
            # Keep forcing a listing of our deletion site if it is still in scope.
            if removed is not None and removed.parent not in index.entries:
                removed = None
    return False


@dataclass
class RawBatch:
    approved: dict[Path, RawTarget]
    delete: Callable[[Path], None]
    count: int = 0

    def run(self, images: list[ImageFile], cancel: Event) -> list[tuple[Path, OSError]]:
        """Run on a worker. Never extend the set confirmed by the user."""
        errors = []
        index = _DirectoryIndex()
        removed = None
        try:
            verified = raw_targets(images, cancel, index=index)
            for raw, pair in self.approved.items():
                if cancel.is_set():
                    break
                if verified.get(raw) != pair:
                    continue
                changed = _membership_changed(index, removed, cancel, verified)
                removed = None
                if changed:
                    index.close()
                    refreshed = raw_targets(images, cancel, index=index)
                    verified = {p: t for p, t in verified.items() if refreshed.get(p) == t}
                    if _membership_changed(index, None, cancel, verified):
                        continue  # Still changing; do not chase a moving target.
                if verified.get(raw) != pair or not pair.unchanged() or cancel.is_set():
                    continue
                try:
                    self.delete(raw)
                    removed = raw
                    self.count += 1
                except OSError as exc:
                    errors.append((raw, exc))
        except CancelledError:
            pass
        finally:
            index.close()
        return errors
