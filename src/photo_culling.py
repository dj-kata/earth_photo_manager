from __future__ import annotations

import logging
import os
import stat
from collections import Counter
from concurrent.futures import CancelledError
from dataclasses import dataclass
from pathlib import Path
from threading import Event

import numpy as np
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QImageReader

from src.models import RAW_EXTENSIONS, ImageFile


@dataclass(frozen=True)
class Sample:
    pixels: bytes
    brightness: float


def sample_image(path: Path) -> Sample | None:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > 128:
        reader.setScaledSize(size.scaled(QSize(128, 128), Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        logging.warning("Cannot decode %s: %s", path, reader.errorString())
        return None
    small = image.scaled(32, 32, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    # 32 RGB pixels per row require no alignment padding.
    rgb = small.convertToFormat(QImage.Format_RGB888)
    pixels = bytes(rgb.constBits())
    luma = sum(weight * sum(pixels[i::3]) for i, weight in enumerate((299, 587, 114)))
    return Sample(pixels, luma / (1000 * 32 * 32))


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


def _check_directory(folder: Path) -> None:
    info = folder.lstat()
    if _linked(info) or not stat.S_ISDIR(info.st_mode):
        raise OSError(f"Unsafe directory: {folder}")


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


def _scan_folder(folder: Path, stems: set[str], cancel: Event) -> dict[str, list[Path]]:
    found = {stem: [] for stem in stems}
    pending = [folder]
    for parent in reversed(folder.absolute().parents):
        _check_directory(parent)
    while pending:
        if cancel.is_set():
            raise CancelledError()
        current = pending.pop()
        _check_directory(current)
        with os.scandir(current) as entries:
            for entry in entries:
                if cancel.is_set():
                    raise CancelledError()
                info = entry.stat(follow_symlinks=False)
                if _linked(info):
                    continue
                path = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode) and path.suffix.lower() in RAW_EXTENSIONS:
                    stem = path.stem.casefold()
                    if stem in found:
                        found[stem].append(path)
    return found


def raw_targets(images: list[ImageFile], cancel: Event | None = None) -> dict[Path, RawTarget]:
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
            found = _scan_folder(folder, set(stems), cancel)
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

    return {
        pair.raw: pair for pair in candidates
        if references[pair.raw_id] == 1
        and not any(pair.raw.is_relative_to(folder) for folder in failed)
    }
