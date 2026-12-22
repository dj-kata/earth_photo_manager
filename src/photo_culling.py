from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from threading import Event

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
        results[path] = sample_image(path)
    return results


def similar_neighbors(paths: list[Path], samples: dict[Path, Sample | None]) -> set[Path]:
    matches = set()
    for left, right in zip(paths, paths[1:]):
        a, b = samples.get(left), samples.get(right)
        if a and b:
            sad = sum(abs(x - y) for x, y in zip(a.pixels, b.pixels))
            if sad <= 10 * len(a.pixels):
                matches.update((left, right))
    return matches


def raw_targets(images: list[ImageFile]) -> dict[Path, Path]:
    groups: dict[Path, dict[str, list[Path]]] = {}
    for image in images:
        path = image.path
        if path.suffix.lower() in {".jpg", ".jpeg"} and path.is_file():
            groups.setdefault(path.parent, {}).setdefault(path.stem.casefold(), []).append(path)

    targets = {}
    for folder, stems in groups.items():
        candidates: dict[str, list[Path]] = {}
        for path in folder.rglob("*"):
            stem = path.stem.casefold()
            if (stem in stems and path.suffix.lower() in RAW_EXTENSIONS
                    and not path.is_symlink() and path.is_file()):
                candidates.setdefault(stem, []).append(path)
        for stem, raws in candidates.items():
            if len(raws) == len(stems[stem]) == 1:
                targets[raws[0]] = stems[stem][0]
    return targets
