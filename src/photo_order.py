from __future__ import annotations

from enum import StrEnum
import os
from pathlib import Path

from PySide6.QtCore import QFileInfo


class PhotoOrder(StrEnum):
    OLDEST = "created_asc"
    NEWEST = "created_desc"
    NAME_ASC = "name_asc"
    NAME_DESC = "name_desc"

    @property
    def by_date(self) -> bool:
        return self in (PhotoOrder.OLDEST, PhotoOrder.NEWEST)


def creation_ns(path: Path, stat: os.stat_result | None = None) -> int | None:
    if stat is not None:
        birth = getattr(stat, "st_birthtime_ns", None)
        if birth is not None:
            return birth
        # Python 3.11 on Windows exposes creation time through st_ctime.
        if os.name == "nt":
            return stat.st_ctime_ns
    birth_time = QFileInfo(str(path)).birthTime()
    return birth_time.toMSecsSinceEpoch() * 1_000_000 if birth_time.isValid() else None


def ordered_paths(files: dict[Path, int | None], order: PhotoOrder) -> list[Path]:
    def key(path: Path) -> tuple[bool, int, str, str]:
        created = files[path] if order.by_date else None
        timestamp = created if created is not None else 0
        if order == PhotoOrder.NEWEST:
            timestamp = -timestamp
        # Unknown dates stay last in both directions. Break ties by name and path.
        return created is None, timestamp, path.name.casefold(), str(path)

    return sorted(files, key=key, reverse=order == PhotoOrder.NAME_DESC)
