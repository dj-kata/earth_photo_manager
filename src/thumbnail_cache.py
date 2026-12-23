from __future__ import annotations

import ctypes
from datetime import datetime
import hashlib
import json
import os
import re
from os import stat_result
from pathlib import Path
import struct
import sys
import threading
import time
from typing import BinaryIO

from PySide6.QtCore import QIODevice, QSaveFile, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QTransform

from src.analysis_profile import read_original, timed
from src.app_paths import THUMBNAIL_DIR_NAME, data_dir, thumbnail_dir
from src.settings import THUMBNAIL_SIZES

CACHE_DIR_NAME = THUMBNAIL_DIR_NAME
JPEG_THUMBNAIL_MAX_SCAN_BYTES = 1024 * 1024
JPEG_MARKER_PREFIX = 0xFF
JPEG_MARKER_SOI = 0xD8
JPEG_MARKER_EOI = 0xD9
JPEG_MARKER_SOS = 0xDA
JPEG_MARKER_APP1 = 0xE1
THUMBNAIL_PROFILE_ENV = "EPM_THUMBNAIL_PROFILE"
THUMBNAIL_PROFILE_LOG_ENV = "EPM_THUMBNAIL_PROFILE_LOG"
_THUMBNAIL_PROFILE_TRUE_VALUES = {"1", "true", "yes", "on"}
_thumbnail_profile_lock = threading.Lock()
_ProfileSteps = list[tuple[str, float]]
_ProfileMetrics = dict[str, int | float | str | bool]


def _thumbnail_profile_enabled() -> bool:
    value = os.environ.get(THUMBNAIL_PROFILE_ENV, "").strip().casefold()
    return value in _THUMBNAIL_PROFILE_TRUE_VALUES


def _thumbnail_profile_step_start(profile_steps: _ProfileSteps | None) -> float:
    if profile_steps is None:
        return 0.0
    return time.perf_counter()


def _add_thumbnail_profile_step(
    profile_steps: _ProfileSteps | None,
    name: str,
    start: float,
) -> None:
    if profile_steps is None:
        return
    profile_steps.append((name, round((time.perf_counter() - start) * 1000, 3)))


def _write_thumbnail_profile(
    source_path: Path,
    cache_path: Path | None,
    route: str,
    success: bool,
    start: float,
    profile_steps: _ProfileSteps | None,
    profile_metrics: _ProfileMetrics | None = None,
) -> None:
    if not _thumbnail_profile_enabled():
        return

    steps = profile_steps or []
    event = {
        "timestamp": datetime.now().isoformat(timespec="milliseconds"),
        "thread": threading.current_thread().name,
        "source_path": str(source_path),
        "cache_path": str(cache_path) if cache_path is not None else None,
        "route": route,
        "success": success,
        "total_ms": round((time.perf_counter() - start) * 1000, 3),
        "steps_ms": [
            {"name": name, "ms": elapsed_ms}
            for name, elapsed_ms in steps
        ],
    }
    if profile_metrics:
        event["metrics"] = profile_metrics
    log_path_text = os.environ.get(THUMBNAIL_PROFILE_LOG_ENV, "").strip()
    log_path = (
        Path(log_path_text)
        if log_path_text
        else data_dir() / "thumbnail_profile.log"
    )
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with _thumbnail_profile_lock, log_path.open("a", encoding="utf-8") as file:
            file.write(f"{line}\n")
    except OSError:
        pass


class ThumbnailCache:
    def __init__(self, thumbnail_size: QSize, cache_dir: Path | None = None) -> None:
        self.thumbnail_size = thumbnail_size
        self.cache_dir = cache_dir if cache_dir is not None else thumbnail_dir()

    def path_for(self, source_path: Path) -> Path | None:
        try:
            stat = source_path.stat()
        except OSError:
            return None

        return self.path_for_stat(source_path, stat)

    def path_for_stat(self, source_path: Path, stat: stat_result) -> Path:
        return make_thumbnail_path(
            self.cache_dir,
            source_path,
            stat,
            self.thumbnail_size.width(),
            self.thumbnail_size.height(),
        )

    def cached_path_for(
        self, source_path: Path, info: stat_result | None = None,
    ) -> Path | None:
        cache_path = (self.path_for(source_path) if info is None
                      else self.path_for_stat(source_path, info))
        try:
            if cache_path is not None and cache_path.is_file():
                return cache_path
        except OSError:
            pass
        return None


def legacy_thumbnail(
    cache_dir: Path, source: Path, info: stat_result, width: int, height: int,
) -> Path | None:
    """Old entries are usable for display, but cannot prove source identity."""
    path = make_thumbnail_path(cache_dir, source, info, width, height, legacy=True)
    try:
        # A more recent change/creation time is evidence against reuse.
        # The converse is not proof (e.g. a moved or restored thumbnail).
        if path.stat().st_mtime_ns >= info.st_ctime_ns:
            return path
    except OSError:
        pass
    return None


def make_thumbnail_path(
    cache_dir: Path,
    source_path: Path,
    stat: stat_result,
    width: int,
    height: int,
    *, legacy: bool = False,
) -> Path:
    digest, filename = make_thumbnail_digest_and_filename(
        source_path,
        stat,
        width,
        height,
        legacy=legacy,
    )
    return cache_dir / digest[:2] / filename


def make_thumbnail_digest_and_filename(
    source_path: Path,
    stat: stat_result,
    width: int,
    height: int,
    *, legacy: bool = False,
) -> tuple[str, str]:
    try:
        normalized_path = str(source_path.resolve())
    except OSError:
        normalized_path = str(source_path)

    key = "|".join(
        [
            normalized_path,
            str(stat.st_mtime_ns),
            str(stat.st_size),
            str(width),
            str(height),
        ]
    )
    if not legacy:
        # Include the same identity fields as analysis_cache._signature. Keep
        # the sharding and filename format understood by cache relocation.
        key += f"|id:{stat.st_dev}:{stat.st_ino}:{stat.st_ctime_ns}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", source_path.stem).strip("._")
    if not safe_stem:
        safe_stem = "image"
    filename = f"{safe_stem}_{digest[:16]}.jpg"
    return digest, filename


def create_thumbnail_file_for_cache_dir(
    source_path_text: str,
    cache_dir_text: str,
    width: int,
    height: int,
    *,
    decoded: list[QImage] | None = None,
    allow_legacy: bool = True,
) -> tuple[str, str | None]:
    profile_enabled = _thumbnail_profile_enabled()
    profile_start = time.perf_counter() if profile_enabled else 0.0
    profile_steps: _ProfileSteps | None = [] if profile_enabled else None
    profile_metrics: _ProfileMetrics | None = {} if profile_enabled else None
    source_path = Path(source_path_text)
    step_start = _thumbnail_profile_step_start(profile_steps)
    try:
        stat = source_path.stat()
    except OSError:
        _add_thumbnail_profile_step(profile_steps, "stat", step_start)
        _write_thumbnail_profile(
            source_path,
            None,
            "stat_failed",
            False,
            profile_start,
            profile_steps,
            profile_metrics,
        )
        return source_path_text, None
    _add_thumbnail_profile_step(profile_steps, "stat", step_start)

    cache_dir = Path(cache_dir_text)
    step_start = _thumbnail_profile_step_start(profile_steps)
    cache_path = make_thumbnail_path(
        cache_dir,
        source_path,
        stat,
        width,
        height,
    )
    _add_thumbnail_profile_step(profile_steps, "make_cache_path", step_start)
    step_start = _thumbnail_profile_step_start(profile_steps)
    hit = cache_path.is_file()
    if not hit and allow_legacy:
        old = legacy_thumbnail(cache_dir, source_path, stat, width, height)
        if old is not None:
            cache_path, hit = old, True
    if hit:
        _add_thumbnail_profile_step(profile_steps, "cache_exists", step_start)
        _write_thumbnail_profile(
            source_path,
            cache_path,
            "cache_hit",
            True,
            profile_start,
            profile_steps,
            profile_metrics,
        )
        return source_path_text, str(cache_path)
    _add_thumbnail_profile_step(profile_steps, "cache_exists", step_start)

    return create_thumbnail_file(
        source_path_text,
        str(cache_path),
        width,
        height,
        decoded=decoded,
        profile_start=profile_start,
        profile_steps=profile_steps,
        profile_metrics=profile_metrics,
    )


@timed("thumbnail_generation")
def create_thumbnail_file(
    source_path_text: str,
    cache_path_text: str,
    width: int,
    height: int,
    *,
    decoded: list[QImage] | None = None,
    profile_start: float | None = None,
    profile_steps: _ProfileSteps | None = None,
    profile_metrics: _ProfileMetrics | None = None,
) -> tuple[str, str | None]:
    profile_enabled = profile_steps is not None or _thumbnail_profile_enabled()
    if profile_start is None:
        profile_start = time.perf_counter() if profile_enabled else 0.0
    if profile_steps is None and profile_enabled:
        profile_steps = []
    if profile_metrics is None and profile_enabled:
        profile_metrics = {}

    source_path = Path(source_path_text)
    cache_path = Path(cache_path_text)
    step_start = _thumbnail_profile_step_start(profile_steps)
    if cache_path.exists():
        _add_thumbnail_profile_step(profile_steps, "cache_exists", step_start)
        _write_thumbnail_profile(
            source_path,
            cache_path,
            "cache_hit",
            True,
            profile_start,
            profile_steps,
            profile_metrics,
        )
        return source_path_text, cache_path_text
    _add_thumbnail_profile_step(profile_steps, "cache_exists", step_start)

    target_size = QSize(width, height)
    if _save_windows_shell_thumbnail(
        source_path,
        cache_path,
        target_size,
        cache_only=True,
        profile_steps=profile_steps,
        profile_prefix="shell_cache",
    ):
        _write_thumbnail_profile(
            source_path,
            cache_path,
            "shell_cache",
            True,
            profile_start,
            profile_steps,
            profile_metrics,
        )
        return source_path_text, cache_path_text

    if _save_embedded_jpeg_thumbnail(
        source_path,
        cache_path,
        target_size,
        profile_steps=profile_steps,
        profile_metrics=profile_metrics,
    ):
        _write_thumbnail_profile(
            source_path,
            cache_path,
            "embedded_jpeg",
            True,
            profile_start,
            profile_steps,
            profile_metrics,
        )
        return source_path_text, cache_path_text

    if _save_windows_shell_thumbnail(
        source_path,
        cache_path,
        target_size,
        cache_only=False,
        profile_steps=profile_steps,
        profile_prefix="shell_generate",
    ):
        _write_thumbnail_profile(
            source_path,
            cache_path,
            "shell_generate",
            True,
            profile_start,
            profile_steps,
            profile_metrics,
        )
        return source_path_text, cache_path_text

    step_start = _thumbnail_profile_step_start(profile_steps)
    reader = QImageReader(str(source_path))
    reader.setAutoTransform(True)

    original_size = reader.size()
    if original_size.isValid():
        scaled_size = original_size.scaled(
            target_size,
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        if (
            scaled_size.width() < original_size.width()
            or scaled_size.height() < original_size.height()
        ):
            reader.setScaledSize(scaled_size)
    _add_thumbnail_profile_step(profile_steps, "qimage_setup", step_start)

    step_start = _thumbnail_profile_step_start(profile_steps)
    image = read_original(reader)
    if decoded is not None:
        decoded.append(image)  # Reuse the read even if saving the JPEG fails.
    _add_thumbnail_profile_step(profile_steps, "qimage_read", step_start)
    if image.isNull():
        _write_thumbnail_profile(
            source_path,
            cache_path,
            "qimage_read_failed",
            False,
            profile_start,
            profile_steps,
            profile_metrics,
        )
        return source_path_text, None

    if image.width() > width or image.height() > height:
        step_start = _thumbnail_profile_step_start(profile_steps)
        image = image.scaled(
            target_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        _add_thumbnail_profile_step(profile_steps, "qimage_scale", step_start)

    step_start = _thumbnail_profile_step_start(profile_steps)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if not _save_atomic(image, cache_path):
        _add_thumbnail_profile_step(profile_steps, "qimage_save", step_start)
        _write_thumbnail_profile(
            source_path,
            cache_path,
            "qimage_save_failed",
            False,
            profile_start,
            profile_steps,
        )
        return source_path_text, None
    _add_thumbnail_profile_step(profile_steps, "qimage_save", step_start)
    _write_thumbnail_profile(
        source_path,
        cache_path,
        "qimage",
        True,
        profile_start,
        profile_steps,
        profile_metrics,
    )
    return source_path_text, cache_path_text


def _save_atomic(image: QImage, path: Path) -> bool:
    """Readers should only see a complete JPEG, including across processes."""
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        return False
    if not image.save(output, "JPG", 82):
        output.cancelWriting()
        return False
    return output.commit()


def _save_image_thumbnail(
    image: QImage,
    cache_path: Path,
    target_size: QSize,
    *,
    profile_steps: _ProfileSteps | None = None,
    profile_prefix: str = "image",
) -> bool:
    if image.isNull():
        return False

    # Camera EXIF previews are often only 160 × 120. QIcon does not enlarge
    # them, so try a higher-resolution source for the larger presets.
    if (
        target_size.width() > THUMBNAIL_SIZES["small"][0]
        and image.width() < target_size.width()
        and image.height() < target_size.height()
    ):
        return False

    if (
        image.width() > target_size.width()
        or image.height() > target_size.height()
    ):
        step_start = _thumbnail_profile_step_start(profile_steps)
        image = image.scaled(
            target_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        _add_thumbnail_profile_step(
            profile_steps,
            f"{profile_prefix}_scale",
            step_start,
        )

    step_start = _thumbnail_profile_step_start(profile_steps)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    saved = _save_atomic(image, cache_path)
    _add_thumbnail_profile_step(
        profile_steps,
        f"{profile_prefix}_save",
        step_start,
    )
    return saved


def _save_embedded_jpeg_thumbnail(
    source_path: Path,
    cache_path: Path,
    target_size: QSize,
    *,
    profile_steps: _ProfileSteps | None = None,
    profile_metrics: _ProfileMetrics | None = None,
) -> bool:
    if source_path.suffix.casefold() not in {".jpg", ".jpeg"}:
        return False

    step_start = _thumbnail_profile_step_start(profile_steps)
    try:
        with source_path.open("rb") as file:
            (
                thumbnail_data,
                orientation,
                scanned_bytes,
                marker_count,
                exif_segment_bytes,
            ) = _extract_exif_jpeg_thumbnail_from_file(file)
    except OSError:
        _add_thumbnail_profile_step(profile_steps, "embedded_scan_jpeg", step_start)
        return False
    _add_thumbnail_profile_step(profile_steps, "embedded_scan_jpeg", step_start)
    if profile_metrics is not None:
        profile_metrics["embedded_scanned_bytes"] = scanned_bytes
        profile_metrics["embedded_marker_count"] = marker_count
        if exif_segment_bytes is not None:
            profile_metrics["embedded_exif_segment_bytes"] = exif_segment_bytes

    if not thumbnail_data:
        return False
    if profile_metrics is not None:
        profile_metrics["embedded_thumbnail_bytes"] = len(thumbnail_data)

    step_start = _thumbnail_profile_step_start(profile_steps)
    image = QImage.fromData(thumbnail_data, "JPG")
    _add_thumbnail_profile_step(profile_steps, "embedded_decode", step_start)
    step_start = _thumbnail_profile_step_start(profile_steps)
    image = _apply_exif_orientation(image, orientation)
    _add_thumbnail_profile_step(profile_steps, "embedded_orientation", step_start)
    return _save_image_thumbnail(
        image,
        cache_path,
        target_size,
        profile_steps=profile_steps,
        profile_prefix="embedded",
    )


def _extract_exif_jpeg_thumbnail_from_file(
    file: BinaryIO,
) -> tuple[bytes | None, int, int, int, int | None]:
    header = file.read(2)
    scanned_bytes = len(header)
    marker_count = 0
    if header != bytes([JPEG_MARKER_PREFIX, JPEG_MARKER_SOI]):
        return None, 1, scanned_bytes, marker_count, None

    while scanned_bytes < JPEG_THUMBNAIL_MAX_SCAN_BYTES:
        marker_prefix = file.read(1)
        scanned_bytes += len(marker_prefix)
        if marker_prefix != bytes([JPEG_MARKER_PREFIX]):
            return None, 1, scanned_bytes, marker_count, None

        marker_data = file.read(1)
        scanned_bytes += len(marker_data)
        while marker_data == bytes([JPEG_MARKER_PREFIX]):
            marker_data = file.read(1)
            scanned_bytes += len(marker_data)
        if not marker_data:
            return None, 1, scanned_bytes, marker_count, None

        marker = marker_data[0]
        marker_count += 1
        if marker in {JPEG_MARKER_SOS, JPEG_MARKER_EOI}:
            return None, 1, scanned_bytes, marker_count, None

        length_data = file.read(2)
        scanned_bytes += len(length_data)
        if len(length_data) != 2:
            return None, 1, scanned_bytes, marker_count, None
        segment_length = int.from_bytes(length_data, "big")
        if segment_length < 2:
            return None, 1, scanned_bytes, marker_count, None

        payload_length = segment_length - 2
        if marker == JPEG_MARKER_APP1:
            segment = file.read(payload_length)
            scanned_bytes += len(segment)
            if len(segment) != payload_length:
                return None, 1, scanned_bytes, marker_count, payload_length
            if segment.startswith(b"Exif\x00\x00"):
                thumbnail_data, orientation = _extract_exif_thumbnail_from_app1(
                    segment[6:]
                )
                return (
                    thumbnail_data,
                    orientation,
                    scanned_bytes,
                    marker_count,
                    payload_length,
                )
            continue

        file.seek(payload_length, 1)
        scanned_bytes += payload_length

    return None, 1, scanned_bytes, marker_count, None


def _extract_exif_jpeg_thumbnail(data: bytes) -> tuple[bytes | None, int]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None, 1

    index = 2
    while index + 4 <= len(data):
        if data[index] != 0xFF:
            return None, 1
        while index < len(data) and data[index] == 0xFF:
            index += 1
        if index >= len(data):
            return None, 1

        marker = data[index]
        index += 1
        if marker in {0xDA, 0xD9}:
            return None, 1
        if index + 2 > len(data):
            return None, 1

        segment_length = int.from_bytes(data[index:index + 2], "big")
        if segment_length < 2:
            return None, 1
        segment_start = index + 2
        segment_end = segment_start + segment_length - 2
        if segment_end > len(data):
            return None, 1

        segment = data[segment_start:segment_end]
        if marker == 0xE1 and segment.startswith(b"Exif\x00\x00"):
            return _extract_exif_thumbnail_from_app1(segment[6:])
        index = segment_end
    return None, 1


def _extract_exif_thumbnail_from_app1(tiff: bytes) -> tuple[bytes | None, int]:
    if len(tiff) < 8:
        return None, 1
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        return None, 1
    if _unpack_u16(tiff, 2, endian) != 42:
        return None, 1

    first_ifd_offset = _unpack_u32(tiff, 4, endian)
    orientation = 1
    for tag, value in _ifd_entries(tiff, first_ifd_offset, endian):
        if tag == 0x0112:
            orientation = value
            break

    thumbnail_ifd_offset = _next_ifd_offset(tiff, first_ifd_offset, endian)
    if thumbnail_ifd_offset is None:
        return None, orientation

    jpeg_offset = None
    jpeg_length = None
    for tag, value in _ifd_entries(tiff, thumbnail_ifd_offset, endian):
        if tag == 0x0201:
            jpeg_offset = value
        elif tag == 0x0202:
            jpeg_length = value

    if jpeg_offset is None or jpeg_length is None or jpeg_length <= 0:
        return None, orientation
    end = jpeg_offset + jpeg_length
    if jpeg_offset < 0 or end > len(tiff):
        return None, orientation
    thumbnail = tiff[jpeg_offset:end]
    if not thumbnail.startswith(b"\xff\xd8"):
        return None, orientation
    return thumbnail, orientation


def _apply_exif_orientation(image: QImage, orientation: int) -> QImage:
    if image.isNull() or orientation == 1:
        return image

    transform = QTransform()
    if orientation == 2:
        transform.scale(-1, 1)
    elif orientation == 3:
        transform.rotate(180)
    elif orientation == 4:
        transform.scale(1, -1)
    elif orientation == 5:
        transform.scale(-1, 1)
        transform.rotate(90)
    elif orientation == 6:
        transform.rotate(90)
    elif orientation == 7:
        transform.scale(-1, 1)
        transform.rotate(270)
    elif orientation == 8:
        transform.rotate(270)
    else:
        return image
    return image.transformed(transform, Qt.TransformationMode.SmoothTransformation)


def _ifd_entries(
    tiff: bytes,
    ifd_offset: int,
    endian: str,
) -> list[tuple[int, int]]:
    if ifd_offset < 0 or ifd_offset + 2 > len(tiff):
        return []
    count = _unpack_u16(tiff, ifd_offset, endian)
    entries: list[tuple[int, int]] = []
    for entry_index in range(count):
        offset = ifd_offset + 2 + entry_index * 12
        if offset + 12 > len(tiff):
            return entries
        tag = _unpack_u16(tiff, offset, endian)
        value = _ifd_entry_inline_value(tiff, offset, endian)
        entries.append((tag, value))
    return entries


def _ifd_entry_inline_value(tiff: bytes, offset: int, endian: str) -> int:
    field_type = _unpack_u16(tiff, offset + 2, endian)
    count = _unpack_u32(tiff, offset + 4, endian)
    value_offset = offset + 8
    if field_type == 3 and count == 1:
        return _unpack_u16(tiff, value_offset, endian)
    if field_type == 4 and count == 1:
        return _unpack_u32(tiff, value_offset, endian)
    return _unpack_u32(tiff, value_offset, endian)


def _next_ifd_offset(tiff: bytes, ifd_offset: int, endian: str) -> int | None:
    if ifd_offset < 0 or ifd_offset + 2 > len(tiff):
        return None
    count = _unpack_u16(tiff, ifd_offset, endian)
    next_offset_position = ifd_offset + 2 + count * 12
    if next_offset_position + 4 > len(tiff):
        return None
    next_offset = _unpack_u32(tiff, next_offset_position, endian)
    return next_offset or None


def _unpack_u16(data: bytes, offset: int, endian: str) -> int:
    return struct.unpack_from(f"{endian}H", data, offset)[0]


def _unpack_u32(data: bytes, offset: int, endian: str) -> int:
    return struct.unpack_from(f"{endian}I", data, offset)[0]


def _save_windows_shell_thumbnail(
    source_path: Path,
    cache_path: Path,
    target_size: QSize,
    *,
    cache_only: bool,
    profile_steps: _ProfileSteps | None = None,
    profile_prefix: str = "shell",
) -> bool:
    if sys.platform != "win32":
        return False
    step_start = _thumbnail_profile_step_start(profile_steps)
    try:
        image = _windows_shell_thumbnail(source_path, target_size, cache_only=cache_only)
    except OSError:
        _add_thumbnail_profile_step(
            profile_steps,
            f"{profile_prefix}_api",
            step_start,
        )
        return False
    _add_thumbnail_profile_step(profile_steps, f"{profile_prefix}_api", step_start)
    return _save_image_thumbnail(
        image,
        cache_path,
        target_size,
        profile_steps=profile_steps,
        profile_prefix=profile_prefix,
    )


if sys.platform == "win32":
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _SIZE(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    class _BITMAP(ctypes.Structure):
        _fields_ = [
            ("bmType", wintypes.LONG),
            ("bmWidth", wintypes.LONG),
            ("bmHeight", wintypes.LONG),
            ("bmWidthBytes", wintypes.LONG),
            ("bmPlanes", wintypes.WORD),
            ("bmBitsPixel", wintypes.WORD),
            ("bmBits", wintypes.LPVOID),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", _BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    _IID_ISHELL_ITEM_IMAGE_FACTORY = _GUID(
        0xBCC18B79,
        0xBA16,
        0x442F,
        (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B),
    )
    _COINIT_APARTMENTTHREADED = 0x2
    _RPC_E_CHANGED_MODE = 0x80010106
    _SIIGBF_BIGGERSIZEOK = 0x1
    _SIIGBF_MEMORYONLY = 0x2
    _SIIGBF_THUMBNAILONLY = 0x8
    _SIIGBF_INCACHEONLY = 0x10
    _BI_RGB = 0
    _DIB_RGB_COLORS = 0

    _ole32 = ctypes.OleDLL("ole32")
    _shell32 = ctypes.OleDLL("shell32")
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _ole32.CoInitializeEx.argtypes = [wintypes.LPVOID, wintypes.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.HRESULT
    _ole32.CoUninitialize.argtypes = []
    _ole32.CoUninitialize.restype = None
    _shell32.SHCreateItemFromParsingName.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPVOID,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(wintypes.LPVOID),
    ]
    _shell32.SHCreateItemFromParsingName.restype = ctypes.HRESULT
    _gdi32.GetObjectW.argtypes = [wintypes.HGDIOBJ, ctypes.c_int, wintypes.LPVOID]
    _gdi32.GetObjectW.restype = ctypes.c_int
    _gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.LPVOID,
        ctypes.POINTER(_BITMAPINFO),
        wintypes.UINT,
    ]
    _gdi32.GetDIBits.restype = ctypes.c_int
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int

    def _windows_shell_thumbnail(
        source_path: Path,
        target_size: QSize,
        *,
        cache_only: bool,
    ) -> QImage:
        initialized = _initialize_com_for_thread()
        item = wintypes.LPVOID()
        hbitmap = wintypes.HBITMAP()
        try:
            hr = _shell32.SHCreateItemFromParsingName(
                str(source_path),
                None,
                ctypes.byref(_IID_ISHELL_ITEM_IMAGE_FACTORY),
                ctypes.byref(item),
            )
            if hr < 0 or not item:
                raise OSError(hr, "SHCreateItemFromParsingName failed")

            flags = _SIIGBF_BIGGERSIZEOK | _SIIGBF_THUMBNAILONLY
            if cache_only:
                flags |= _SIIGBF_INCACHEONLY | _SIIGBF_MEMORYONLY

            vtable = ctypes.cast(
                item,
                ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
            ).contents
            get_image = ctypes.WINFUNCTYPE(
                ctypes.HRESULT,
                wintypes.LPVOID,
                _SIZE,
                ctypes.c_int,
                ctypes.POINTER(wintypes.HBITMAP),
            )(vtable[3])
            size = _SIZE(target_size.width(), target_size.height())
            hr = get_image(item, size, flags, ctypes.byref(hbitmap))
            if hr < 0 or not hbitmap:
                raise OSError(hr, "IShellItemImageFactory.GetImage failed")
            return _qimage_from_hbitmap(hbitmap)
        finally:
            if hbitmap:
                _gdi32.DeleteObject(hbitmap)
            if item:
                _release_com_object(item)
            if initialized:
                _ole32.CoUninitialize()

    def _initialize_com_for_thread() -> bool:
        hr = _ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        if hr == _RPC_E_CHANGED_MODE:
            return False
        if hr < 0:
            raise OSError(hr, "CoInitializeEx failed")
        return True

    def _release_com_object(com_object: wintypes.LPVOID) -> None:
        vtable = ctypes.cast(
            com_object,
            ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
        ).contents
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, wintypes.LPVOID)(vtable[2])
        release(com_object)

    def _qimage_from_hbitmap(hbitmap: wintypes.HBITMAP) -> QImage:
        bitmap = _BITMAP()
        if not _gdi32.GetObjectW(
            hbitmap,
            ctypes.sizeof(bitmap),
            ctypes.byref(bitmap),
        ):
            raise OSError(ctypes.get_last_error(), "GetObjectW failed")

        width = int(bitmap.bmWidth)
        height = abs(int(bitmap.bmHeight))
        if width <= 0 or height <= 0:
            return QImage()

        stride = width * 4
        pixel_count = stride * height
        pixels = (ctypes.c_ubyte * pixel_count)()
        bitmap_info = _BITMAPINFO()
        bitmap_info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bitmap_info.bmiHeader.biWidth = width
        bitmap_info.bmiHeader.biHeight = -height
        bitmap_info.bmiHeader.biPlanes = 1
        bitmap_info.bmiHeader.biBitCount = 32
        bitmap_info.bmiHeader.biCompression = _BI_RGB

        hdc = _user32.GetDC(None)
        if not hdc:
            raise OSError(ctypes.get_last_error(), "GetDC failed")
        try:
            lines = _gdi32.GetDIBits(
                hdc,
                hbitmap,
                0,
                height,
                pixels,
                ctypes.byref(bitmap_info),
                _DIB_RGB_COLORS,
            )
        finally:
            _user32.ReleaseDC(None, hdc)
        if lines == 0:
            raise OSError(ctypes.get_last_error(), "GetDIBits failed")

        data = bytes(pixels)
        return QImage(data, width, height, stride, QImage.Format.Format_RGB32).copy()

else:

    def _windows_shell_thumbnail(
        source_path: Path,
        target_size: QSize,
        *,
        cache_only: bool,
    ) -> QImage:
        return QImage()


# Bounded locks shared by the display and analysis workers. A cache miss,
# generation and recovery from an unreadable JPEG are one critical section.
_thumbnail_locks = [threading.RLock() for _ in range(128)]


def thumbnail_lock(path: Path):
    return _thumbnail_locks[hash(path) % len(_thumbnail_locks)]


@timed("thumbnail_read")
def read_thumbnail(path: str) -> QImage:
    return QImage(path)


def load_thumbnail_for_display(
    source_path: Path, cache_dir: Path, width: int, height: int, *, decode: bool,
    decoded: list[QImage] | None = None,
    allow_legacy: bool = True,
) -> tuple[str | None, QImage | None]:
    with thumbnail_lock(source_path):
        return _load_thumbnail(
            source_path, cache_dir, width, height, decode=decode,
            decoded=decoded, allow_legacy=allow_legacy,
        )


def _load_thumbnail(
    source_path: Path,
    cache_dir: Path,
    width: int,
    height: int,
    *,
    decode: bool,
    decoded: list[QImage] | None,
    allow_legacy: bool,
) -> tuple[str | None, QImage | None]:
    """Look up/create the disk thumbnail and optionally decode it in a worker."""
    args = (str(source_path), str(cache_dir), width, height)
    _source, cache_path = create_thumbnail_file_for_cache_dir(*args, decoded=decoded, allow_legacy=allow_legacy)
    if cache_path is None or not decode:
        return cache_path, None
    image = read_thumbnail(cache_path)
    if not image.isNull():
        return cache_path, image

    # Recover from an incomplete/stale file rather than pinning a placeholder.
    try:
        Path(cache_path).unlink(missing_ok=True)
    except OSError:
        return None, None
    _source, cache_path = create_thumbnail_file_for_cache_dir(*args, decoded=decoded, allow_legacy=False)
    if cache_path is not None:
        image = read_thumbnail(cache_path)
        if not image.isNull():
            return cache_path, image
    return None, None


def _complete_jpeg(path: Path) -> bytes | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if data.endswith(b"\xff\xd9") and not QImage.fromData(data, "JPEG").isNull():
        return data
    return None


def mobile_thumbnail(source: Path, cache: Path) -> bytes | None:
    """Share PC cache locks and generation. None requests an in-memory fallback."""
    with thumbnail_lock(source):
        try:
            info = source.stat()
            for size in reversed(THUMBNAIL_SIZES.values()):
                candidate = make_thumbnail_path(cache, source, info, *size)
                if candidate.is_file() and candidate.resolve().is_relative_to(cache.resolve()):
                    data = _complete_jpeg(candidate)
                    if data is not None:
                        return data

            width, height = THUMBNAIL_SIZES["large"]
            target = make_thumbnail_path(cache, source, info, width, height)
            if not target.resolve().is_relative_to(cache.resolve()):
                return None
            # A broken large entry would otherwise count as a cache hit.
            target.unlink(missing_ok=True)
            _, result = create_thumbnail_file(str(source), str(target), width, height)
            if result:
                return _complete_jpeg(target)
        except (OSError, RuntimeError):
            pass
        return None
