from __future__ import annotations

from dataclasses import dataclass
import errno
import os
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, QSettings

from src.photo_order import PhotoOrder
from src.app_paths import settings_path, tag_database_path, thumbnail_dir


THUMBNAIL_SIZES = {
    "small": (160, 120),
    "medium": (240, 180),
    "large": (320, 240),
}
THUMBNAIL_GENERATION_VISIBLE = "visible"
THUMBNAIL_GENERATION_FOLDER = "folder"
THUMBNAIL_GENERATION_MODES = {
    THUMBNAIL_GENERATION_VISIBLE,
    THUMBNAIL_GENERATION_FOLDER,
}
FILE_DELETE_MODE_TRASH = "trash"
FILE_DELETE_MODE_PERMANENT = "permanent"
FILE_DELETE_MODES = {
    FILE_DELETE_MODE_TRASH,
    FILE_DELETE_MODE_PERMANENT,
}
TWEET_TEXT_DELIMITER_SPACE = "space"
TWEET_TEXT_DELIMITER_NEWLINE = "newline"
TWEET_TEXT_DELIMITER_CUSTOM = "custom"
TWEET_TEXT_DELIMITER_MODES = {
    TWEET_TEXT_DELIMITER_SPACE,
    TWEET_TEXT_DELIMITER_NEWLINE,
    TWEET_TEXT_DELIMITER_CUSTOM,
}
TWEET_DATE_POSITION_BEFORE = "before"
TWEET_DATE_POSITION_AFTER = "after"
TWEET_DATE_POSITIONS = {
    TWEET_DATE_POSITION_BEFORE,
    TWEET_DATE_POSITION_AFTER,
}
DATE_STAMP_FORMAT_YEAR_DOT = "year_dot"
DATE_STAMP_FORMAT_SHORT_YEAR_DOT = "short_year_dot"
DATE_STAMP_FORMAT_YEAR_SLASH = "year_slash"
DATE_STAMP_FORMAT_SHORT_YEAR_SLASH = "short_year_slash"
DATE_STAMP_FORMAT_YEAR_HYPHEN = "year_hyphen"
DATE_STAMP_FORMAT_SHORT_YEAR_HYPHEN = "short_year_hyphen"
DATE_STAMP_FORMATS = {
    DATE_STAMP_FORMAT_YEAR_DOT,
    DATE_STAMP_FORMAT_SHORT_YEAR_DOT,
    DATE_STAMP_FORMAT_YEAR_SLASH,
    DATE_STAMP_FORMAT_SHORT_YEAR_SLASH,
    DATE_STAMP_FORMAT_YEAR_HYPHEN,
    DATE_STAMP_FORMAT_SHORT_YEAR_HYPHEN,
}
WATERMARK_POSITION_TOP_LEFT = "top_left"
WATERMARK_POSITION_TOP_RIGHT = "top_right"
WATERMARK_POSITION_BOTTOM_LEFT = "bottom_left"
WATERMARK_POSITION_BOTTOM_RIGHT = "bottom_right"
WATERMARK_POSITIONS = {
    WATERMARK_POSITION_TOP_LEFT,
    WATERMARK_POSITION_TOP_RIGHT,
    WATERMARK_POSITION_BOTTOM_LEFT,
    WATERMARK_POSITION_BOTTOM_RIGHT,
}
SLIDESHOW_TRANSITION_FADE = "fade"
SLIDESHOW_TRANSITION_CUT = "cut"
SLIDESHOW_TRANSITION_MODES = {
    SLIDESHOW_TRANSITION_FADE,
    SLIDESHOW_TRANSITION_CUT,
}
PHOTO_EDITORIAL_FONT_SIZE_MIN = 8
PHOTO_EDITORIAL_FONT_SIZE_MAX = 24
PHOTO_EDITORIAL_FONT_SIZE_DEFAULT = 9
MOBILE_DEFAULT_PORT = 48327
MOBILE_PORT_MIN = 1024
MOBILE_PORT_MAX = 65535
MOBILE_EDGES = ("1280", "1920", "3840")
MOBILE_DEFAULT_EDGE = "1920"


@dataclass
class SlideshowSettings:
    interval_seconds: int = 5
    transition_mode: str = SLIDESHOW_TRANSITION_FADE
    loop_enabled: bool = True

    def __post_init__(self) -> None:
        self.interval_seconds = max(0, int(self.interval_seconds))
        if self.transition_mode not in SLIDESHOW_TRANSITION_MODES:
            self.transition_mode = SLIDESHOW_TRANSITION_FADE


@dataclass
class SlideshowNavigationSettings:
    visible: bool = False
    position: QPoint | None = None


@dataclass
class CopyBehaviorSettings:
    mark_posted_on_copy: bool = False
    text_watermark_enabled: bool = False
    text_watermark_text: str = ""
    text_watermark_font: str = ""
    text_watermark_size: int = 32
    text_watermark_color: str = "#ffffff"
    text_watermark_opacity: int = 100
    text_watermark_outline: bool = True
    text_watermark_outline_size: int = 3
    text_watermark_outline_color: str = "#111827"
    text_watermark_position: str = WATERMARK_POSITION_TOP_LEFT
    image_watermark_enabled: bool = False
    image_watermark_path: str = ""
    image_watermark_opacity: int = 60
    image_watermark_position: str = WATERMARK_POSITION_TOP_LEFT
    date_stamp_enabled: bool = False
    date_stamp_format: str = DATE_STAMP_FORMAT_YEAR_DOT
    date_stamp_font: str = ""
    date_stamp_size: int = 32
    date_stamp_color: str = "#f97316"
    date_stamp_opacity: int = 100
    date_stamp_outline: bool = True
    date_stamp_outline_size: int = 3
    date_stamp_outline_color: str = "#111827"
    date_stamp_position: str = WATERMARK_POSITION_TOP_LEFT
    resize_enabled: bool = False
    resize_max_width: int = 1600
    resize_max_height: int = 1600
    auto_tag_ids: list[str] | None = None

    def __post_init__(self) -> None:
        if self.auto_tag_ids is None:
            self.auto_tag_ids = []
        if self.date_stamp_format not in DATE_STAMP_FORMATS:
            self.date_stamp_format = DATE_STAMP_FORMAT_YEAR_DOT
        if self.text_watermark_position not in WATERMARK_POSITIONS:
            self.text_watermark_position = WATERMARK_POSITION_TOP_LEFT
        if self.image_watermark_position not in WATERMARK_POSITIONS:
            self.image_watermark_position = WATERMARK_POSITION_TOP_LEFT
        if self.date_stamp_position not in WATERMARK_POSITIONS:
            self.date_stamp_position = WATERMARK_POSITION_TOP_LEFT


@dataclass
class TweetTextSettings:
    category_ids: list[str] | None = None
    delimiter_mode: str = TWEET_TEXT_DELIMITER_SPACE
    custom_delimiter: str = ""
    date_enabled: bool = False
    date_position: str = TWEET_DATE_POSITION_BEFORE
    date_format: str = DATE_STAMP_FORMAT_YEAR_DOT

    def __post_init__(self) -> None:
        if self.category_ids is None:
            self.category_ids = []
        if self.delimiter_mode not in TWEET_TEXT_DELIMITER_MODES:
            self.delimiter_mode = TWEET_TEXT_DELIMITER_SPACE
        if self.date_position not in TWEET_DATE_POSITIONS:
            self.date_position = TWEET_DATE_POSITION_BEFORE
        if self.date_format not in DATE_STAMP_FORMATS:
            self.date_format = DATE_STAMP_FORMAT_YEAR_DOT

    def delimiter(self) -> str:
        if self.delimiter_mode == TWEET_TEXT_DELIMITER_NEWLINE:
            return "\n"
        if self.delimiter_mode == TWEET_TEXT_DELIMITER_CUSTOM:
            return self.custom_delimiter
        return " "


@dataclass(frozen=True)
class ImageEditorSettings:
    shape: str = "rectangle"
    blur: int = 10
    mosaic: int = 16


class AppSettings:
    def __init__(self) -> None:
        self._settings = QSettings(
            str(settings_path()),
            QSettings.Format.IniFormat,
        )

    def mobile_options(self) -> tuple[int, str]:
        raw = self._settings.value("mobile/port", MOBILE_DEFAULT_PORT)
        # QSettings may return either an int or its INI string representation.
        # Do not let QSpinBox silently clamp invalid values.
        port = MOBILE_DEFAULT_PORT
        if type(raw) is int or isinstance(raw, str) and raw.isascii() and raw.isdecimal():
            try:
                parsed = int(raw)
                if MOBILE_PORT_MIN <= parsed <= MOBILE_PORT_MAX:
                    port = parsed
            except ValueError:
                pass
        edge = self._settings.value("mobile/edge", MOBILE_DEFAULT_EDGE, str)
        return port, edge if edge in MOBILE_EDGES else MOBILE_DEFAULT_EDGE

    def set_mobile_options(self, port: int, edge: str) -> None:
        self._settings.setValue("mobile/port", port)
        self._settings.setValue("mobile/edge", edge)

    def mobile_permissions(self) -> tuple[bool, bool]:
        def enabled(key):
            value = self._settings.value(key, False)
            # Invalid values must never grant permission. INI stores booleans
            # as strings across process restarts.
            return value is True or type(value) is int and value == 1 or (
                isinstance(value, str) and value.lower() in ("true", "1")
            )
        return enabled("mobile/tags"), enabled("mobile/statuses")

    def mobile_target(self) -> tuple[str, str] | None:
        if not (self._settings.contains("mobile/nic") or self._settings.contains("mobile/ipv4")):
            return None
        # Even malformed/partial saved history is not a first-time setup.
        return (self._settings.value("mobile/nic", "", str),
                self._settings.value("mobile/ipv4", "", str))

    def set_mobile_share_options(self, port: int, edge: str, nic: str, ipv4: str,
                                 tags: bool, statuses: bool) -> bool:
        # QSettings remembers the first error for the lifetime of an instance.
        # Use a fresh writer for this operation (the same INI/cache), not a
        # replacement for the application's settings object. Pending unrelated
        # keys are retained by QSettings' normal atomic INI sync.
        writer = QSettings(self._settings.fileName(), self._settings.format())
        writer.setValue("mobile/port", port)
        writer.setValue("mobile/edge", edge)
        writer.setValue("mobile/nic", nic)
        writer.setValue("mobile/ipv4", ipv4)
        writer.setValue("mobile/tags", tags)
        writer.setValue("mobile/statuses", statuses)
        writer.sync()
        return writer.status() == QSettings.Status.NoError

    def root_folders(self) -> list[Path]:
        values = self._settings.value("root_folders", [], list)
        if isinstance(values, str):
            values = [values]
        return [Path(value) for value in values if value and Path(value).exists()]

    def set_root_folders(self, folders: list[Path]) -> None:
        unique: list[str] = []
        seen: set[str] = set()
        for folder in folders:
            normalized = str(folder.expanduser().resolve())
            if normalized not in seen:
                seen.add(normalized)
                unique.append(normalized)
        self._settings.setValue("root_folders", unique)

    def pending_thumbnail_paths(self) -> list[Path]:
        values = self._settings.value("pending_thumbnail_paths", [], list)
        if isinstance(values, str):
            values = [values]
        return [Path(value) for value in values if value]

    def set_pending_thumbnail_paths(self, paths: list[Path]) -> None:
        unique: list[str] = []
        seen: set[str] = set()
        for path in paths:
            normalized = str(path)
            if normalized not in seen:
                seen.add(normalized)
                unique.append(normalized)
        self._settings.setValue("pending_thumbnail_paths", unique)

    def selected_folder_path(self) -> Path | None:
        value = self._settings.value("selected_folder_path", "", str)
        path = Path(value) if value else None
        return path if path is not None and path.exists() and path.is_dir() else None

    def set_selected_folder_path(self, path: Path | None) -> None:
        self._settings.setValue("selected_folder_path", str(path) if path else "")

    def selected_image_path(self) -> Path | None:
        value = self._settings.value("selected_image_path", "", str)
        path = Path(value) if value else None
        return path if path is not None and path.exists() and path.is_file() else None

    def set_selected_image_path(self, path: Path | None) -> None:
        self._settings.setValue("selected_image_path", str(path) if path else "")

    def window_geometry(self) -> QByteArray | None:
        value = self._settings.value("window_geometry", QByteArray())
        return value if isinstance(value, QByteArray) and not value.isEmpty() else None

    def set_window_geometry(self, geometry: QByteArray) -> None:
        self._settings.setValue("window_geometry", geometry)

    def main_splitter_state(self) -> QByteArray | None:
        value = self._settings.value("main_splitter_state", QByteArray())
        return value if isinstance(value, QByteArray) and not value.isEmpty() else None

    def set_main_splitter_state(self, state: QByteArray) -> None:
        self._settings.setValue("main_splitter_state", state)

    def center_splitter_state(self) -> QByteArray | None:
        value = self._settings.value("center_splitter_state", QByteArray())
        return value if isinstance(value, QByteArray) and not value.isEmpty() else None

    def set_center_splitter_state(self, state: QByteArray) -> None:
        self._settings.setValue("center_splitter_state", state)

    def photo_order(self) -> PhotoOrder:
        value = self._settings.value("photo_order", PhotoOrder.OLDEST.value, str)
        try:
            return PhotoOrder(value)
        except ValueError:
            return PhotoOrder.OLDEST

    def set_photo_order(self, order: PhotoOrder) -> None:
        self._settings.setValue("photo_order", order.value)

    def thumbnail_cache_dir(self) -> Path:
        value = self._settings.value("thumbnail_cache_dir", "", str)
        path = Path(value) if value else None
        return path if path is not None and path.is_absolute() else thumbnail_dir()

    def thumbnail_cache_history(self) -> tuple[Path, ...]:
        # Already normalized at commit time. Do not probe disconnected disks.
        values = self._settings.value("thumbnail_cache_history", [])
        if isinstance(values, str):
            values = [values]
        return tuple(Path(value) for value in values if value and Path(value).is_absolute())

    def set_thumbnail_cache_dir(self, path: Path) -> None:
        # Commit both keys in the same atomic INI sync, before deleting old copies.
        # Include the previous location even on the first switch after an upgrade.
        key = "thumbnail_cache_dir"
        history_key = "thumbnail_cache_history"
        previous = {name: self._settings.value(name) for name in (key, history_key)}
        default = thumbnail_dir()
        history = set(self.thumbnail_cache_history())
        for location in (self.thumbnail_cache_dir(), path):
            if location != default:
                history.add(location.resolve())
        self._settings.setValue(history_key, sorted(map(str, history)))
        if path == default:
            self._settings.remove(key)
        else:
            self._settings.setValue(key, str(path))
        self._settings.sync()
        if self._settings.status() != QSettings.Status.NoError:
            for name, value in previous.items():
                if value is None:
                    self._settings.remove(name)
                else:
                    self._settings.setValue(name, value)
            self._settings.sync()
            raise OSError(errno.EACCES, os.strerror(errno.EACCES), self._settings.fileName())

    def thumbnail_size(self) -> str:
        value = self._settings.value("thumbnail_size", "small", str)
        return value if value in THUMBNAIL_SIZES else "small"

    def set_thumbnail_size(self, size: str) -> None:
        self._settings.setValue(
            "thumbnail_size", size if size in THUMBNAIL_SIZES else "small"
        )

    def thumbnail_generation_mode(self) -> str:
        value = self._settings.value(
            "thumbnail_generation_mode",
            THUMBNAIL_GENERATION_VISIBLE,
            str,
        )
        return (
            value
            if value in THUMBNAIL_GENERATION_MODES
            else THUMBNAIL_GENERATION_VISIBLE
        )

    def set_thumbnail_generation_mode(self, mode: str) -> None:
        value = (
            mode if mode in THUMBNAIL_GENERATION_MODES else THUMBNAIL_GENERATION_VISIBLE
        )
        self._settings.setValue("thumbnail_generation_mode", value)

    def file_delete_mode(self) -> str:
        value = self._settings.value(
            "file_delete_mode",
            FILE_DELETE_MODE_TRASH,
            str,
        )
        return value if value in FILE_DELETE_MODES else FILE_DELETE_MODE_TRASH

    def set_file_delete_mode(self, mode: str) -> None:
        value = mode if mode in FILE_DELETE_MODES else FILE_DELETE_MODE_TRASH
        self._settings.setValue("file_delete_mode", value)

    def confirm_file_delete(self) -> bool:
        return self._setting_bool("confirm_file_delete", True)

    def set_confirm_file_delete(self, confirm: bool) -> None:
        self._settings.setValue("confirm_file_delete", confirm)

    def delete_raw_files_with_images(self) -> bool:
        return self._setting_bool("delete_raw_files_with_images", False)

    def set_delete_raw_files_with_images(self, delete_raw_files: bool) -> None:
        self._settings.setValue("delete_raw_files_with_images", delete_raw_files)

    def related_tag_source_category_ids(self) -> list[str] | None:
        if not self._settings.contains("related_tag_source_category_ids"):
            return None
        values = self._settings.value("related_tag_source_category_ids", [], list)
        if isinstance(values, str):
            values = [values]
        return [str(value) for value in values if value]

    def set_related_tag_source_category_ids(self, category_ids: list[str]) -> None:
        unique: list[str] = []
        seen: set[str] = set()
        for category_id in category_ids:
            if category_id in seen:
                continue
            seen.add(category_id)
            unique.append(category_id)
        self._settings.setValue("related_tag_source_category_ids", unique)

    def folder_list_tag_category_ids(self) -> list[str]:
        values = self._settings.value("folder_list_tag_category_ids", [], list)
        if isinstance(values, str):
            values = [values]
        return [str(value) for value in values if value]

    def set_folder_list_tag_category_ids(self, category_ids: list[str]) -> None:
        unique: list[str] = []
        seen: set[str] = set()
        for category_id in category_ids:
            if category_id in seen:
                continue
            seen.add(category_id)
            unique.append(category_id)
        self._settings.setValue("folder_list_tag_category_ids", unique)

    def slideshow_settings(self) -> SlideshowSettings:
        values = self._settings
        return SlideshowSettings(
            interval_seconds=self._setting_int("slideshow/interval_seconds", 5),
            transition_mode=values.value(
                "slideshow/transition_mode",
                SLIDESHOW_TRANSITION_FADE,
                str,
            ),
            loop_enabled=self._setting_bool("slideshow/loop_enabled", True),
        )

    def set_slideshow_settings(self, settings: SlideshowSettings) -> None:
        self._settings.setValue(
            "slideshow/interval_seconds",
            max(0, int(settings.interval_seconds)),
        )
        transition_mode = (
            settings.transition_mode
            if settings.transition_mode in SLIDESHOW_TRANSITION_MODES
            else SLIDESHOW_TRANSITION_FADE
        )
        self._settings.setValue("slideshow/transition_mode", transition_mode)
        self._settings.setValue("slideshow/loop_enabled", settings.loop_enabled)

    def image_editor_settings(self) -> ImageEditorSettings:
        defaults = ImageEditorSettings()
        return ImageEditorSettings(
            shape=str(self._settings.value("image_editor/shape", defaults.shape)),
            blur=max(1, min(300, self._setting_int("image_editor/blur", defaults.blur))),
            mosaic=max(2, min(200, self._setting_int("image_editor/mosaic", defaults.mosaic))),
        )

    def set_image_editor_shape(self, shape: str) -> None:
        self._settings.setValue("image_editor/shape", shape)

    def set_image_editor_blur(self, amount: int) -> None:
        self._settings.setValue("image_editor/blur", amount)

    def set_image_editor_mosaic(self, amount: int) -> None:
        self._settings.setValue("image_editor/mosaic", amount)

    def photo_editorial_font_size(self) -> int:
        return max(
            PHOTO_EDITORIAL_FONT_SIZE_MIN,
            min(
                PHOTO_EDITORIAL_FONT_SIZE_MAX,
                self._setting_int(
                    "photo_editorial/editor_font_size",
                    PHOTO_EDITORIAL_FONT_SIZE_DEFAULT,
                ),
            ),
        )

    def set_photo_editorial_font_size(self, point_size: int) -> None:
        self._settings.setValue(
            "photo_editorial/editor_font_size",
            max(
                PHOTO_EDITORIAL_FONT_SIZE_MIN,
                min(PHOTO_EDITORIAL_FONT_SIZE_MAX, int(point_size)),
            ),
        )

    def slideshow_navigation_settings(self) -> SlideshowNavigationSettings:
        if self._settings.contains("slideshow/navigation_position"):
            value = self._settings.value("slideshow/navigation_position", QPoint())
            position = value if isinstance(value, QPoint) else None
        else:
            position = None
        return SlideshowNavigationSettings(
            visible=self._setting_bool("slideshow/navigation_visible", False),
            position=position,
        )

    def set_slideshow_navigation_settings(
        self,
        settings: SlideshowNavigationSettings,
    ) -> None:
        self._settings.setValue("slideshow/navigation_visible", settings.visible)
        if settings.position is not None:
            self._settings.setValue("slideshow/navigation_position", settings.position)

    def copy_behavior(self) -> CopyBehaviorSettings:
        values = self._settings
        auto_tag_ids = values.value("copy_behavior/auto_tag_ids", [], list)
        if isinstance(auto_tag_ids, str):
            auto_tag_ids = [auto_tag_ids]
        return CopyBehaviorSettings(
            mark_posted_on_copy=self._setting_bool(
                "copy_behavior/mark_posted_on_copy",
                False,
            ),
            text_watermark_enabled=self._setting_bool(
                "copy_behavior/text_watermark_enabled",
                False,
            ),
            text_watermark_text=values.value(
                "copy_behavior/text_watermark_text",
                "",
                str,
            ),
            text_watermark_font=values.value(
                "copy_behavior/text_watermark_font",
                "",
                str,
            ),
            text_watermark_size=self._setting_int(
                "copy_behavior/text_watermark_size",
                32,
            ),
            text_watermark_color=values.value(
                "copy_behavior/text_watermark_color",
                "#ffffff",
                str,
            ),
            text_watermark_opacity=self._setting_int(
                "copy_behavior/text_watermark_opacity",
                100,
            ),
            text_watermark_outline=self._setting_bool(
                "copy_behavior/text_watermark_outline",
                True,
            ),
            text_watermark_outline_size=self._setting_int(
                "copy_behavior/text_watermark_outline_size",
                3,
            ),
            text_watermark_outline_color=values.value(
                "copy_behavior/text_watermark_outline_color",
                "#111827",
                str,
            ),
            text_watermark_position=values.value(
                "copy_behavior/text_watermark_position",
                WATERMARK_POSITION_TOP_LEFT,
                str,
            ),
            image_watermark_enabled=self._setting_bool(
                "copy_behavior/image_watermark_enabled",
                False,
            ),
            image_watermark_path=values.value(
                "copy_behavior/image_watermark_path",
                "",
                str,
            ),
            image_watermark_opacity=self._setting_int(
                "copy_behavior/image_watermark_opacity",
                60,
            ),
            image_watermark_position=values.value(
                "copy_behavior/image_watermark_position",
                WATERMARK_POSITION_TOP_LEFT,
                str,
            ),
            date_stamp_enabled=self._setting_bool(
                "copy_behavior/date_stamp_enabled",
                False,
            ),
            date_stamp_format=values.value(
                "copy_behavior/date_stamp_format",
                DATE_STAMP_FORMAT_YEAR_DOT,
                str,
            ),
            date_stamp_font=values.value(
                "copy_behavior/date_stamp_font",
                "",
                str,
            ),
            date_stamp_size=self._setting_int("copy_behavior/date_stamp_size", 32),
            date_stamp_color=values.value(
                "copy_behavior/date_stamp_color",
                "#f97316",
                str,
            ),
            date_stamp_opacity=self._setting_int(
                "copy_behavior/date_stamp_opacity",
                100,
            ),
            date_stamp_outline=self._setting_bool(
                "copy_behavior/date_stamp_outline",
                True,
            ),
            date_stamp_outline_size=self._setting_int(
                "copy_behavior/date_stamp_outline_size",
                3,
            ),
            date_stamp_outline_color=values.value(
                "copy_behavior/date_stamp_outline_color",
                "#111827",
                str,
            ),
            date_stamp_position=values.value(
                "copy_behavior/date_stamp_position",
                WATERMARK_POSITION_TOP_LEFT,
                str,
            ),
            resize_enabled=self._setting_bool("copy_behavior/resize_enabled", False),
            resize_max_width=self._setting_int("copy_behavior/resize_max_width", 1600),
            resize_max_height=self._setting_int("copy_behavior/resize_max_height", 1600),
            auto_tag_ids=[str(value) for value in auto_tag_ids if value],
        )

    def set_copy_behavior(self, behavior: CopyBehaviorSettings) -> None:
        values = self._settings
        values.setValue(
            "copy_behavior/mark_posted_on_copy",
            behavior.mark_posted_on_copy,
        )
        values.setValue(
            "copy_behavior/text_watermark_enabled",
            behavior.text_watermark_enabled,
        )
        values.setValue("copy_behavior/text_watermark_text", behavior.text_watermark_text)
        values.setValue("copy_behavior/text_watermark_font", behavior.text_watermark_font)
        values.setValue("copy_behavior/text_watermark_size", behavior.text_watermark_size)
        values.setValue("copy_behavior/text_watermark_color", behavior.text_watermark_color)
        values.setValue(
            "copy_behavior/text_watermark_opacity",
            behavior.text_watermark_opacity,
        )
        values.setValue(
            "copy_behavior/text_watermark_outline",
            behavior.text_watermark_outline,
        )
        values.setValue(
            "copy_behavior/text_watermark_outline_size",
            behavior.text_watermark_outline_size,
        )
        values.setValue(
            "copy_behavior/text_watermark_outline_color",
            behavior.text_watermark_outline_color,
        )
        values.setValue(
            "copy_behavior/text_watermark_position",
            behavior.text_watermark_position,
        )
        values.setValue(
            "copy_behavior/image_watermark_enabled",
            behavior.image_watermark_enabled,
        )
        values.setValue("copy_behavior/image_watermark_path", behavior.image_watermark_path)
        values.setValue(
            "copy_behavior/image_watermark_opacity",
            behavior.image_watermark_opacity,
        )
        values.setValue(
            "copy_behavior/image_watermark_position",
            behavior.image_watermark_position,
        )
        values.setValue(
            "copy_behavior/date_stamp_enabled",
            behavior.date_stamp_enabled,
        )
        values.setValue("copy_behavior/date_stamp_format", behavior.date_stamp_format)
        values.setValue("copy_behavior/date_stamp_font", behavior.date_stamp_font)
        values.setValue("copy_behavior/date_stamp_size", behavior.date_stamp_size)
        values.setValue("copy_behavior/date_stamp_color", behavior.date_stamp_color)
        values.setValue(
            "copy_behavior/date_stamp_opacity",
            behavior.date_stamp_opacity,
        )
        values.setValue(
            "copy_behavior/date_stamp_outline",
            behavior.date_stamp_outline,
        )
        values.setValue(
            "copy_behavior/date_stamp_outline_size",
            behavior.date_stamp_outline_size,
        )
        values.setValue(
            "copy_behavior/date_stamp_outline_color",
            behavior.date_stamp_outline_color,
        )
        values.setValue("copy_behavior/date_stamp_position", behavior.date_stamp_position)
        values.setValue("copy_behavior/resize_enabled", behavior.resize_enabled)
        values.setValue("copy_behavior/resize_max_width", behavior.resize_max_width)
        values.setValue("copy_behavior/resize_max_height", behavior.resize_max_height)
        values.setValue("copy_behavior/auto_tag_ids", behavior.auto_tag_ids or [])

    def tweet_text_settings(self) -> TweetTextSettings:
        values = self._settings
        category_ids = values.value("tweet_text/category_ids", [], list)
        if isinstance(category_ids, str):
            category_ids = [category_ids]
        delimiter_mode = values.value(
            "tweet_text/delimiter_mode",
            TWEET_TEXT_DELIMITER_SPACE,
            str,
        )
        return TweetTextSettings(
            category_ids=[str(value) for value in category_ids if value],
            delimiter_mode=(
                delimiter_mode
                if delimiter_mode in TWEET_TEXT_DELIMITER_MODES
                else TWEET_TEXT_DELIMITER_SPACE
            ),
            custom_delimiter=values.value("tweet_text/custom_delimiter", "", str),
            date_enabled=self._setting_bool("tweet_text/date_enabled", False),
            date_position=values.value(
                "tweet_text/date_position",
                TWEET_DATE_POSITION_BEFORE,
                str,
            ),
            date_format=values.value(
                "tweet_text/date_format",
                DATE_STAMP_FORMAT_YEAR_DOT,
                str,
            ),
        )

    def has_tweet_text_category_settings(self) -> bool:
        return self._settings.contains("tweet_text/category_ids")

    def set_tweet_text_settings(self, settings: TweetTextSettings) -> None:
        self._settings.setValue("tweet_text/category_ids", settings.category_ids or [])
        self._settings.setValue("tweet_text/delimiter_mode", settings.delimiter_mode)
        self._settings.setValue(
            "tweet_text/custom_delimiter",
            settings.custom_delimiter,
        )
        self._settings.setValue("tweet_text/date_enabled", settings.date_enabled)
        self._settings.setValue("tweet_text/date_position", settings.date_position)
        self._settings.setValue("tweet_text/date_format", settings.date_format)

    def language(self) -> str:
        value = self._settings.value("language", "en", str)
        return value if value in {"en", "ja"} else "en"

    def set_language(self, language: str) -> None:
        self._settings.setValue("language", language if language in {"en", "ja"} else "en")

    def qsettings(self) -> QSettings:
        return self._settings

    def tag_database_path(self) -> Path:
        return tag_database_path()

    def _setting_bool(self, key: str, default: bool) -> bool:
        value = self._settings.value(key, default)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in {"1", "true", "yes"}
        return bool(value)

    def _setting_int(self, key: str, default: int) -> int:
        value = self._settings.value(key, default)
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
