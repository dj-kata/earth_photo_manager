"""
cx_Freeze build settings for Earth Photo Manager.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from cx_Freeze import Executable, setup
from cx_Freeze.command.build_exe import build_exe as cx_build_exe


PROJECT_NAME = "earth_photo_manager"
ENTRY_POINT = "earth_photo_manager.pyw"
EXE_NAME = "earth_photo_manager.exe" if sys.platform == "win32" else "earth_photo_manager"
BUILD_DIR = PROJECT_NAME
FREEZE_BUILD_DIR = f"build/{PROJECT_NAME}_freeze"
ICON_FILE = Path("resources/icon.ico")


def add_if_exists(include_files: list[tuple[str, str]], src: str, dst: str) -> None:
    path = Path(src)
    if path.exists():
        include_files.append((str(path), dst))


include_files: list[tuple[str, str]] = []

# POSIX relies on cx_Freeze's Qt hook to preserve the native plugin layout.
if sys.platform == "win32":
    try:
        import PySide6

        pyside6_path = Path(PySide6.__file__).parent
        add_if_exists(include_files, str(pyside6_path / "plugins"), "lib/PySide6/plugins")
        add_if_exists(
            include_files,
            str(pyside6_path / "translations"),
            "lib/PySide6/translations",
        )

        qt_conf = Path("build/qt.conf")
        qt_conf.parent.mkdir(parents=True, exist_ok=True)
        qt_conf.write_text(
            "[Paths]\nPrefix = .\nBinaries = .\nPlugins = lib/PySide6/plugins\n",
            encoding="utf-8",
        )
        include_files.append((str(qt_conf), "qt.conf"))
    except ImportError:
        print("Warning: PySide6 not found. Build may not work correctly.")


add_if_exists(include_files, "LICENSE", "LICENSE")
add_if_exists(include_files, "README.md", "README.md")
add_if_exists(include_files, "version.txt", "version.txt")
add_if_exists(include_files, "resources", "resources")


build_exe_options = {
    "packages": [
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtNetwork",
        "segno",
        "PySide6.QtWidgets",
        "numpy",
        "rawpy",
        "src",
    ],
    "includes": [
        "concurrent.futures.process",
        "multiprocessing",
        "src.app",
        "src.app_paths",
        "src.image_scanner",
        "src.image_metadata",
        "src.main_window",
        "src.models",
        "src.preview_window",
        "src.photo_editorial_model",
        "src.photo_editorial_layout",
        "src.photo_editorial_crop_dialog",
        "src.photo_editorial_renderer",
        "src.photo_editorial_window",
        "src.raw_development_window",
        "src.settings",
        "src.thumbnail_cache",
        "src.update",
    ],
    "excludes": [
        "matplotlib",
        "pandas",
        "pip",
        "setuptools",
        "test",
        "unittest",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtOpenGL",
        "PySide6.QtPrintSupport",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
    ],
    "include_files": include_files,
    "include_msvcr": sys.platform == "win32",
    "zip_include_packages": [],
    "zip_exclude_packages": ["PySide6"],
    "optimize": 2,
    "build_exe": FREEZE_BUILD_DIR,
}


base = "gui" if sys.platform == "win32" else None


class build_exe(cx_build_exe):
    """Build in a clean staging directory, then copy into earth_photo_manager/."""

    def run(self) -> None:
        super().run()
        src = Path(FREEZE_BUILD_DIR)
        dst = Path(BUILD_DIR)
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, dirs_exist_ok=True)
        shutil.rmtree(dst / "data", ignore_errors=True)
        shutil.rmtree(dst / "sample", ignore_errors=True)


# cx_Freeze accepts the .pyw suffix on Windows only.
entry_script = Path(ENTRY_POINT)
if sys.platform != "win32":
    entry_script = Path("build") / entry_script.with_suffix(".py").name
    entry_script.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ENTRY_POINT, entry_script)

executables = [
    Executable(
        script=str(entry_script),
        base=base,
        target_name=EXE_NAME,
        icon=str(ICON_FILE) if ICON_FILE.exists() else None,
        shortcut_name="Earth Photo Manager",
        shortcut_dir="DesktopFolder",
    )
]


setup(
    name=PROJECT_NAME,
    version="0.1.0",
    description="Photo manager for browsing image folders",
    options={"build_exe": build_exe_options},
    executables=executables,
    cmdclass={"build_exe": build_exe},
)
