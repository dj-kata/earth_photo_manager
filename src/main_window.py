from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, wait
from datetime import datetime
import logging
import math
import os
from stat import S_ISREG
from pathlib import Path
from queue import Empty
from time import monotonic
from threading import Event
from typing import Callable

from PySide6.QtCore import (
    QFile,
    QItemSelectionModel,
    QPoint,
    QRect,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QUrlQuery,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QImageReader,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QProgressBar,
    QFileDialog,
    QFormLayout,
    QFontComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QStyledItemDelegate,
    QSplitter,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QSizePolicy,
)

from src.analysis_cache import AnalysisJob, forget_samples
from src.analysis_profile import profile_filter, start_profile, timed
from src.flow_layout import FlowLayout
from src.photo_culling import RawBatch, RawTarget, Sample, raw_targets, similar_neighbors
from src.models import (
    IMAGE_EXTENSIONS,
    RAW_EXTENSIONS,
    ImageFile,
    find_raw_file_for_image,
)
from src.image_metadata import read_image_metadata
from src.image_editor_window import ImageEditorWindow
from src.preview_window import ImagePreviewLabel, PreviewWindow
from src.photo_editorial_model import MIN_EDITORIAL_PHOTOS
from src.photo_editorial_window import PhotoEditorialWindow
from src.raw_development_window import RawDevelopmentWindow
from src.mobile_dialog import MobileDialog
from src.app_paths import internal_directories, is_internal, thumbnail_dir
from src.photo_order import PhotoOrder, creation_ns, ordered_paths
from src.settings import (
    AppSettings,
    CopyBehaviorSettings,
    DATE_STAMP_FORMAT_SHORT_YEAR_DOT,
    DATE_STAMP_FORMAT_SHORT_YEAR_HYPHEN,
    DATE_STAMP_FORMAT_SHORT_YEAR_SLASH,
    DATE_STAMP_FORMAT_YEAR_DOT,
    DATE_STAMP_FORMAT_YEAR_HYPHEN,
    DATE_STAMP_FORMAT_YEAR_SLASH,
    FILE_DELETE_MODE_PERMANENT,
    FILE_DELETE_MODE_TRASH,
    PHOTO_EDITORIAL_FONT_SIZE_MAX,
    PHOTO_EDITORIAL_FONT_SIZE_MIN,
    SLIDESHOW_TRANSITION_CUT,
    SLIDESHOW_TRANSITION_FADE,
    SlideshowSettings,
    THUMBNAIL_GENERATION_FOLDER,
    THUMBNAIL_GENERATION_VISIBLE,
    THUMBNAIL_SIZES,
    TWEET_TEXT_DELIMITER_CUSTOM,
    TWEET_TEXT_DELIMITER_NEWLINE,
    TWEET_TEXT_DELIMITER_SPACE,
    TWEET_DATE_POSITION_AFTER,
    TWEET_DATE_POSITION_BEFORE,
    TweetTextSettings,
    WATERMARK_POSITION_BOTTOM_LEFT,
    WATERMARK_POSITION_BOTTOM_RIGHT,
    WATERMARK_POSITION_TOP_LEFT,
    WATERMARK_POSITION_TOP_RIGHT,
)
from src.slideshow_window import SlideshowWindow
from src.tag_dialogs import TagManagerDialog
from src.tag_store import (
    ImageStatus,
    Tag,
    TagCategory,
    TagStore,
    append_image_tags_to_database,
)
from src.thumbnail_cache import ThumbnailCache, load_thumbnail_for_display
from src.thumbnail_storage import CUSTOM_CACHE_FOLDER, relocate_thumbnail_cache


def _thumbnail_worker_count() -> int:
    configured = os.environ.get("EPM_THUMBNAIL_WORKERS", "").strip()
    if configured:
        try:
            return max(1, int(configured))
        except ValueError:
            pass

    cpu_count = os.cpu_count() or 2
    return max(2, min(4, cpu_count - 2))


def _thumbnail_prefetch_radius() -> int:
    configured = os.environ.get("EPM_THUMBNAIL_PREFETCH_RADIUS", "").strip()
    if configured:
        try:
            return max(0, int(configured))
        except ValueError:
            pass
    return 80


THUMBNAIL_WORKER_COUNT = _thumbnail_worker_count()
THUMBNAIL_PREFETCH_RADIUS = _thumbnail_prefetch_radius()
THUMBNAIL_VIEWPORT_INTERVAL_MS = 32
THUMBNAIL_SCROLL_IDLE_MS = 100
THUMBNAIL_ICON_BATCH_MS = 8
THUMBNAIL_QUEUE_SAVE_MS = 500
THUMBNAIL_DECODED_CACHE_LIMIT = 256
THUMBNAIL_ICON_CACHE_LIMIT = 512
STATUS_BAR_VERTICAL_PADDING = 6
TAG_BADGE_MARGIN = 5
TAG_BADGE_WIDTH = 28
TAG_BADGE_HEIGHT = 16
TAG_BADGE_GAP = 3
FOLDER_TAG_COLUMN_WIDTH = 104
FAVORITE_BORDER_COLOR = "#facc15"
FAVORITE_BORDER_WIDTH = 6
POSTED_LABEL_TEXT = "posted"
POSTED_LABEL_HEIGHT = 18
STATUS_FILTER_FAVORITE = "favorite"
STATUS_FILTER_POSTED = "posted"
DATE_STAMP_FORMAT_CHOICES = (
    (DATE_STAMP_FORMAT_YEAR_DOT, "2026.1.18"),
    (DATE_STAMP_FORMAT_SHORT_YEAR_DOT, "26.1.18"),
    (DATE_STAMP_FORMAT_YEAR_SLASH, "2026/1/18"),
    (DATE_STAMP_FORMAT_SHORT_YEAR_SLASH, "26/1/18"),
    (DATE_STAMP_FORMAT_YEAR_HYPHEN, "2026-1-18"),
    (DATE_STAMP_FORMAT_SHORT_YEAR_HYPHEN, "26-1-18"),
)
WATERMARK_MARGIN = 24
WATERMARK_STACK_GAP = 8


TRANSLATIONS = {
    "en": {
        "app_title": "Earth Photo Manager",
        "file": "File",
        "view": "View",
        "tag": "Tag",
        "language": "Language",
        "help": "Help",
        "mobile": "Mobile gallery",
        "mobile_active": "● Mobile sharing active",
        "settings": "Settings",
        "exit": "Exit",
        "preview_window": "Preview Window",
        "start_slideshow": "Start Slideshow",
        "exit_slideshow": "Exit Slideshow",
        "show_slideshow_navigation": "Show Navigation Panel",
        "slideshow_navigation_title": "Navigation",
        "previous_photo": "Previous",
        "next_photo": "Next",
        "close_panel": "Close Panel",
        "japanese": "Japanese",
        "english": "English",
        "manage_tags": "Manage Tags...",
        "copy_image": "Copy Image",
        "copy_tweet_text": "Copy Tweet Text",
        "open_tweet": "Open Tweet Composer",
        "develop_raw": "Develop RAW",
        "edit_image": "Edit Image...",
        "image_editor_window_title": "Image Editor - {name}",
        "image_editor_load_failed": "Could not load image: {error}",
        "image_editor_selection": "Selection",
        "image_editor_tool": "Shape",
        "image_editor_crop_bounds": "Crop to Bounding Rectangle",
        "image_editor_tool_rectangle": "Rectangle",
        "image_editor_tool_ellipse": "Ellipse",
        "image_editor_tool_freehand": "Freehand loop",
        "image_editor_aspect": "Aspect ratio",
        "image_editor_aspect_free": "Free",
        "image_editor_apply_crop": "Crop to Selection",
        "image_editor_crop_enabled": "Crop output to the yellow frame",
        "image_editor_clear_selection": "Clear Selection",
        "image_editor_effects": "Selection Actions",
        "image_editor_blur_strength": "Gaussian blur",
        "image_editor_apply_blur": "Apply Blur",
        "image_editor_mosaic_size": "Mosaic block",
        "image_editor_apply_mosaic": "Apply Mosaic",
        "image_editor_cancel_preview": "Cancel Preview (Esc)",
        "image_editor_preview_pending": "Click the image to apply. Esc cancels.",
        "image_editor_undo": "Undo",
        "image_editor_reset": "Reset",
        "image_editor_output_preview": "Output Preview",
        "image_editor_output_help": (
            "Copy settings (resize, date and watermarks) are applied here."
        ),
        "image_editor_copy": "Copy Output",
        "image_editor_save_as": "Save As...",
        "image_editor_crop_applied": "Crop applied.",
        "image_editor_blur_applied": "Gaussian blur applied to the selection.",
        "image_editor_mosaic_applied": "Mosaic applied to the selection.",
        "image_editor_undone": "Undid the last edit.",
        "image_editor_reset_done": "Reset to the source image.",
        "image_editor_preview_unavailable": "Preview unavailable",
        "image_editor_copied": "Copied the edited output.",
        "image_editor_save_title": "Save Edited Image",
        "image_editor_image_filter": "JPEG (*.jpg *.jpeg);;PNG (*.png);;TIFF (*.tif *.tiff)",
        "image_editor_save_failed_title": "Save Failed",
        "image_editor_save_failed": "Could not save the image: {error}",
        "image_editor_save_separate_file": "Choose a different file from the source image.",
        "image_editor_saved": "Saved: {path}",
        "photo_editorial_create": "Create Article Image...",
        "photo_editorial_selection_title": "Select photos",
        "photo_editorial_selection_message": (
            "Select at least {minimum} photo. The layout determines how many are published."
        ),
        "photo_editorial_window_title": "Photo Article Editor",
        "photo_editorial_format": "Format",
        "photo_editorial_format_magazine": "Magazine Feature",
        "photo_editorial_format_newspaper": "Newspaper Article",
        "photo_editorial_format_photo_essay": "Photo Essay",
        "photo_editorial_format_profile": "Profile Feature",
        "photo_editorial_layout": "Layout",
        "photo_editorial_font": "Font",
        "photo_editorial_title_font": "Title font",
        "photo_editorial_body_font": "Body font",
        "photo_editorial_accent_font": "Heading / label font",
        "photo_editorial_header_text": "Header / mode label",
        "photo_editorial_footer_text": "Footer label",
        "photo_editorial_publication_title": "Newspaper name",
        "photo_editorial_another_layout": "Next layout",
        "photo_editorial_layout_with_limit": "{name} (max {maximum})",
        "photo_editorial_layout_magazine_asymmetric": "Asymmetric feature",
        "photo_editorial_layout_magazine_overlay": "Hero title overlay",
        "photo_editorial_layout_newspaper_photo_news": "Photo news",
        "photo_editorial_layout_newspaper_columns": "Long-form columns",
        "photo_editorial_layout_newspaper_mosaic": "Alternating article mosaic",
        "photo_editorial_layout_essay_hero": "Hero photo essay",
        "photo_editorial_layout_essay_gallery": "Asymmetric gallery",
        "photo_editorial_layout_profile_portrait": "Portrait and details",
        "photo_editorial_layout_profile_banner": "Name banner and stories",
        "photo_editorial_layout_profile_atlas": "Field portrait",
        "photo_editorial_basic_information": "Basic Information",
        "photo_editorial_title": "Title",
        "photo_editorial_subtitle": "Subtitle",
        "photo_editorial_lead": "Lead",
        "photo_editorial_category": "Category",
        "photo_editorial_date": "Date",
        "photo_editorial_author": "Author",
        "photo_editorial_pull_quote": "Pull Quote",
        "photo_editorial_article_sections": "Article Sections",
        "photo_editorial_section_heading": "Heading",
        "photo_editorial_section_body": "Body",
        "photo_editorial_section_number": "Section {number}",
        "photo_editorial_profile_fields": "Profile Fields",
        "photo_editorial_profile_label": "Label",
        "photo_editorial_profile_value": "Value",
        "photo_editorial_body": "Body",
        "photo_editorial_selected_photos": "Candidate photos (check photos to publish)",
        "photo_editorial_layout_photo_count": (
            "Publishing {count}/{maximum} for this layout · {candidates} candidates"
        ),
        "photo_editorial_caption": "Caption for selected photo",
        "photo_editorial_title_placeholder": "Enter an article title",
        "photo_editorial_subtitle_placeholder": "Enter a subtitle",
        "photo_editorial_lead_placeholder": "Enter a short introduction",
        "photo_editorial_pull_quote_placeholder": "Optional highlighted phrase",
        "photo_editorial_section_heading_placeholder": "Enter a section heading",
        "photo_editorial_section_body_placeholder": "Enter section text",
        "photo_editorial_body_placeholder": "Enter the article body",
        "photo_editorial_caption_placeholder": "Enter a photo caption",
        "photo_editorial_hero_photo": "Main: {name}",
        "photo_editorial_set_hero": "Set as Main Photo",
        "photo_editorial_crop_photo": "Crop / Zoom...",
        "photo_editorial_crop_title": "Adjust Photo Crop",
        "photo_editorial_crop_horizontal": "Horizontal position",
        "photo_editorial_crop_vertical": "Vertical position",
        "photo_editorial_crop_zoom": "Zoom",
        "photo_editorial_crop_reset": "Reset crop",
        "photo_editorial_crop_help": (
            "Drag the frame to move it. Drag the lower-right handle or use the mouse wheel to zoom."
        ),
        "photo_editorial_add": "Add",
        "photo_editorial_remove": "Remove",
        "photo_editorial_move_up": "Up",
        "photo_editorial_move_down": "Down",
        "photo_editorial_copy_image": "Copy to Clipboard",
        "photo_editorial_view_full_resolution": "View at 100%…",
        "photo_editorial_proof_help": "Scroll to check text and crops at output size.",
        "photo_editorial_close_proof": "Close",
        "photo_editorial_output_warning_title": "Check the article image",
        "photo_editorial_output_warning_continue": "Continue with this image anyway?",
        "photo_editorial_copied_image": "Copied the full-size article image.",
        "photo_editorial_save_png": "Save as PNG...",
        "photo_editorial_import_project": "Import Edit...",
        "photo_editorial_export_project": "Export Edit...",
        "photo_editorial_import_project_title": "Import Article Edit",
        "photo_editorial_export_project_title": "Export Article Edit",
        "photo_editorial_project_filename": "photo_article.eparticle.json",
        "photo_editorial_project_filter": "Article edit (*.eparticle.json);;JSON (*.json)",
        "photo_editorial_project_error_title": "Could not load or save the edit",
        "photo_editorial_project_invalid": "The selected file is not a valid article edit.",
        "photo_editorial_project_exported": "Exported edit to {path}",
        "photo_editorial_project_imported": "Imported edit from {path}",
        "photo_editorial_photo_limit_reached": (
            "This layout is full (max {maximum}). Uncheck a photo first."
        ),
        "photo_editorial_field_overflow": "Text does not fit in this layout.",
        "photo_editorial_select_article_photo": "Check at least one candidate photo to publish.",
        "photo_editorial_photo_selection_title": "Select photos for the article",
        "photo_editorial_missing_photos": "Could not load: {names}",
        "photo_editorial_text_overflow": (
            "Some text does not fit. Shorten it before exporting."
        ),
        "photo_editorial_default_filename": "photo_article.png",
        "photo_editorial_save_dialog_title": "Save Article Image",
        "photo_editorial_png_filter": "PNG image (*.png)",
        "photo_editorial_overwrite_title": "Overwrite file?",
        "photo_editorial_overwrite_message": "Overwrite {name}?",
        "photo_editorial_save_failed_title": "Save failed",
        "photo_editorial_save_failed_message": "Could not save the image to {path}.",
        "photo_editorial_save_complete_title": "Save complete",
        "photo_editorial_save_complete_message": "Saved the article image to {path}.",
        "favorite": "Favorite",
        "posted": "Posted",
        "image_status": "Image Status",
        "copied_image": "Copied image to clipboard: {name}",
        "copied_tweet_text": "Copied tweet text to clipboard.",
        "opened_tweet_composer": "Opened tweet composer in your browser.",
        "open_tweet_failed": "Could not open tweet composer.",
        "copy_tweet_text_empty": "No tweet text tags to copy.",
        "copy_image_failed": "Could not copy image: {error}",
        "raw_file_not_found": "No matching RAW file was found.",
        "unsupported_raw_file": "This RAW file is not supported yet: {name}",
        "raw_development_dependencies_missing": "RAW development requires rawpy and numpy.",
        "raw_development_settings_saved": "Saved RAW development settings.",
        "add_related_tag": "Add Related Tag",
        "add_tag": "Add Tag",
        "clear_assigned_tags": "Clear Assigned Tags",
        "clear_assigned_tags_confirm": (
            "Clear all assigned tags from {count} image(s)?"
        ),
        "about": "About",
        "folders": "Folders",
        "tags": "Tags",
        "tag_filters": "Filters",
        "include_tags": "Show Tags",
        "exclude_tags": "Exclude Tags",
        "include_status": "Show Status",
        "exclude_status": "Exclude Status",
        "show_raw_developed_photos": "Show RAW edited photos",
        "ignore_folder_structure": "Show images outside selected folder",
        "include_tag_placeholder": "Add show tag...",
        "exclude_tag_placeholder": "Add exclude tag...",
        "clear_include_tags": "Clear Show",
        "clear_exclude_tags": "Clear Exclude",
        "clear_all_tag_filters": "Clear All",
        "remove_filter_tag": "Remove filter tag",
        "filtered_image_count": "{shown} of {total} image(s) in {folder}",
        "filtered_thumbnail_queue": (
            "{shown} of {total} image(s) in {folder} - thumbnail queue: {remaining}"
        ),
        "information": "Information",
        "add": "Add",
        "remove": "Remove",
        "ready": "Ready",
        "select_root_folder": "Select root folder",
        "add_root_prompt": "Add a root folder to begin.",
        "cannot_open_folder": "Cannot open folder: {error}",
        "image_count": "{count} image(s) in {folder}",
        "thumbnail_queue": "{count} image(s) in {folder} - thumbnail queue: {remaining}",
        "added_tags": "Added {tag} to {count} image(s).",
        "removed_tags": "Removed tag from {count} image(s).",
        "cleared_tags": "Cleared tags from {count} image(s).",
        "bulk_tag_error": "No tags were applied: {error}",
        "bulk_tag_unchanged": "These tags are already assigned.",
        "processing_tags": "Processing tags for {count} image(s)...",
        "add_related_tag_placeholder": "Add related tag...",
        "add_tag_placeholder": "Add tag...",
        "item": "Item",
        "value": "Value",
        "file_name": "File name",
        "raw_file": "RAW file",
        "full_path": "Full path",
        "root_folder": "Root folder",
        "folder": "Folder",
        "extension": "Extension",
        "file_size": "File size",
        "file_status": "File status",
        "status_favorite": "Favorite",
        "status_posted": "Posted",
        "unavailable": "Unavailable: {error}",
        "related": "Related",
        "settings_title": "Settings",
        "save_settings_changes_title": "Save settings?",
        "save_settings_changes_message": "Settings have changed. Save changes?",
        "general_settings": "General",
        "image_copy_settings": "Image Copy",
        "tweet_text_copy_settings": "Tweet Text Copy",
        "file_management_settings": "File Management",
        "slideshow_settings": "Slideshow",
        "photo_editorial_settings": "Photo Article Editor",
        "photo_editorial_editor_settings": "Editor Display",
        "photo_editorial_editor_font_size": "Editor font size",
        "slideshow_playback_settings": "Slideshow Playback",
        "slideshow_interval_seconds": "Seconds per image",
        "slideshow_transition_mode": "Transition",
        "slideshow_transition_fade": "Fade",
        "slideshow_transition_cut": "Cut",
        "slideshow_loop": "Loop playback",
        "tag_settings": "Tag Settings",
        "thumbnail_settings": "Photos and thumbnails",
        "photo_order": "Sort photos by",
        "created_asc": "Date created (oldest first)",
        "created_desc": "Date created (newest first)",
        "name_asc": "File name (A–Z)",
        "name_desc": "File name (Z–A)",
        "created_at": "Date created",
        "date_unavailable": "Unavailable",
        "file_delete_settings": "File Delete",
        "file_delete_mode": "When deleting files",
        "file_delete_mode_trash": "Move to Trash",
        "file_delete_mode_permanent": "Delete permanently",
        "confirm_file_delete": "Show confirmation dialog",
        "delete_raw_files_with_images": "Delete matching RAW files too",
        "copy_behavior_settings": "Image Copy Behavior",
        "thumbnail_cache_dir": "Thumbnail cache",
        "thumbnail_cache_choose": "Select a parent folder for the thumbnail cache",
        "thumbnail_cache_default": "Use default",
        "thumbnail_cache_hint": (
            "A dedicated {name} folder will be used under the folder you select."
        ),
        "thumbnail_cache_move": "Move existing thumbnails and remove the old copies",
        "thumbnail_cache_progress": "Changing the thumbnail cache folder…",
        "thumbnail_cache_finalizing": "Verifying and removing the old copies…",
        "thumbnail_cache_cancel": "Cancel",
        "thumbnail_cache_overlap": "Select a folder outside the current cache folder.",
        "thumbnail_cache_error": "The cache folder was not changed. {error}",
        "thumbnail_cache_left": (
            "Switched to the new folder. {count} old cache file(s) could not be removed."
        ),
        "thumbnail_size": "Thumbnail size",
        "thumbnail_size_small": "Small",
        "thumbnail_size_medium": "Medium",
        "thumbnail_size_large": "Large",
        "thumbnail_generation_mode": "Create thumbnails for",
        "thumbnail_generation_visible": "Files visible in the file list view only",
        "thumbnail_generation_folder": "All files in the selected folder",
        "related_tag_source_categories": "Categories used for related tag suggestions",
        "folder_list_tag_categories": "Categories shown in the folder list",
        "tweet_text_settings": "Tweet Text",
        "tweet_text_categories": "Categories used for tweet text",
        "tweet_text_order": "Category order",
        "move_up": "Up",
        "move_down": "Down",
        "tweet_text_delimiter": "Delimiter",
        "tweet_text_delimiter_space": "Space",
        "tweet_text_delimiter_newline": "New line",
        "tweet_text_delimiter_custom": "Custom",
        "tweet_text_custom_delimiter": "Custom delimiter",
        "text_watermark": "Text Watermark",
        "image_watermark": "Image Watermark",
        "date_stamp": "Date Stamp",
        "tweet_date": "Date Taken",
        "append_tweet_date": "Add date taken",
        "tweet_date_position": "Insert position",
        "tweet_date_before_hashtags": "Before hashtags",
        "tweet_date_after_hashtags": "After hashtags",
        "date_format": "Format",
        "resize_on_copy": "Resize",
        "resize_keeps_aspect": "Keeps aspect ratio and fits within both limits.",
        "auto_tags_on_copy": "Tags Added on Image Copy",
        "mark_posted_on_copy": "Mark image as posted on copy",
        "enable": "Enable",
        "watermark_text": "Text",
        "font": "Font",
        "size": "Size",
        "color": "Color",
        "outline": "Outline",
        "outline_size": "Outline size",
        "outline_color": "Outline color",
        "position": "Position",
        "position_top_left": "Top left",
        "position_top_right": "Top right",
        "position_bottom_left": "Bottom left",
        "position_bottom_right": "Bottom right",
        "image_path": "Image file",
        "browse": "Browse...",
        "opacity": "Opacity",
        "max_width": "Max width",
        "max_height": "Max height",
        "choose_watermark_color": "Choose watermark color",
        "choose_date_stamp_color": "Choose date stamp color",
        "choose_watermark_image": "Choose watermark image",
        "image_file_filter": "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff)",
        "preview_copy_behavior": "Preview",
        "copy_preview_title": "Copy Preview",
        "copy_preview_unavailable": "Preview unavailable",
        "remove_tag": "Remove tag",
        "similar": "Highlight similar neighbors",
        "bright": "Brightness ≥",
        "analyzing": "Analyzing…",
        "delete_raw_progress": "Checking and deleting RAW files…",
        "scan_raw": "Checking RAW files…",
        "raw_result": "RAW files deleted: {count}. Skipped: {skipped}.",
        "analysis_failed": "Analysis failed. Toggle the filter to retry.",
        "raw_only": "Delete RAW only",
        "no_raw": "No unique RAW match for the selected JPEGs.",
        "keep_jpeg": "Keep JPEGs. Skipped {skipped} selections.",
        "delete_files": "Delete File(s)",
        "delete_files_confirm_trash": "Move {count} selected file(s) to Trash?",
        "delete_files_confirm_trash_with_raw": (
            "Move {count} selected file(s) and matching RAW file(s) to Trash?"
        ),
        "delete_files_confirm_permanent": (
            "Permanently delete {count} selected file(s)? This cannot be undone."
        ),
        "delete_files_confirm_permanent_with_raw": (
            "Permanently delete {count} selected file(s) and matching RAW file(s)? "
            "This cannot be undone."
        ),
        "deleted_files_trash": "Moved {count} file(s) to Trash.",
        "deleted_files_permanent": "Deleted {count} file(s).",
        "delete_files_failed": "Could not delete {name}: {error}",
        "loading": "Loading...",
        "updated_at": "Modified",
        "dimensions": "Dimensions",
        "about_text": "Earth Photo Manager",
    },
    "ja": {
        "app_title": "Earth Photo Manager",
        "file": "ファイル",
        "view": "表示",
        "tag": "タグ",
        "language": "言語",
        "help": "ヘルプ",
        "mobile": "スマホで閲覧",
        "mobile_active": "● スマホ共有中",
        "settings": "設定",
        "exit": "終了",
        "preview_window": "プレビューウィンドウ",
        "start_slideshow": "スライドショーを開始",
        "exit_slideshow": "スライドショーを終了",
        "show_slideshow_navigation": "ナビゲーションパネルを表示",
        "slideshow_navigation_title": "ナビゲーション",
        "previous_photo": "前へ",
        "next_photo": "次へ",
        "close_panel": "パネルを閉じる",
        "japanese": "日本語",
        "english": "English",
        "manage_tags": "タグ管理...",
        "copy_image": "画像をコピー",
        "copy_tweet_text": "ツイート用文字列をコピー",
        "open_tweet": "ツイート画面を開く",
        "develop_raw": "RAW現像",
        "edit_image": "画像を編集...",
        "image_editor_window_title": "画像編集 - {name}",
        "image_editor_load_failed": "画像を読み込めません: {error}",
        "image_editor_selection": "範囲選択",
        "image_editor_tool": "形状",
        "image_editor_crop_bounds": "選択範囲を囲む長方形でトリミング",
        "image_editor_tool_rectangle": "矩形選択",
        "image_editor_tool_ellipse": "楕円選択",
        "image_editor_tool_freehand": "自由選択",
        "image_editor_aspect": "縦横比",
        "image_editor_aspect_free": "自由",
        "image_editor_apply_crop": "選択範囲でトリミング",
        "image_editor_crop_enabled": "黄色の枠内だけを出力する",
        "image_editor_clear_selection": "選択を解除",
        "image_editor_effects": "選択範囲の加工",
        "image_editor_blur_strength": "ガウスぼかし",
        "image_editor_apply_blur": "ぼかしを適用",
        "image_editor_mosaic_size": "モザイクの大きさ",
        "image_editor_apply_mosaic": "モザイクを適用",
        "image_editor_cancel_preview": "プレビューをキャンセル（Esc）",
        "image_editor_preview_pending": "画像をクリックすると確定します。Escでキャンセルできます。",
        "image_editor_undo": "元に戻す",
        "image_editor_reset": "リセット",
        "image_editor_output_preview": "出力後画像のプレビュー",
        "image_editor_output_help": "コピー設定のリサイズ・日付・ウォーターマークを反映しています。",
        "image_editor_copy": "出力画像をコピー",
        "image_editor_save_as": "別名で保存...",
        "image_editor_crop_applied": "トリミングを適用しました。",
        "image_editor_blur_applied": "選択範囲にガウスぼかしを適用しました。",
        "image_editor_mosaic_applied": "選択範囲にモザイクを適用しました。",
        "image_editor_undone": "直前の編集を元に戻しました。",
        "image_editor_reset_done": "元画像の状態に戻しました。",
        "image_editor_preview_unavailable": "プレビューできません",
        "image_editor_copied": "編集後の出力画像をコピーしました。",
        "image_editor_save_title": "編集後画像を保存",
        "image_editor_image_filter": "JPEG (*.jpg *.jpeg);;PNG (*.png);;TIFF (*.tif *.tiff)",
        "image_editor_save_failed_title": "保存に失敗しました",
        "image_editor_save_failed": "画像を保存できません: {error}",
        "image_editor_save_separate_file": "元画像とは別のファイルを指定してください。",
        "image_editor_saved": "保存しました: {path}",
        "photo_editorial_create": "記事画像を作成...",
        "photo_editorial_selection_title": "写真を選択",
        "photo_editorial_selection_message": (
            "記事画像の候補写真を{minimum}枚以上選択してください。掲載上限は構図ごとに決まります。"
        ),
        "photo_editorial_window_title": "写真記事エディター",
        "photo_editorial_format": "フォーマット",
        "photo_editorial_format_magazine": "雑誌特集型",
        "photo_editorial_format_newspaper": "新聞記事型",
        "photo_editorial_format_photo_essay": "フォトエッセイ型",
        "photo_editorial_format_profile": "プロフィール特集型",
        "photo_editorial_layout": "構図",
        "photo_editorial_font": "フォント",
        "photo_editorial_title_font": "タイトルのフォント",
        "photo_editorial_body_font": "本文のフォント",
        "photo_editorial_accent_font": "見出し・ラベルのフォント",
        "photo_editorial_header_text": "ヘッダー・モード表記",
        "photo_editorial_footer_text": "フッター表記",
        "photo_editorial_publication_title": "新聞名",
        "photo_editorial_another_layout": "次の構図",
        "photo_editorial_layout_with_limit": "{name}（最大{maximum}枚）",
        "photo_editorial_layout_magazine_asymmetric": "非対称特集",
        "photo_editorial_layout_magazine_overlay": "ヒーロー写真＋タイトル重ね",
        "photo_editorial_layout_newspaper_photo_news": "写真ニュース",
        "photo_editorial_layout_newspaper_columns": "長文コラム",
        "photo_editorial_layout_newspaper_mosaic": "交互配置の記事モザイク",
        "photo_editorial_layout_essay_hero": "大写真フォトエッセイ",
        "photo_editorial_layout_essay_gallery": "非対称ギャラリー",
        "photo_editorial_layout_profile_portrait": "大ポートレート＋詳細",
        "photo_editorial_layout_profile_banner": "名前帯＋ストーリー",
        "photo_editorial_layout_profile_atlas": "図鑑ポートレート",
        "photo_editorial_basic_information": "基本情報",
        "photo_editorial_title": "タイトル",
        "photo_editorial_subtitle": "サブタイトル",
        "photo_editorial_lead": "リード文",
        "photo_editorial_category": "カテゴリ",
        "photo_editorial_date": "日付",
        "photo_editorial_author": "著者",
        "photo_editorial_pull_quote": "引用・強調文",
        "photo_editorial_article_sections": "記事セクション",
        "photo_editorial_section_heading": "小見出し",
        "photo_editorial_section_body": "本文",
        "photo_editorial_section_number": "セクション {number}",
        "photo_editorial_profile_fields": "プロフィール項目",
        "photo_editorial_profile_label": "項目名",
        "photo_editorial_profile_value": "値",
        "photo_editorial_body": "本文",
        "photo_editorial_selected_photos": "候補写真（掲載する写真にチェック）",
        "photo_editorial_layout_photo_count": (
            "この構図では {count}/{maximum} 枚を掲載中（候補 {candidates} 枚）"
        ),
        "photo_editorial_caption": "選択中の写真のキャプション",
        "photo_editorial_title_placeholder": "記事タイトルを入力",
        "photo_editorial_subtitle_placeholder": "サブタイトルを入力",
        "photo_editorial_lead_placeholder": "短い導入文を入力",
        "photo_editorial_pull_quote_placeholder": "任意の強調文を入力",
        "photo_editorial_section_heading_placeholder": "小見出しを入力",
        "photo_editorial_section_body_placeholder": "セクション本文を入力",
        "photo_editorial_body_placeholder": "記事本文を入力",
        "photo_editorial_caption_placeholder": "写真の説明を入力",
        "photo_editorial_hero_photo": "メイン: {name}",
        "photo_editorial_set_hero": "メイン写真にする",
        "photo_editorial_crop_photo": "トリミング・拡大...",
        "photo_editorial_crop_title": "写真のトリミング調整",
        "photo_editorial_crop_horizontal": "左右位置",
        "photo_editorial_crop_vertical": "上下位置",
        "photo_editorial_crop_zoom": "拡大率",
        "photo_editorial_crop_reset": "トリミングをリセット",
        "photo_editorial_crop_help": (
            "枠内をドラッグして移動、右下ハンドルのドラッグまたはマウスホイールで拡大できます。"
        ),
        "photo_editorial_add": "追加",
        "photo_editorial_remove": "削除",
        "photo_editorial_move_up": "上へ",
        "photo_editorial_move_down": "下へ",
        "photo_editorial_copy_image": "クリップボードへコピー",
        "photo_editorial_view_full_resolution": "原寸で確認…",
        "photo_editorial_proof_help": "スクロールして、文字やトリミングを出力サイズで確認できます。",
        "photo_editorial_close_proof": "閉じる",
        "photo_editorial_output_warning_title": "記事画像の内容を確認",
        "photo_editorial_output_warning_continue": "このまま出力しますか？",
        "photo_editorial_copied_image": "高解像度の記事画像をコピーしました。",
        "photo_editorial_save_png": "PNGで保存...",
        "photo_editorial_import_project": "編集をインポート...",
        "photo_editorial_export_project": "編集をエクスポート...",
        "photo_editorial_import_project_title": "記事編集をインポート",
        "photo_editorial_export_project_title": "記事編集をエクスポート",
        "photo_editorial_project_filename": "写真記事.eparticle.json",
        "photo_editorial_project_filter": "記事編集 (*.eparticle.json);;JSON (*.json)",
        "photo_editorial_project_error_title": "編集データを読み書きできませんでした",
        "photo_editorial_project_invalid": "記事編集データとして認識できないファイルです。",
        "photo_editorial_project_exported": "編集データを書き出しました: {path}",
        "photo_editorial_project_imported": "編集データを読み込みました: {path}",
        "photo_editorial_photo_limit_reached": (
            "この構図は最大{maximum}枚です。先に掲載写真のチェックを外してください。"
        ),
        "photo_editorial_field_overflow": "この構図の領域に文字が収まりません。",
        "photo_editorial_select_article_photo": "掲載する候補写真を1枚以上チェックしてください。",
        "photo_editorial_photo_selection_title": "記事に載せる写真を選択",
        "photo_editorial_missing_photos": "読み込めない写真: {names}",
        "photo_editorial_text_overflow": (
            "収まらない文章があります。書き出す前に文章を短くしてください。"
        ),
        "photo_editorial_default_filename": "写真記事.png",
        "photo_editorial_save_dialog_title": "記事画像を保存",
        "photo_editorial_png_filter": "PNG画像 (*.png)",
        "photo_editorial_overwrite_title": "ファイルを上書きしますか?",
        "photo_editorial_overwrite_message": "{name} を上書きしますか?",
        "photo_editorial_save_failed_title": "保存できませんでした",
        "photo_editorial_save_failed_message": "画像を {path} に保存できませんでした。",
        "photo_editorial_save_complete_title": "保存完了",
        "photo_editorial_save_complete_message": "記事画像を {path} に保存しました。",
        "favorite": "お気に入り",
        "posted": "投稿済み",
        "image_status": "画像ステータス",
        "copied_image": "画像をクリップボードにコピーしました: {name}",
        "copied_tweet_text": "ツイート用文字列をクリップボードにコピーしました。",
        "opened_tweet_composer": "ブラウザでツイート投稿画面を開きました。",
        "open_tweet_failed": "ツイート投稿画面を開けませんでした。",
        "copy_tweet_text_empty": "コピーするツイート用タグがありません。",
        "copy_image_failed": "画像をコピーできません: {error}",
        "raw_file_not_found": "対応するRAWファイルが見つかりません。",
        "unsupported_raw_file": "このRAWファイルはまだ対応していません: {name}",
        "raw_development_dependencies_missing": "RAW現像には rawpy と numpy が必要です。",
        "raw_development_settings_saved": "RAW現像設定を保存しました。",
        "add_related_tag": "関連タグを追加",
        "add_tag": "タグを追加",
        "clear_assigned_tags": "設定中のタグをクリア",
        "clear_assigned_tags_confirm": (
            "{count} 件の画像から設定中のタグを全てクリアしますか?"
        ),
        "about": "このアプリについて",
        "folders": "フォルダー",
        "tags": "タグ",
        "tag_filters": "フィルタ",
        "include_tags": "表示対象",
        "exclude_tags": "除外対象",
        "include_status": "表示ステータス",
        "exclude_status": "除外ステータス",
        "show_raw_developed_photos": "RAW編集済みの写真を表示",
        "ignore_folder_structure": "選択中フォルダ以外の画像も表示",
        "include_tag_placeholder": "表示対象タグを追加...",
        "exclude_tag_placeholder": "除外対象タグを追加...",
        "clear_include_tags": "表示対象をクリア",
        "clear_exclude_tags": "除外対象をクリア",
        "clear_all_tag_filters": "全てクリア",
        "remove_filter_tag": "フィルタタグを削除",
        "filtered_image_count": "{folder} に {shown} / {total} 件の画像",
        "filtered_thumbnail_queue": (
            "{folder} に {shown} / {total} 件の画像 - サムネイル待ち: {remaining}"
        ),
        "information": "情報",
        "add": "追加",
        "remove": "削除",
        "ready": "準備完了",
        "select_root_folder": "ルートフォルダーを選択",
        "add_root_prompt": "ルートフォルダーを追加してください。",
        "cannot_open_folder": "フォルダーを開けません: {error}",
        "image_count": "{folder} に {count} 件の画像",
        "thumbnail_queue": "{folder} に {count} 件の画像 - サムネイル待ち: {remaining}",
        "added_tags": "{count} 件の画像に {tag} を追加しました。",
        "removed_tags": "{count} 件の画像からタグを削除しました。",
        "cleared_tags": "{count} 件の画像からタグをクリアしました。",
        "bulk_tag_error": "タグは適用されませんでした: {error}",
        "bulk_tag_unchanged": "対象にはすでにタグが設定されています。",
        "processing_tags": "{count} 件の画像のタグを処理中...",
        "add_related_tag_placeholder": "関連タグを追加...",
        "add_tag_placeholder": "タグを追加...",
        "item": "項目",
        "value": "値",
        "file_name": "ファイル名",
        "raw_file": "RAWファイル",
        "full_path": "フルパス",
        "root_folder": "ルートフォルダー",
        "folder": "フォルダー",
        "extension": "拡張子",
        "file_size": "ファイルサイズ",
        "file_status": "ファイル状態",
        "status_favorite": "お気に入り",
        "status_posted": "投稿済み",
        "unavailable": "利用不可: {error}",
        "related": "関連",
        "settings_title": "設定",
        "save_settings_changes_title": "設定を保存しますか?",
        "save_settings_changes_message": "設定が変更されています。保存しますか?",
        "general_settings": "一般",
        "image_copy_settings": "画像コピー",
        "tweet_text_copy_settings": "ツイート用文字列コピー",
        "file_management_settings": "ファイル管理",
        "slideshow_settings": "スライドショー",
        "photo_editorial_settings": "写真記事エディター",
        "photo_editorial_editor_settings": "エディター表示",
        "photo_editorial_editor_font_size": "エディターの文字サイズ",
        "slideshow_playback_settings": "スライドショー再生",
        "slideshow_interval_seconds": "表示秒数",
        "slideshow_transition_mode": "切替方法",
        "slideshow_transition_fade": "フェード",
        "slideshow_transition_cut": "カット",
        "slideshow_loop": "ループ再生",
        "tag_settings": "タグ設定",
        "thumbnail_settings": "写真一覧とサムネイル",
        "photo_order": "写真の並び順",
        "created_asc": "作成日時（古い順）",
        "created_desc": "作成日時（新しい順）",
        "name_asc": "ファイル名（昇順）",
        "name_desc": "ファイル名（降順）",
        "created_at": "作成日時",
        "date_unavailable": "取得できません",
        "file_delete_settings": "ファイル削除",
        "file_delete_mode": "ファイル削除時",
        "file_delete_mode_trash": "ゴミ箱に移動",
        "file_delete_mode_permanent": "完全に削除",
        "confirm_file_delete": "確認ダイアログを表示する",
        "delete_raw_files_with_images": "対応するRAWファイルも削除する",
        "copy_behavior_settings": "画像コピー時の動作",
        "thumbnail_cache_dir": "キャッシュ保存先",
        "thumbnail_cache_choose": "サムネイルキャッシュの保存先の親フォルダーを選択",
        "thumbnail_cache_default": "既定に戻す",
        "thumbnail_cache_hint": "選択したフォルダー内の「{name}」を専用の保存先として使います。",
        "thumbnail_cache_move": "既存のキャッシュを移行する（移行後に元のキャッシュを削除）",
        "thumbnail_cache_progress": "サムネイルキャッシュの保存先を変更しています…",
        "thumbnail_cache_finalizing": "コピーを確認し、元のキャッシュを削除しています…",
        "thumbnail_cache_cancel": "キャンセル",
        "thumbnail_cache_overlap": "現在の保存先と親子関係にないフォルダーを選んでください。",
        "thumbnail_cache_error": "キャッシュの保存先を変更できませんでした。{error}",
        "thumbnail_cache_left": (
            "保存先を変更しましたが、元のキャッシュを {count} 件削除できませんでした。"
        ),
        "thumbnail_size": "サムネイルサイズ",
        "thumbnail_size_small": "小",
        "thumbnail_size_medium": "中",
        "thumbnail_size_large": "大",
        "thumbnail_generation_mode": "サムネイル作成対象",
        "thumbnail_generation_visible": "ファイル一覧ビューで表示されたファイルのみ",
        "thumbnail_generation_folder": "選択フォルダ内を全ファイル",
        "related_tag_source_categories": "関連タグ候補抽出に使うカテゴリー",
        "folder_list_tag_categories": "フォルダ一覧に表示するカテゴリー",
        "tweet_text_settings": "ツイート用文字列",
        "tweet_text_categories": "ツイート用文字列で使うカテゴリー",
        "tweet_text_order": "カテゴリーの順序",
        "move_up": "上へ",
        "move_down": "下へ",
        "tweet_text_delimiter": "区切り文字",
        "tweet_text_delimiter_space": "半角スペース",
        "tweet_text_delimiter_newline": "改行",
        "tweet_text_delimiter_custom": "任意の文字",
        "tweet_text_custom_delimiter": "任意の文字",
        "text_watermark": "ウォーターマーク文字列",
        "image_watermark": "ウォーターマーク画像",
        "date_stamp": "撮影日スタンプ",
        "tweet_date": "撮影日",
        "append_tweet_date": "撮影日を付加",
        "tweet_date_position": "撮影日挿入位置",
        "tweet_date_before_hashtags": "ハッシュタグの前",
        "tweet_date_after_hashtags": "ハッシュタグの後",
        "date_format": "フォーマット",
        "resize_on_copy": "リサイズ",
        "resize_keeps_aspect": "アスペクト比固定で最大幅・最大高さ内に収めます。",
        "auto_tags_on_copy": "画像コピー時に付加するタグ",
        "mark_posted_on_copy": "コピー時に画像を投稿済みにする",
        "enable": "有効",
        "watermark_text": "文字列",
        "font": "フォント",
        "size": "サイズ",
        "color": "色",
        "outline": "縁取り",
        "outline_size": "縁の大きさ",
        "outline_color": "縁の色",
        "position": "位置",
        "position_top_left": "左上",
        "position_top_right": "右上",
        "position_bottom_left": "左下",
        "position_bottom_right": "右下",
        "image_path": "画像ファイル",
        "browse": "参照...",
        "opacity": "透明度",
        "max_width": "最大幅",
        "max_height": "最大高さ",
        "choose_watermark_color": "ウォーターマークの色を選択",
        "choose_date_stamp_color": "撮影日スタンプの色を選択",
        "choose_watermark_image": "ウォーターマーク画像を選択",
        "image_file_filter": "画像 (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff)",
        "preview_copy_behavior": "プレビュー",
        "copy_preview_title": "コピープレビュー",
        "copy_preview_unavailable": "プレビューできません",
        "remove_tag": "タグを削除",
        "similar": "前後の類似写真を強調",
        "bright": "明るさ ≥",
        "analyzing": "解析中…",
        "delete_raw_progress": "RAWファイルを再確認して削除中…",
        "scan_raw": "RAWファイルを確認中…",
        "raw_result": "RAWを{count}件削除、{skipped}件スキップしました。",
        "analysis_failed": "解析失敗。再度オンにすると再試行します。",
        "raw_only": "RAWだけ削除",
        "no_raw": "選択したJPEGに対応するRAWを一意に特定できません。",
        "keep_jpeg": "JPEGは残します。対象外・候補不明の {skipped} 件はスキップします。",
        "delete_files": "ファイルを削除",
        "delete_files_confirm_trash": "選択中の {count} 件のファイルをゴミ箱に移動しますか?",
        "delete_files_confirm_trash_with_raw": (
            "選択中の {count} 件のファイルと対応するRAWファイルをゴミ箱に移動しますか?"
        ),
        "delete_files_confirm_permanent": (
            "選択中の {count} 件のファイルを完全に削除しますか? この操作は元に戻せません。"
        ),
        "delete_files_confirm_permanent_with_raw": (
            "選択中の {count} 件のファイルと対応するRAWファイルを完全に削除しますか? "
            "この操作は元に戻せません。"
        ),
        "deleted_files_trash": "{count} 件のファイルをゴミ箱に移動しました。",
        "deleted_files_permanent": "{count} 件のファイルを削除しました。",
        "delete_files_failed": "{name} を削除できません: {error}",
        "loading": "読み込み中...",
        "updated_at": "更新日時",
        "dimensions": "大きさ",
        "about_text": "Earth Photo Manager",
    },
}

METADATA_LABELS_EN = {
    "撮影日時": "Date taken",
    "プログラム名": "Software",
    "カメラの製造元": "Camera maker",
    "カメラのモデル": "Camera model",
    "絞り値": "Aperture",
    "露出時間": "Exposure time",
    "ISO 速度": "ISO speed",
    "露出補正": "Exposure bias",
    "焦点距離": "Focal length",
    "最大絞り": "Max aperture",
    "測光モード": "Metering mode",
    "対象の距離": "Subject distance",
    "フラッシュ モード": "Flash mode",
    "35mm 焦点距離": "35mm focal length",
    "レンズ メーカー": "Lens maker",
    "レンズ モデル": "Lens model",
    "コントラスト": "Contrast",
    "明るさ": "Brightness",
    "光源": "Light source",
    "露出プログラム": "Exposure program",
    "彩度": "Saturation",
    "鮮明度": "Sharpness",
    "ホワイト バランス": "White balance",
    "デジタル ズーム": "Digital zoom",
    "EXIF バージョン": "EXIF version",
    "大きさ": "Dimensions",
    "幅": "Width",
    "高さ": "Height",
    "ビットの深さ": "Bit depth",
    "圧縮": "Compression",
    "色の表現": "Color representation",
    "水平方向の解像度": "Horizontal resolution",
    "垂直方向の解像度": "Vertical resolution",
    "解像度の単位": "Resolution unit",
    "圧縮ビット/ピクセル": "Compressed bits per pixel",
}


class TagChip(QWidget):
    def __init__(
        self,
        text: str,
        color: str,
        tooltip: str,
        remove_tooltip: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.tag_button = QPushButton(text)
        self.tag_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tag_button.setToolTip(tooltip)
        self.tag_button.setMinimumHeight(28)
        self.remove_button = QPushButton("x")
        self.remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_button.setFixedSize(16, 16)
        self.remove_button.setToolTip(remove_tooltip)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.tag_button)

        self.remove_button.setParent(self)
        self.setMinimumHeight(32)
        self._apply_style(QColor(color))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.remove_button.move(self.width() - self.remove_button.width(), 0)

    def _apply_style(self, background: QColor) -> None:
        if not background.isValid():
            background = QColor("#3b82f6")
        text_color = _readable_text_color(background)
        border_color = _chip_border_color(background, text_color)
        remove_text_color = "#111827" if text_color == "#ffffff" else "#ffffff"
        remove_background = text_color
        self.tag_button.setStyleSheet(
            "QPushButton {"
            f"background: {background.name()};"
            f"color: {text_color};"
            f"border: 1px solid {border_color};"
            "border-radius: 14px;"
            "padding: 4px 22px 4px 12px;"
            "font-weight: 600;"
            "}"
            "QPushButton:hover {"
            f"border: 2px solid {border_color};"
            "padding: 3px 21px 3px 11px;"
            "}"
            "QPushButton:pressed {"
            "padding-top: 5px;"
            "padding-bottom: 3px;"
            "}"
        )
        self.remove_button.setStyleSheet(
            "QPushButton {"
            f"background: {remove_background};"
            f"color: {remove_text_color};"
            f"border: 1px solid {border_color};"
            "border-radius: 8px;"
            "font-size: 10px;"
            "font-weight: 700;"
            "padding: 0px;"
            "}"
            "QPushButton:hover {"
            "background: #ef4444;"
            "color: #ffffff;"
            "border: 1px solid #b91c1c;"
            "}"
        )


class NoWheelSpinBox(QSpinBox):
    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


class NoWheelFontComboBox(QFontComboBox):
    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


def _thumbnail_size_label(key: str, tr: Callable[[str], str]) -> str:
    width, height = THUMBNAIL_SIZES[key]
    return f"{tr('thumbnail_size_' + key)} ({width} × {height})"


class SettingsDialog(QDialog):
    def __init__(
        self,
        thumbnail_generation_mode: str,
        photo_order: PhotoOrder,
        categories: list[TagCategory],
        tags: list[Tag],
        related_tag_source_category_ids: set[str],
        folder_list_tag_category_ids: set[str],
        file_delete_mode: str,
        confirm_file_delete: bool,
        delete_raw_files_with_images: bool,
        slideshow_settings: SlideshowSettings,
        photo_editorial_font_size: int,
        copy_behavior: CopyBehaviorSettings,
        tweet_text_settings: TweetTextSettings,
        has_tweet_text_category_settings: bool,
        copy_preview_image_path: Path | None,
        copy_preview_renderer: Callable[[Path, CopyBehaviorSettings], QImage],
        language: str,
        parent: QWidget | None = None,
        *,
        thumbnail_size: str = "small",
        thumbnail_cache_dir: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.language = language
        self.copy_preview_image_path = copy_preview_image_path
        self.copy_preview_renderer = copy_preview_renderer
        self.copy_preview_window: CopyBehaviorPreviewWindow | None = None
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowTitle(self._tr("settings_title"))
        self.resize(620, 720)
        self.current_watermark_color = copy_behavior.text_watermark_color
        if not QColor(self.current_watermark_color).isValid():
            self.current_watermark_color = "#ffffff"
        self.current_watermark_outline_color = (
            copy_behavior.text_watermark_outline_color
        )
        if not QColor(self.current_watermark_outline_color).isValid():
            self.current_watermark_outline_color = "#111827"
        self.current_date_stamp_color = copy_behavior.date_stamp_color
        if not QColor(self.current_date_stamp_color).isValid():
            self.current_date_stamp_color = "#f97316"
        self.current_date_stamp_outline_color = copy_behavior.date_stamp_outline_color
        if not QColor(self.current_date_stamp_outline_color).isValid():
            self.current_date_stamp_outline_color = "#111827"

        self.photo_order_combo = QComboBox()
        for order in PhotoOrder:
            self.photo_order_combo.addItem(self._tr(order.value), order.value)
        self.photo_order_combo.setCurrentIndex(
            self.photo_order_combo.findData(photo_order.value)
        )
        self.thumbnail_size_combo = QComboBox()
        for key in THUMBNAIL_SIZES:
            self.thumbnail_size_combo.addItem(_thumbnail_size_label(key, self._tr), key)
        self.thumbnail_size_combo.setCurrentIndex(
            max(0, self.thumbnail_size_combo.findData(thumbnail_size))
        )
        self.initial_cache_dir = thumbnail_cache_dir or thumbnail_dir()
        self.cache_path_edit = QLineEdit(str(self.initial_cache_dir))
        self.cache_path_edit.setReadOnly(True)
        self.cache_path_edit.setToolTip(str(self.initial_cache_dir))
        self.cache_path_edit.setCursorPosition(0)
        self.move_cache_checkbox = QCheckBox(self._tr("thumbnail_cache_move"))
        self.move_cache_checkbox.setChecked(True)
        self.move_cache_checkbox.setEnabled(False)
        self.thumbnail_generation_combo = QComboBox()
        self.thumbnail_generation_combo.addItem(
            self._tr("thumbnail_generation_visible"),
            THUMBNAIL_GENERATION_VISIBLE,
        )
        self.thumbnail_generation_combo.addItem(
            self._tr("thumbnail_generation_folder"),
            THUMBNAIL_GENERATION_FOLDER,
        )
        thumbnail_generation_index = self.thumbnail_generation_combo.findData(
            thumbnail_generation_mode
        )
        if thumbnail_generation_index >= 0:
            self.thumbnail_generation_combo.setCurrentIndex(thumbnail_generation_index)
        self.file_delete_mode_combo = QComboBox()
        self.file_delete_mode_combo.addItem(
            self._tr("file_delete_mode_trash"),
            FILE_DELETE_MODE_TRASH,
        )
        self.file_delete_mode_combo.addItem(
            self._tr("file_delete_mode_permanent"),
            FILE_DELETE_MODE_PERMANENT,
        )
        file_delete_mode_index = self.file_delete_mode_combo.findData(file_delete_mode)
        if file_delete_mode_index >= 0:
            self.file_delete_mode_combo.setCurrentIndex(file_delete_mode_index)
        self.confirm_file_delete_checkbox = QCheckBox(self._tr("confirm_file_delete"))
        self.confirm_file_delete_checkbox.setChecked(confirm_file_delete)
        self.delete_raw_files_checkbox = QCheckBox(
            self._tr("delete_raw_files_with_images")
        )
        self.delete_raw_files_checkbox.setChecked(delete_raw_files_with_images)
        self.slideshow_interval_spin = self._make_spinbox(
            0,
            3600,
            slideshow_settings.interval_seconds,
        )
        self.slideshow_transition_combo = QComboBox()
        self.slideshow_transition_combo.addItem(
            self._tr("slideshow_transition_fade"),
            SLIDESHOW_TRANSITION_FADE,
        )
        self.slideshow_transition_combo.addItem(
            self._tr("slideshow_transition_cut"),
            SLIDESHOW_TRANSITION_CUT,
        )
        slideshow_transition_index = self.slideshow_transition_combo.findData(
            slideshow_settings.transition_mode
        )
        if slideshow_transition_index >= 0:
            self.slideshow_transition_combo.setCurrentIndex(slideshow_transition_index)
        self.slideshow_loop_checkbox = QCheckBox(self._tr("slideshow_loop"))
        self.slideshow_loop_checkbox.setChecked(slideshow_settings.loop_enabled)
        self.photo_editorial_font_size_spin = self._make_spinbox(
            PHOTO_EDITORIAL_FONT_SIZE_MIN,
            PHOTO_EDITORIAL_FONT_SIZE_MAX,
            photo_editorial_font_size,
        )
        self.photo_editorial_font_size_spin.setSuffix(" pt")
        self.related_category_checkboxes: dict[str, QCheckBox] = {}
        self.folder_list_category_checkboxes: dict[str, QCheckBox] = {}
        self.copy_tag_checkboxes: dict[str, QCheckBox] = {}
        self.tweet_category_list = QListWidget()
        self.tweet_category_list.setMinimumHeight(140)
        self.tweet_category_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.tweet_category_up_button = QPushButton(self._tr("move_up"))
        self.tweet_category_up_button.clicked.connect(
            lambda: self._move_tweet_category_item(-1)
        )
        self.tweet_category_down_button = QPushButton(self._tr("move_down"))
        self.tweet_category_down_button.clicked.connect(
            lambda: self._move_tweet_category_item(1)
        )
        selected_tweet_category_ids = (
            set(tweet_text_settings.category_ids or [])
            if has_tweet_text_category_settings
            else {category.id for category in categories}
        )
        ordered_tweet_category_ids = self._ordered_tweet_category_ids(
            categories,
            tweet_text_settings.category_ids or [],
        )
        categories_by_id = {category.id: category for category in categories}
        for category_id in ordered_tweet_category_ids:
            category = categories_by_id.get(category_id)
            if category is None:
                continue
            item = QListWidgetItem(category.name)
            item.setData(Qt.ItemDataRole.UserRole, category.id)
            item.setFlags(
                item.flags()
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsEnabled
            )
            item.setCheckState(
                Qt.CheckState.Checked
                if category.id in selected_tweet_category_ids
                else Qt.CheckState.Unchecked
            )
            self.tweet_category_list.addItem(item)

        self.tweet_delimiter_combo = QComboBox()
        self.tweet_delimiter_combo.addItem(
            self._tr("tweet_text_delimiter_space"),
            TWEET_TEXT_DELIMITER_SPACE,
        )
        self.tweet_delimiter_combo.addItem(
            self._tr("tweet_text_delimiter_newline"),
            TWEET_TEXT_DELIMITER_NEWLINE,
        )
        self.tweet_delimiter_combo.addItem(
            self._tr("tweet_text_delimiter_custom"),
            TWEET_TEXT_DELIMITER_CUSTOM,
        )
        tweet_delimiter_index = self.tweet_delimiter_combo.findData(
            tweet_text_settings.delimiter_mode
        )
        if tweet_delimiter_index >= 0:
            self.tweet_delimiter_combo.setCurrentIndex(tweet_delimiter_index)
        self.tweet_custom_delimiter_edit = QLineEdit(
            tweet_text_settings.custom_delimiter
        )
        self.tweet_delimiter_combo.currentIndexChanged.connect(
            self._update_tweet_custom_delimiter_control
        )
        self._update_tweet_custom_delimiter_control()
        self.tweet_date_enabled_checkbox = QCheckBox(self._tr("append_tweet_date"))
        self.tweet_date_enabled_checkbox.setChecked(tweet_text_settings.date_enabled)
        self.tweet_date_before_radio = QRadioButton(
            self._tr("tweet_date_before_hashtags")
        )
        self.tweet_date_after_radio = QRadioButton(
            self._tr("tweet_date_after_hashtags")
        )
        if tweet_text_settings.date_position == TWEET_DATE_POSITION_AFTER:
            self.tweet_date_after_radio.setChecked(True)
        else:
            self.tweet_date_before_radio.setChecked(True)
        self.tweet_date_format_combo = QComboBox()
        for value, label in DATE_STAMP_FORMAT_CHOICES:
            self.tweet_date_format_combo.addItem(label, value)
        tweet_date_format_index = self.tweet_date_format_combo.findData(
            tweet_text_settings.date_format
        )
        if tweet_date_format_index >= 0:
            self.tweet_date_format_combo.setCurrentIndex(tweet_date_format_index)
        self.copy_preview_button = QPushButton(self._tr("preview_copy_behavior"))
        self.copy_preview_button.setEnabled(copy_preview_image_path is not None)
        self.copy_preview_button.clicked.connect(self._show_copy_behavior_preview)

        related_category_panel = QWidget()
        related_category_layout = QVBoxLayout(related_category_panel)
        related_category_layout.setContentsMargins(0, 0, 0, 0)
        for category in categories:
            checkbox = QCheckBox(category.name)
            checkbox.setChecked(category.id in related_tag_source_category_ids)
            self.related_category_checkboxes[category.id] = checkbox
            related_category_layout.addWidget(checkbox)
        related_category_layout.addStretch(1)

        related_category_scroll = QScrollArea()
        related_category_scroll.setWidgetResizable(True)
        related_category_scroll.setWidget(related_category_panel)

        folder_list_category_panel = QWidget()
        folder_list_category_layout = QVBoxLayout(folder_list_category_panel)
        folder_list_category_layout.setContentsMargins(0, 0, 0, 0)
        for category in categories:
            checkbox = QCheckBox(category.name)
            checkbox.setChecked(category.id in folder_list_tag_category_ids)
            self.folder_list_category_checkboxes[category.id] = checkbox
            folder_list_category_layout.addWidget(checkbox)
        folder_list_category_layout.addStretch(1)

        folder_list_category_scroll = QScrollArea()
        folder_list_category_scroll.setWidgetResizable(True)
        folder_list_category_scroll.setWidget(folder_list_category_panel)

        self.text_watermark_enabled_checkbox = QCheckBox(self._tr("enable"))
        self.text_watermark_enabled_checkbox.setChecked(
            copy_behavior.text_watermark_enabled
        )
        self.text_watermark_edit = QLineEdit(copy_behavior.text_watermark_text)
        self.text_watermark_font_combo = NoWheelFontComboBox()
        if copy_behavior.text_watermark_font:
            self.text_watermark_font_combo.setCurrentFont(
                QFont(copy_behavior.text_watermark_font)
            )
        self.text_watermark_size_spin = self._make_spinbox(
            1,
            512,
            copy_behavior.text_watermark_size,
        )
        self.text_watermark_color_button = QPushButton()
        self.text_watermark_color_button.clicked.connect(self._choose_watermark_color)
        self.text_watermark_opacity_spin = self._make_spinbox(
            0,
            100,
            copy_behavior.text_watermark_opacity,
        )
        self.text_watermark_outline_checkbox = QCheckBox()
        self.text_watermark_outline_checkbox.setChecked(
            copy_behavior.text_watermark_outline
        )
        self.text_watermark_outline_checkbox.toggled.connect(
            self._update_text_watermark_outline_controls
        )
        self.text_watermark_outline_size_spin = self._make_spinbox(
            1,
            128,
            copy_behavior.text_watermark_outline_size,
        )
        self.text_watermark_outline_color_button = QPushButton()
        self.text_watermark_outline_color_button.clicked.connect(
            self._choose_watermark_outline_color
        )
        self.text_watermark_position_combo = self._make_watermark_position_combo(
            copy_behavior.text_watermark_position
        )
        self._apply_watermark_color_button()
        self._apply_watermark_outline_color_button()
        self._update_text_watermark_outline_controls()

        self.image_watermark_enabled_checkbox = QCheckBox(self._tr("enable"))
        self.image_watermark_enabled_checkbox.setChecked(
            copy_behavior.image_watermark_enabled
        )
        self.image_watermark_path_edit = QLineEdit(copy_behavior.image_watermark_path)
        self.image_watermark_browse_button = QPushButton(self._tr("browse"))
        self.image_watermark_browse_button.clicked.connect(self._choose_watermark_image)
        self.image_watermark_opacity_spin = self._make_spinbox(
            0,
            100,
            copy_behavior.image_watermark_opacity,
        )
        self.image_watermark_position_combo = self._make_watermark_position_combo(
            copy_behavior.image_watermark_position
        )
        self.date_stamp_enabled_checkbox = QCheckBox(self._tr("enable"))
        self.date_stamp_enabled_checkbox.setChecked(copy_behavior.date_stamp_enabled)
        self.date_stamp_format_combo = QComboBox()
        for value, label in DATE_STAMP_FORMAT_CHOICES:
            self.date_stamp_format_combo.addItem(label, value)
        date_stamp_format_index = self.date_stamp_format_combo.findData(
            copy_behavior.date_stamp_format
        )
        if date_stamp_format_index >= 0:
            self.date_stamp_format_combo.setCurrentIndex(date_stamp_format_index)
        self.date_stamp_font_combo = NoWheelFontComboBox()
        if copy_behavior.date_stamp_font:
            self.date_stamp_font_combo.setCurrentFont(
                QFont(copy_behavior.date_stamp_font)
            )
        self.date_stamp_size_spin = self._make_spinbox(
            1,
            512,
            copy_behavior.date_stamp_size,
        )
        self.date_stamp_color_button = QPushButton()
        self.date_stamp_color_button.clicked.connect(self._choose_date_stamp_color)
        self.date_stamp_opacity_spin = self._make_spinbox(
            0,
            100,
            copy_behavior.date_stamp_opacity,
        )
        self.date_stamp_outline_checkbox = QCheckBox()
        self.date_stamp_outline_checkbox.setChecked(copy_behavior.date_stamp_outline)
        self.date_stamp_outline_checkbox.toggled.connect(
            self._update_date_stamp_outline_controls
        )
        self.date_stamp_outline_size_spin = self._make_spinbox(
            1,
            128,
            copy_behavior.date_stamp_outline_size,
        )
        self.date_stamp_outline_color_button = QPushButton()
        self.date_stamp_outline_color_button.clicked.connect(
            self._choose_date_stamp_outline_color
        )
        self.date_stamp_position_combo = self._make_watermark_position_combo(
            copy_behavior.date_stamp_position
        )
        self._apply_date_stamp_color_button()
        self._apply_date_stamp_outline_color_button()
        self._update_date_stamp_outline_controls()

        self.resize_enabled_checkbox = QCheckBox(self._tr("enable"))
        self.resize_enabled_checkbox.setChecked(copy_behavior.resize_enabled)
        self.resize_max_width_spin = self._make_spinbox(
            1,
            100000,
            copy_behavior.resize_max_width,
        )
        self.resize_max_height_spin = self._make_spinbox(
            1,
            100000,
            copy_behavior.resize_max_height,
        )
        self.mark_posted_on_copy_checkbox = QCheckBox(self._tr("mark_posted_on_copy"))
        self.mark_posted_on_copy_checkbox.setChecked(copy_behavior.mark_posted_on_copy)

        auto_tag_panel = QWidget()
        auto_tag_layout = QVBoxLayout(auto_tag_panel)
        auto_tag_layout.setContentsMargins(0, 0, 0, 0)
        selected_auto_tag_ids = set(copy_behavior.auto_tag_ids or [])
        for tag in tags:
            checkbox = QCheckBox(self._tag_display_name(tag, categories))
            checkbox.setChecked(tag.id in selected_auto_tag_ids)
            self.copy_tag_checkboxes[tag.id] = checkbox
            auto_tag_layout.addWidget(checkbox)
        auto_tag_layout.addStretch(1)
        auto_tag_scroll = QScrollArea()
        auto_tag_scroll.setWidgetResizable(True)
        auto_tag_scroll.setMinimumHeight(120)
        auto_tag_scroll.setWidget(auto_tag_panel)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        general_content = QWidget()
        general_layout = QVBoxLayout(general_content)
        general_layout.addWidget(self._build_thumbnail_settings_group())
        general_layout.addWidget(
            self._build_tag_settings_group(
                related_category_scroll,
                folder_list_category_scroll,
            )
        )
        general_layout.addStretch(1)

        copy_content = QWidget()
        copy_layout = QVBoxLayout(copy_content)
        copy_layout.addWidget(self._build_copy_behavior_group(auto_tag_scroll))
        copy_layout.addStretch(1)

        tweet_text_content = QWidget()
        tweet_text_layout = QVBoxLayout(tweet_text_content)
        tweet_text_layout.addWidget(self._build_tweet_text_settings_group())
        tweet_text_layout.addStretch(1)

        file_management_content = QWidget()
        file_management_layout = QVBoxLayout(file_management_content)
        file_management_layout.addWidget(self._build_file_delete_settings_group())
        file_management_layout.addStretch(1)

        slideshow_content = QWidget()
        slideshow_layout = QVBoxLayout(slideshow_content)
        slideshow_layout.addWidget(self._build_slideshow_settings_group())
        slideshow_layout.addStretch(1)

        photo_editorial_content = QWidget()
        photo_editorial_layout = QVBoxLayout(photo_editorial_content)
        photo_editorial_layout.addWidget(
            self._build_photo_editorial_settings_group()
        )
        photo_editorial_layout.addStretch(1)

        tabs = QTabWidget()
        tabs.addTab(self._scroll_widget(general_content), self._tr("general_settings"))
        tabs.addTab(self._scroll_widget(copy_content), self._tr("image_copy_settings"))
        tabs.addTab(
            self._scroll_widget(tweet_text_content),
            self._tr("tweet_text_copy_settings"),
        )
        tabs.addTab(
            self._scroll_widget(file_management_content),
            self._tr("file_management_settings"),
        )
        tabs.addTab(
            self._scroll_widget(slideshow_content),
            self._tr("slideshow_settings"),
        )
        tabs.addTab(
            self._scroll_widget(photo_editorial_content),
            self._tr("photo_editorial_settings"),
        )

        layout = QVBoxLayout(self)
        layout.addWidget(tabs, 1)
        layout.addWidget(buttons)
        self.initial_settings_snapshot = self._settings_snapshot()

    def photo_order(self) -> PhotoOrder:
        return PhotoOrder(self.photo_order_combo.currentData())

    def thumbnail_cache_dir(self) -> Path:
        return Path(self.cache_path_edit.text())

    def _choose_thumbnail_cache(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            self._tr("thumbnail_cache_choose"),
            str(self.thumbnail_cache_dir().parent),
        )
        if selected:
            directory = Path(selected)
            if directory != thumbnail_dir() and directory.name != CUSTOM_CACHE_FOLDER:
                directory = directory / CUSTOM_CACHE_FOLDER
            self._set_thumbnail_cache_dir(directory)

    def _set_thumbnail_cache_dir(self, path: Path) -> None:
        self.cache_path_edit.setText(str(path))
        self.cache_path_edit.setToolTip(str(path))
        self.cache_path_edit.setCursorPosition(0)
        self.move_cache_checkbox.setEnabled(path != self.initial_cache_dir)

    def thumbnail_size(self) -> str:
        return self.thumbnail_size_combo.currentData()

    def thumbnail_generation_mode(self) -> str:
        value = self.thumbnail_generation_combo.currentData()
        return str(value) if value else THUMBNAIL_GENERATION_VISIBLE

    def related_tag_source_category_ids(self) -> list[str]:
        return [
            category_id
            for category_id, checkbox in self.related_category_checkboxes.items()
            if checkbox.isChecked()
        ]

    def folder_list_tag_category_ids(self) -> list[str]:
        return [
            category_id
            for category_id, checkbox in self.folder_list_category_checkboxes.items()
            if checkbox.isChecked()
        ]

    def file_delete_mode(self) -> str:
        value = self.file_delete_mode_combo.currentData()
        return str(value) if value else FILE_DELETE_MODE_TRASH

    def confirm_file_delete(self) -> bool:
        return self.confirm_file_delete_checkbox.isChecked()

    def delete_raw_files_with_images(self) -> bool:
        return self.delete_raw_files_checkbox.isChecked()

    def slideshow_settings(self) -> SlideshowSettings:
        return SlideshowSettings(
            interval_seconds=self.slideshow_interval_spin.value(),
            transition_mode=str(self.slideshow_transition_combo.currentData()),
            loop_enabled=self.slideshow_loop_checkbox.isChecked(),
        )

    def photo_editorial_font_size(self) -> int:
        return self.photo_editorial_font_size_spin.value()

    def copy_behavior_settings(self) -> CopyBehaviorSettings:
        return CopyBehaviorSettings(
            mark_posted_on_copy=self.mark_posted_on_copy_checkbox.isChecked(),
            text_watermark_enabled=self.text_watermark_enabled_checkbox.isChecked(),
            text_watermark_text=self.text_watermark_edit.text(),
            text_watermark_font=self.text_watermark_font_combo.currentFont().family(),
            text_watermark_size=self.text_watermark_size_spin.value(),
            text_watermark_color=self.current_watermark_color,
            text_watermark_opacity=self.text_watermark_opacity_spin.value(),
            text_watermark_outline=self.text_watermark_outline_checkbox.isChecked(),
            text_watermark_outline_size=self.text_watermark_outline_size_spin.value(),
            text_watermark_outline_color=self.current_watermark_outline_color,
            text_watermark_position=str(
                self.text_watermark_position_combo.currentData()
            ),
            image_watermark_enabled=self.image_watermark_enabled_checkbox.isChecked(),
            image_watermark_path=self.image_watermark_path_edit.text().strip(),
            image_watermark_opacity=self.image_watermark_opacity_spin.value(),
            image_watermark_position=str(
                self.image_watermark_position_combo.currentData()
            ),
            date_stamp_enabled=self.date_stamp_enabled_checkbox.isChecked(),
            date_stamp_format=str(self.date_stamp_format_combo.currentData()),
            date_stamp_font=self.date_stamp_font_combo.currentFont().family(),
            date_stamp_size=self.date_stamp_size_spin.value(),
            date_stamp_color=self.current_date_stamp_color,
            date_stamp_opacity=self.date_stamp_opacity_spin.value(),
            date_stamp_outline=self.date_stamp_outline_checkbox.isChecked(),
            date_stamp_outline_size=self.date_stamp_outline_size_spin.value(),
            date_stamp_outline_color=self.current_date_stamp_outline_color,
            date_stamp_position=str(self.date_stamp_position_combo.currentData()),
            resize_enabled=self.resize_enabled_checkbox.isChecked(),
            resize_max_width=self.resize_max_width_spin.value(),
            resize_max_height=self.resize_max_height_spin.value(),
            auto_tag_ids=[
                tag_id
                for tag_id, checkbox in self.copy_tag_checkboxes.items()
                if checkbox.isChecked()
            ],
        )

    def tweet_text_settings(self) -> TweetTextSettings:
        return TweetTextSettings(
            category_ids=self._selected_tweet_category_ids(),
            delimiter_mode=str(self.tweet_delimiter_combo.currentData()),
            custom_delimiter=self.tweet_custom_delimiter_edit.text(),
            date_enabled=self.tweet_date_enabled_checkbox.isChecked(),
            date_position=(
                TWEET_DATE_POSITION_AFTER
                if self.tweet_date_after_radio.isChecked()
                else TWEET_DATE_POSITION_BEFORE
            ),
            date_format=str(self.tweet_date_format_combo.currentData()),
        )

    def _selected_tweet_category_ids(self) -> list[str]:
        category_ids: list[str] = []
        for index in range(self.tweet_category_list.count()):
            item = self.tweet_category_list.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                category_ids.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return category_ids

    def _settings_snapshot(
        self,
    ) -> tuple[
        str,
        str,
        Path,
        PhotoOrder,
        tuple[str, ...],
        tuple[str, ...],
        str,
        bool,
        bool,
        SlideshowSettings,
        int,
        CopyBehaviorSettings,
        TweetTextSettings,
    ]:
        return (
            self.thumbnail_generation_mode(),
            self.thumbnail_size(),
            self.thumbnail_cache_dir(),
            self.photo_order(),
            tuple(self.related_tag_source_category_ids()),
            tuple(self.folder_list_tag_category_ids()),
            self.file_delete_mode(),
            self.confirm_file_delete(),
            self.delete_raw_files_with_images(),
            self.slideshow_settings(),
            self.photo_editorial_font_size(),
            self.copy_behavior_settings(),
            self.tweet_text_settings(),
        )

    def _has_unsaved_changes(self) -> bool:
        return self._settings_snapshot() != self.initial_settings_snapshot

    def _confirm_save_unsaved_changes(self) -> QMessageBox.StandardButton:
        return QMessageBox.question(
            self,
            self._tr("save_settings_changes_title"),
            self._tr("save_settings_changes_message"),
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )

    def _build_thumbnail_settings_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("thumbnail_settings"))
        form = QFormLayout(group)
        form.addRow(self._tr("photo_order"), self.photo_order_combo)
        form.addRow(self._tr("thumbnail_size"), self.thumbnail_size_combo)
        form.addRow(
            self._tr("thumbnail_generation_mode"), self.thumbnail_generation_combo
        )
        path_row = QHBoxLayout()
        path_row.addWidget(self.cache_path_edit, 1)
        browse = QPushButton(self._tr("browse"))
        browse.clicked.connect(self._choose_thumbnail_cache)
        path_row.addWidget(browse)
        reset = QPushButton(self._tr("thumbnail_cache_default"))
        reset.clicked.connect(lambda: self._set_thumbnail_cache_dir(thumbnail_dir()))
        path_row.addWidget(reset)
        form.addRow(self._tr("thumbnail_cache_dir"), path_row)
        hint = QLabel(self._tr("thumbnail_cache_hint", name=CUSTOM_CACHE_FOLDER))
        hint.setWordWrap(True)
        form.addRow("", hint)
        form.addRow(self.move_cache_checkbox)
        return group

    @staticmethod
    def _scroll_widget(widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        return scroll

    def _build_tag_settings_group(
        self,
        related_category_scroll: QScrollArea,
        folder_list_category_scroll: QScrollArea,
    ) -> QGroupBox:
        group = QGroupBox(self._tr("tag_settings"))
        layout = QVBoxLayout(group)
        layout.addWidget(QLabel(self._tr("related_tag_source_categories")))
        layout.addWidget(related_category_scroll)
        layout.addWidget(QLabel(self._tr("folder_list_tag_categories")))
        layout.addWidget(folder_list_category_scroll)
        return group

    def _build_tweet_text_settings_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("tweet_text_settings"))
        layout = QVBoxLayout(group)
        layout.addWidget(QLabel(self._tr("tweet_text_categories")))
        layout.addWidget(self.tweet_category_list)

        order_row = QHBoxLayout()
        order_row.addWidget(QLabel(self._tr("tweet_text_order")))
        order_row.addStretch(1)
        order_row.addWidget(self.tweet_category_up_button)
        order_row.addWidget(self.tweet_category_down_button)
        layout.addLayout(order_row)

        form = QFormLayout()
        form.addRow(self._tr("tweet_text_delimiter"), self.tweet_delimiter_combo)
        form.addRow(
            self._tr("tweet_text_custom_delimiter"),
            self.tweet_custom_delimiter_edit,
        )
        layout.addLayout(form)
        layout.addWidget(self._build_tweet_date_group())
        return group

    def _build_file_delete_settings_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("file_delete_settings"))
        form = QFormLayout(group)
        form.addRow(self._tr("file_delete_mode"), self.file_delete_mode_combo)
        form.addRow("", self.confirm_file_delete_checkbox)
        form.addRow("", self.delete_raw_files_checkbox)
        return group

    def _build_slideshow_settings_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("slideshow_playback_settings"))
        form = QFormLayout(group)
        form.addRow(
            self._tr("slideshow_interval_seconds"),
            self.slideshow_interval_spin,
        )
        form.addRow(
            self._tr("slideshow_transition_mode"),
            self.slideshow_transition_combo,
        )
        form.addRow("", self.slideshow_loop_checkbox)
        return group

    def _build_photo_editorial_settings_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("photo_editorial_editor_settings"))
        form = QFormLayout(group)
        form.addRow(
            self._tr("photo_editorial_editor_font_size"),
            self.photo_editorial_font_size_spin,
        )
        return group

    def _build_copy_behavior_group(self, auto_tag_scroll: QScrollArea) -> QGroupBox:
        group = QGroupBox(self._tr("copy_behavior_settings"))
        layout = QVBoxLayout(group)
        preview_row = QHBoxLayout()
        preview_row.addWidget(self.copy_preview_button)
        preview_row.addStretch(1)
        layout.addLayout(preview_row)
        layout.addWidget(self._build_text_watermark_group())
        layout.addWidget(self._build_image_watermark_group())
        layout.addWidget(self._build_date_stamp_group())
        layout.addWidget(self._build_resize_group())
        layout.addWidget(self.mark_posted_on_copy_checkbox)
        layout.addWidget(self._build_auto_tags_group(auto_tag_scroll))
        return group

    def _build_text_watermark_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("text_watermark"))
        form = QFormLayout(group)
        form.addRow("", self.text_watermark_enabled_checkbox)
        form.addRow(self._tr("watermark_text"), self.text_watermark_edit)
        form.addRow(self._tr("font"), self.text_watermark_font_combo)
        form.addRow(self._tr("size"), self.text_watermark_size_spin)
        form.addRow(self._tr("color"), self.text_watermark_color_button)
        form.addRow(self._tr("opacity"), self.text_watermark_opacity_spin)
        form.addRow(self._tr("outline"), self.text_watermark_outline_checkbox)
        form.addRow(self._tr("outline_size"), self.text_watermark_outline_size_spin)
        form.addRow(self._tr("outline_color"), self.text_watermark_outline_color_button)
        form.addRow(self._tr("position"), self.text_watermark_position_combo)
        return group

    def _build_image_watermark_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("image_watermark"))
        form = QFormLayout(group)
        path_row = QHBoxLayout()
        path_row.addWidget(self.image_watermark_path_edit, 1)
        path_row.addWidget(self.image_watermark_browse_button)
        form.addRow("", self.image_watermark_enabled_checkbox)
        form.addRow(self._tr("image_path"), path_row)
        form.addRow(self._tr("opacity"), self.image_watermark_opacity_spin)
        form.addRow(self._tr("position"), self.image_watermark_position_combo)
        return group

    def _build_tweet_date_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("tweet_date"))
        form = QFormLayout(group)
        position_row = QHBoxLayout()
        position_row.addWidget(self.tweet_date_before_radio)
        position_row.addWidget(self.tweet_date_after_radio)
        position_row.addStretch(1)
        form.addRow("", self.tweet_date_enabled_checkbox)
        form.addRow(self._tr("tweet_date_position"), position_row)
        form.addRow(self._tr("date_format"), self.tweet_date_format_combo)
        return group

    def _build_date_stamp_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("date_stamp"))
        form = QFormLayout(group)
        form.addRow("", self.date_stamp_enabled_checkbox)
        form.addRow(self._tr("date_format"), self.date_stamp_format_combo)
        form.addRow(self._tr("font"), self.date_stamp_font_combo)
        form.addRow(self._tr("size"), self.date_stamp_size_spin)
        form.addRow(self._tr("color"), self.date_stamp_color_button)
        form.addRow(self._tr("opacity"), self.date_stamp_opacity_spin)
        form.addRow(self._tr("outline"), self.date_stamp_outline_checkbox)
        form.addRow(self._tr("outline_size"), self.date_stamp_outline_size_spin)
        form.addRow(self._tr("outline_color"), self.date_stamp_outline_color_button)
        form.addRow(self._tr("position"), self.date_stamp_position_combo)
        return group

    def _build_resize_group(self) -> QGroupBox:
        group = QGroupBox(self._tr("resize_on_copy"))
        form = QFormLayout(group)
        resize_note = QLabel(self._tr("resize_keeps_aspect"))
        resize_note.setWordWrap(True)
        form.addRow("", self.resize_enabled_checkbox)
        form.addRow("", resize_note)
        form.addRow(self._tr("max_width"), self.resize_max_width_spin)
        form.addRow(self._tr("max_height"), self.resize_max_height_spin)
        return group

    def _build_auto_tags_group(self, auto_tag_scroll: QScrollArea) -> QGroupBox:
        group = QGroupBox(self._tr("auto_tags_on_copy"))
        layout = QVBoxLayout(group)
        layout.addWidget(auto_tag_scroll)
        return group

    def _choose_watermark_color(self) -> None:
        color = QColorDialog.getColor(
            QColor(self.current_watermark_color),
            self,
            self._tr("choose_watermark_color"),
        )
        if color.isValid():
            self.current_watermark_color = color.name()
            self._apply_watermark_color_button()

    def _choose_watermark_outline_color(self) -> None:
        color = QColorDialog.getColor(
            QColor(self.current_watermark_outline_color),
            self,
            self._tr("choose_watermark_color"),
        )
        if color.isValid():
            self.current_watermark_outline_color = color.name()
            self._apply_watermark_outline_color_button()

    def _choose_date_stamp_color(self) -> None:
        color = QColorDialog.getColor(
            QColor(self.current_date_stamp_color),
            self,
            self._tr("choose_date_stamp_color"),
        )
        if color.isValid():
            self.current_date_stamp_color = color.name()
            self._apply_date_stamp_color_button()

    def _choose_date_stamp_outline_color(self) -> None:
        color = QColorDialog.getColor(
            QColor(self.current_date_stamp_outline_color),
            self,
            self._tr("choose_date_stamp_color"),
        )
        if color.isValid():
            self.current_date_stamp_outline_color = color.name()
            self._apply_date_stamp_outline_color_button()

    def _choose_watermark_image(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            self._tr("choose_watermark_image"),
            self.image_watermark_path_edit.text(),
            self._tr("image_file_filter"),
        )
        if path:
            self.image_watermark_path_edit.setText(path)

    def _apply_watermark_color_button(self) -> None:
        self.text_watermark_color_button.setText(self.current_watermark_color)
        self.text_watermark_color_button.setStyleSheet(
            f"background: {self.current_watermark_color};"
            f"color: {_readable_text_color(QColor(self.current_watermark_color))};"
        )

    def _apply_watermark_outline_color_button(self) -> None:
        self.text_watermark_outline_color_button.setText(
            self.current_watermark_outline_color
        )
        self.text_watermark_outline_color_button.setStyleSheet(
            f"background: {self.current_watermark_outline_color};"
            "color: "
            f"{_readable_text_color(QColor(self.current_watermark_outline_color))};"
        )

    def _apply_date_stamp_color_button(self) -> None:
        self.date_stamp_color_button.setText(self.current_date_stamp_color)
        self.date_stamp_color_button.setStyleSheet(
            f"background: {self.current_date_stamp_color};"
            f"color: {_readable_text_color(QColor(self.current_date_stamp_color))};"
        )

    def _apply_date_stamp_outline_color_button(self) -> None:
        self.date_stamp_outline_color_button.setText(
            self.current_date_stamp_outline_color
        )
        self.date_stamp_outline_color_button.setStyleSheet(
            f"background: {self.current_date_stamp_outline_color};"
            "color: "
            f"{_readable_text_color(QColor(self.current_date_stamp_outline_color))};"
        )

    def _update_text_watermark_outline_controls(self) -> None:
        enabled = self.text_watermark_outline_checkbox.isChecked()
        self.text_watermark_outline_size_spin.setEnabled(enabled)
        self.text_watermark_outline_color_button.setEnabled(enabled)

    def _update_date_stamp_outline_controls(self) -> None:
        enabled = self.date_stamp_outline_checkbox.isChecked()
        self.date_stamp_outline_size_spin.setEnabled(enabled)
        self.date_stamp_outline_color_button.setEnabled(enabled)

    def _update_tweet_custom_delimiter_control(self) -> None:
        self.tweet_custom_delimiter_edit.setEnabled(
            self.tweet_delimiter_combo.currentData() == TWEET_TEXT_DELIMITER_CUSTOM
        )

    def _move_tweet_category_item(self, offset: int) -> None:
        current_row = self.tweet_category_list.currentRow()
        target_row = current_row + offset
        if current_row < 0 or not 0 <= target_row < self.tweet_category_list.count():
            return
        item = self.tweet_category_list.takeItem(current_row)
        self.tweet_category_list.insertItem(target_row, item)
        self.tweet_category_list.setCurrentRow(target_row)

    @staticmethod
    def _ordered_tweet_category_ids(
        categories: list[TagCategory],
        configured_category_ids: list[str],
    ) -> list[str]:
        valid_category_ids = {category.id for category in categories}
        ordered = [
            category_id
            for category_id in configured_category_ids
            if category_id in valid_category_ids
        ]
        ordered.extend(
            category.id for category in categories if category.id not in ordered
        )
        return ordered

    @staticmethod
    def _make_spinbox(minimum: int, maximum: int, value: int) -> QSpinBox:
        spinbox = NoWheelSpinBox()
        spinbox.setRange(minimum, maximum)
        spinbox.setValue(max(minimum, min(maximum, value)))
        return spinbox

    def _make_watermark_position_combo(self, position: str) -> QComboBox:
        combo = QComboBox()
        for value, label_key in (
            (WATERMARK_POSITION_TOP_LEFT, "position_top_left"),
            (WATERMARK_POSITION_TOP_RIGHT, "position_top_right"),
            (WATERMARK_POSITION_BOTTOM_LEFT, "position_bottom_left"),
            (WATERMARK_POSITION_BOTTOM_RIGHT, "position_bottom_right"),
        ):
            combo.addItem(self._tr(label_key), value)
        index = combo.findData(position)
        if index < 0:
            index = combo.findData(WATERMARK_POSITION_TOP_LEFT)
        combo.setCurrentIndex(index)
        return combo

    @staticmethod
    def _tag_display_name(tag: Tag, categories: list[TagCategory]) -> str:
        category = next(
            (category for category in categories if category.id == tag.category_id),
            None,
        )
        if category is None:
            return tag.name
        return f"{category.name}: {tag.name}"

    def _show_copy_behavior_preview(self) -> None:
        if self.copy_preview_image_path is None:
            return
        preview_image = self.copy_preview_renderer(
            self.copy_preview_image_path,
            self.copy_behavior_settings(),
        )
        if self.copy_preview_window is None:
            self.copy_preview_window = CopyBehaviorPreviewWindow(
                self._tr("copy_preview_title"),
                self,
            )
            self.copy_preview_window.destroyed.connect(
                self._on_copy_preview_window_destroyed
            )
        self._set_copy_preview_image(preview_image)
        self.copy_preview_window.show()
        self.copy_preview_window.raise_()

    def _set_copy_preview_image(self, preview_image: QImage) -> None:
        if self.copy_preview_window is None:
            return
        if preview_image.isNull():
            self.copy_preview_window.set_unavailable(
                self._tr("copy_preview_unavailable")
            )
        else:
            self.copy_preview_window.set_image(preview_image)

    def _refresh_copy_behavior_preview(self) -> None:
        if self.copy_preview_window is None or self.copy_preview_image_path is None:
            return
        self._set_copy_preview_image(
            self.copy_preview_renderer(
                self.copy_preview_image_path,
                self.copy_behavior_settings(),
            )
        )

    def _on_copy_preview_window_destroyed(self, *_args: object) -> None:
        self.copy_preview_window = None

    def done(self, result: int) -> None:
        if result == QDialog.DialogCode.Rejected and self._has_unsaved_changes():
            choice = self._confirm_save_unsaved_changes()
            if choice == QMessageBox.StandardButton.Cancel:
                return
            if choice == QMessageBox.StandardButton.Yes:
                result = QDialog.DialogCode.Accepted

        self._close_copy_preview_window()
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        super().closeEvent(event)

    def _close_copy_preview_window(self) -> None:
        if self.copy_preview_window is not None:
            preview_window = self.copy_preview_window
            self.copy_preview_window = None
            preview_window.close()

    def _tr(self, key: str, **values: object) -> str:
        text = TRANSLATIONS.get(self.language, TRANSLATIONS["en"]).get(
            key, TRANSLATIONS["en"].get(key, key)
        )
        return text.format(**values) if values else text


class CopyBehaviorPreviewLabel(QLabel):
    def __init__(self) -> None:
        super().__init__()
        self._image: QImage | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(360, 260)
        self.setStyleSheet("background: #202124; color: #d7dce2;")

    def set_image(self, image: QImage) -> None:
        self._image = QImage(image)
        self.setText("")
        self._fit_image()

    def set_unavailable(self, text: str) -> None:
        self._image = None
        self.setPixmap(QPixmap())
        self.setText(text)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_image()

    def _fit_image(self) -> None:
        if self._image is None or self._image.isNull():
            return
        pixmap = QPixmap.fromImage(self._image).scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.setPixmap(pixmap)


class CopyBehaviorPreviewWindow(QMainWindow):
    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(900, 650)
        self.preview = CopyBehaviorPreviewLabel()
        self.setCentralWidget(self.preview)

    def set_image(self, image: QImage) -> None:
        self.preview.set_image(image)

    def set_unavailable(self, text: str) -> None:
        self.preview.set_unavailable(text)


class PhotoNameDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        # Qt otherwise switches from Text to HighlightedText on selection.
        brush = index.data(Qt.ItemDataRole.ForegroundRole)
        if isinstance(brush, QBrush):
            option.palette.setBrush(QPalette.ColorRole.HighlightedText, brush)


class FileListWidget(QListWidget):
    delete_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._range_selection_anchor_row: int | None = None
        self._handled_shift_click = False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and item is not None:
            row = self.row(item)
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                keep_existing = bool(
                    event.modifiers() & Qt.KeyboardModifier.ControlModifier
                )
                self._select_contiguous_range(row, keep_existing=keep_existing)
                self._handled_shift_click = True
                event.accept()
                return
            self._range_selection_anchor_row = row

        self._handled_shift_click = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._handled_shift_click:
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._handled_shift_click:
            self._handled_shift_click = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Delete:
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def _select_contiguous_range(self, target_row: int, keep_existing: bool) -> None:
        anchor_row = self._range_selection_anchor_row
        if anchor_row is None or not 0 <= anchor_row < self.count():
            current = self.currentRow()
            anchor_row = current if current >= 0 else target_row

        start_row = min(anchor_row, target_row)
        end_row = max(anchor_row, target_row)
        if not keep_existing:
            self.clearSelection()
        for row in range(start_row, end_row + 1):
            item = self.item(row)
            if item is not None:
                item.setSelected(True)
        target_item = self.item(target_row)
        if target_item is not None:
            self.setCurrentItem(target_item, QItemSelectionModel.SelectionFlag.NoUpdate)

    def reset_range_selection_anchor(self) -> None:
        self._range_selection_anchor_row = None
        self._handled_shift_click = False


def _readable_text_color(color: QColor) -> str:
    luminance = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return "#111827" if luminance >= 150 else "#ffffff"


def _chip_border_color(color: QColor, text_color: str) -> str:
    if text_color == "#ffffff":
        lighter = color.lighter(135)
        return lighter.name()
    darker = color.darker(145)
    return darker.name()


class RawDeleteProgressDialog(QDialog):
    """Keep the modal guard until the worker finishes the in-flight removal."""

    def __init__(self, parent: QWidget, cancel: Event) -> None:
        super().__init__(parent)
        self.cancel = cancel

    def reject(self) -> None:
        self.cancel.set()


class BulkTagProgressDialog(QDialog):
    def __init__(self, label: str, total: int, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(label)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.progress = QProgressBar()
        self.progress.setRange(0, total)
        self.progress.setValue(0)
        self.progress.setFormat("%v / %m (%p%)")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(label))
        layout.addWidget(self.progress)

    def reject(self) -> None:
        # The transaction is atomic and finishes on its worker; do not
        # dismiss the progress dialog while it is still writing.
        pass


class ThumbnailCacheProgressDialog(QDialog):
    progress = Signal(int, int)
    completed = Signal()

    def __init__(self, parent: MainWindow) -> None:
        super().__init__(parent)
        self.setWindowTitle(parent._tr("thumbnail_cache_dir"))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.cancel_requested = Event()
        self.label = QLabel(parent._tr("thumbnail_cache_progress"))
        self.finishing_text = parent._tr("thumbnail_cache_finalizing")
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.cancel_button = QPushButton(parent._tr("thumbnail_cache_cancel"))
        self.cancel_button.clicked.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        layout.addWidget(self.cancel_button, alignment=Qt.AlignmentFlag.AlignRight)
        self.progress.connect(self._update_progress, Qt.ConnectionType.QueuedConnection)
        self.completed.connect(self.accept, Qt.ConnectionType.QueuedConnection)

    def _update_progress(self, done: int, total: int) -> None:
        if done >= total:
            self.cancel_button.setEnabled(False)
            self.label.setText(self.finishing_text)
        self.bar.setRange(0, 2 * total)
        self.bar.setValue(done)

    def reject(self) -> None:
        # Escape requests rollback; do not release the main window until it ends.
        if self.cancel_button.isEnabled():
            self.cancel_requested.set()
            self.cancel_button.setEnabled(False)


class MainWindow(QMainWindow):
    thumbnail_worker_done = Signal()
    analysis_done = Signal()
    bulk_tag_progress = Signal(int)
    bulk_tag_done = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.resize(1280, 820)

        self.settings = AppSettings()
        self.language = self.settings.language()
        self.thumbnail_generation_mode = self.settings.thumbnail_generation_mode()
        self.tag_store = TagStore(self.settings.tag_database_path())
        self.related_tag_source_category_ids = (
            self.settings.related_tag_source_category_ids()
        )
        self.folder_list_tag_category_ids = (
            self.settings.folder_list_tag_category_ids()
        )
        self.roots = self.settings.root_folders()
        self.bulk_tag_executor = ThreadPoolExecutor(max_workers=1)
        self.bulk_tag_dialog: BulkTagProgressDialog | None = None
        self.bulk_tag_name = ""
        self.bulk_tag_progress.connect(
            self._update_bulk_tag_progress, Qt.ConnectionType.QueuedConnection
        )
        self.bulk_tag_done.connect(
            self._finish_bulk_tags, Qt.ConnectionType.QueuedConnection
        )
        self.thumbnail_executor = ThreadPoolExecutor(max_workers=THUMBNAIL_WORKER_COUNT)
        self.analysis_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis")
        self.analysis_job: AnalysisJob | None = None
        self.analysis_profile = None
        self.samples: dict[Path, Sample | None] = {}
        self.raw_scan_cancel: Event | None = None
        self.analysis_cancel = Event()
        self.analysis_future: Future | None = None
        self.analysis_timer = self._thumbnail_timer(100, self._collect_analysis)
        self.analysis_done.connect(self._collect_analysis, Qt.ConnectionType.QueuedConnection)
        self.images: list[ImageFile] = []
        self.file_items_by_path: dict[str, QListWidgetItem] = {}
        self.include_filter_tag_ids: list[str] = []
        self.exclude_filter_tag_ids: list[str] = []
        self.include_filter_statuses: set[str] = set()
        self.exclude_filter_statuses: set[str] = set()
        self.raw_developed_filter_cache: dict[str, bool] = {}
        self.raw_development_raw_paths_by_source: dict[str, tuple[Path, ...]] | None = (
            None
        )
        self.current_folder: Path | None = None
        self.restore_selected_image_path = self.settings.selected_image_path()
        self.thumbnail_size = self.settings.thumbnail_size()
        self.thumbnail_cache = ThumbnailCache(
            QSize(*THUMBNAIL_SIZES[self.thumbnail_size]),
            self.settings.thumbnail_cache_dir(),
        )
        self.internal_dirs = internal_directories(
            self.thumbnail_cache.cache_dir, self.settings.thumbnail_cache_history()
        )
        self.thumbnail_cache_changing = False
        # The background queue is FIFO; viewport priority is replaced on scroll.
        self.thumbnail_queue: OrderedDict[Path, None] = OrderedDict()
        self.thumbnail_priority_queue: OrderedDict[Path, None] = OrderedDict()
        self.thumbnail_futures: dict[Future, tuple[Path, bool]] = {}
        self.thumbnail_ignored_futures: set[Future] = set()
        self.thumbnail_finished_paths: set[Path] = set()
        self.thumbnail_failed_paths: set[Path] = set()
        self.thumbnail_visible_paths: set[Path] = set()
        self.thumbnail_decoded_images: OrderedDict[Path, tuple[str, QImage]] = OrderedDict()
        self.thumbnail_closing = False
        self.thumbnail_applied_paths_by_source: dict[str, str | None] = {}
        self.thumbnail_icon_cache: OrderedDict[
            tuple[str, str, tuple[str, ...], bool, bool], QIcon
        ] = OrderedDict()
        self.folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self.thumbnail_scroll_direction = 0
        self.thumbnail_last_scroll_value = 0
        self.related_tag_candidates_cache: list[Tag] | None = None
        self.thumbnail_worker_done.connect(
            self._collect_thumbnail_futures, Qt.ConnectionType.QueuedConnection
        )
        self.thumbnail_visible_priority_timer = self._thumbnail_timer(
            THUMBNAIL_VIEWPORT_INTERVAL_MS, self._prioritize_visible_thumbnails
        )
        self.thumbnail_scroll_idle_timer = self._thumbnail_timer(
            THUMBNAIL_SCROLL_IDLE_MS, self._prioritize_visible_thumbnails
        )
        self.thumbnail_apply_timer = self._thumbnail_timer(
            THUMBNAIL_ICON_BATCH_MS, self._apply_visible_thumbnail_icons
        )
        self.thumbnail_queue_save_timer = self._thumbnail_timer(
            THUMBNAIL_QUEUE_SAVE_MS, self._save_pending_thumbnails
        )
        self.preview_window: PreviewWindow | None = None
        self.slideshow_window: SlideshowWindow | None = None
        self.photo_editorial_window: PhotoEditorialWindow | None = None
        self.image_editor_windows: dict[Path, ImageEditorWindow] = {}
        self.raw_development_windows: list[RawDevelopmentWindow] = []
        self.placeholder_icon = QIcon(self._make_placeholder_thumbnail())
        self.folder_label = QLabel()
        self.tag_filter_label = QLabel()
        self.include_status_filter_group = QGroupBox()
        self.exclude_status_filter_group = QGroupBox()
        self.include_filter_label = QLabel()
        self.exclude_filter_label = QLabel()
        self.tags_label = QLabel()
        self.information_label = QLabel()
        self.favorite_checkbox = QCheckBox()
        self.favorite_checkbox.toggled.connect(self._set_favorite_for_target_images)
        self.posted_checkbox = QCheckBox()
        self.posted_checkbox.toggled.connect(self._set_posted_for_target_images)
        self.add_folder_button = QPushButton()
        self.remove_folder_button = QPushButton()
        self.copy_image_button = QPushButton()
        self.copy_image_button.clicked.connect(self._copy_current_image_to_clipboard)
        self.image_edit_button = QPushButton()
        self.image_edit_button.clicked.connect(self._open_image_editor_for_current_image)
        self.copy_tweet_text_button = QPushButton()
        self.copy_tweet_text_button.clicked.connect(self._copy_tweet_text_to_clipboard)
        self.open_tweet_button = QPushButton()
        self.open_tweet_button.clicked.connect(self._open_tweet_composer)
        self.raw_develop_button = QPushButton()
        self.raw_develop_button.clicked.connect(
            self._open_raw_development_for_current_image
        )

        self.folder_tree = QTreeWidget()
        self.folder_tree.setColumnCount(2)
        self.folder_tree.setHeaderHidden(True)
        self.folder_tree.header().setSectionResizeMode(
            0,
            QHeaderView.ResizeMode.Stretch,
        )
        self.folder_tree.header().setSectionResizeMode(
            1,
            QHeaderView.ResizeMode.Fixed,
        )
        self.folder_tree.setColumnWidth(1, FOLDER_TAG_COLUMN_WIDTH)
        self.folder_tree.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.folder_tree.currentItemChanged.connect(self._on_current_folder_changed)
        self.folder_tree.itemExpanded.connect(self._load_tree_item_children)
        self.folder_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.folder_tree.customContextMenuRequested.connect(
            self._open_folder_context_menu
        )

        self.file_list = FileListWidget()
        self.file_list.setItemDelegate(PhotoNameDelegate(self.file_list))
        palette = self.file_list.palette()
        palette.setColor(QPalette.ColorRole.Text, QColor("#1f2933"))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#001f33"))
        self.file_list.setPalette(palette)
        self.file_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.file_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.file_list.setMovement(QListWidget.Movement.Static)
        self.file_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.file_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self._update_thumbnail_geometry()
        self.file_list.setSpacing(8)
        self.file_list.setUniformItemSizes(True)
        self.file_list.setStyleSheet(
            """
            QListWidget {
                background: #ffffff;
                outline: 0;
            }
            QListWidget::item {
                border: 3px solid transparent;
                border-radius: 4px;
                padding: 6px;
            }
            QListWidget::item:selected {
                background: #d9ecff;
                border: 3px solid #0078d4;
            }
            QListWidget::item:selected:active,
            QListWidget::item:selected:!active {
                background: #d9ecff;
                border: 3px solid #0078d4;
            }
            QListWidget::item:hover {
                background: #eef6ff;
                border: 3px solid #8cc8ff;
            }
            """
        )
        self.file_list.currentItemChanged.connect(self._on_current_file_changed)
        self.file_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.file_list.customContextMenuRequested.connect(self._open_file_context_menu)
        self.file_list.delete_requested.connect(self._delete_selected_images)
        self.file_list.verticalScrollBar().valueChanged.connect(
            self._schedule_visible_thumbnail_priority
        )

        self.include_filter_combo = QComboBox()
        self.include_filter_combo.setMinimumWidth(180)
        self.include_filter_combo.activated.connect(self._add_include_filter_tag)
        self.exclude_filter_combo = QComboBox()
        self.exclude_filter_combo.setMinimumWidth(180)
        self.exclude_filter_combo.activated.connect(self._add_exclude_filter_tag)
        self.clear_include_filter_button = QPushButton()
        self.clear_include_filter_button.clicked.connect(
            self._clear_include_filter_tags
        )
        self.clear_exclude_filter_button = QPushButton()
        self.clear_exclude_filter_button.clicked.connect(
            self._clear_exclude_filter_tags
        )
        self.clear_all_filter_button = QPushButton()
        self.clear_all_filter_button.clicked.connect(self._clear_all_filter_tags)
        self.similar_checkbox = QCheckBox()
        self.bright_checkbox = QCheckBox()
        self.brightness = NoWheelSpinBox()
        self.brightness.setRange(0, 255)
        self.brightness.setValue(160)
        self.brightness.setKeyboardTracking(False)
        self.brightness.setEnabled(False)
        self.analysis_label = QLabel()
        self.bright_checkbox.toggled.connect(self.brightness.setEnabled)
        self.bright_checkbox.toggled.connect(self._change_brightness)
        self.similar_checkbox.toggled.connect(self._change_analysis)
        self.brightness.valueChanged.connect(self._apply_brightness)
        self.raw_developed_filter_checkbox = QCheckBox()
        self.raw_developed_filter_checkbox.toggled.connect(
            self._toggle_raw_developed_filter
        )
        self.ignore_folder_structure_filter_checkbox = QCheckBox()
        self.ignore_folder_structure_filter_checkbox.toggled.connect(
            self._toggle_ignore_folder_structure_filter
        )
        self.include_favorite_filter_checkbox = QCheckBox()
        self.include_favorite_filter_checkbox.toggled.connect(
            lambda checked: self._set_status_filter(
                self.include_filter_statuses,
                self.exclude_filter_statuses,
                STATUS_FILTER_FAVORITE,
                checked,
            )
        )
        self.include_posted_filter_checkbox = QCheckBox()
        self.include_posted_filter_checkbox.toggled.connect(
            lambda checked: self._set_status_filter(
                self.include_filter_statuses,
                self.exclude_filter_statuses,
                STATUS_FILTER_POSTED,
                checked,
            )
        )
        self.exclude_favorite_filter_checkbox = QCheckBox()
        self.exclude_favorite_filter_checkbox.toggled.connect(
            lambda checked: self._set_status_filter(
                self.exclude_filter_statuses,
                self.include_filter_statuses,
                STATUS_FILTER_FAVORITE,
                checked,
            )
        )
        self.exclude_posted_filter_checkbox = QCheckBox()
        self.exclude_posted_filter_checkbox.toggled.connect(
            lambda checked: self._set_status_filter(
                self.exclude_filter_statuses,
                self.include_filter_statuses,
                STATUS_FILTER_POSTED,
                checked,
            )
        )
        self.include_filter_chip_container = QWidget()
        self.include_filter_chip_layout = FlowLayout(
            self.include_filter_chip_container,
            margin=2,
            spacing=4,
        )
        self.exclude_filter_chip_container = QWidget()
        self.exclude_filter_chip_layout = FlowLayout(
            self.exclude_filter_chip_container,
            margin=2,
            spacing=4,
        )

        self.preview = ImagePreviewLabel()
        self.preview.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.preview.customContextMenuRequested.connect(
            lambda position: self._open_preview_context_menu(
                self.preview.mapToGlobal(position)
            )
        )
        self.preview.navigate_requested.connect(self._move_current_file)
        self.tag_chip_scroll = QScrollArea()
        self.tag_chip_scroll.setWidgetResizable(True)
        self.tag_chip_scroll.setMinimumHeight(52)
        self.tag_chip_scroll.setMaximumHeight(116)
        self.tag_chip_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.tag_chip_scroll.setStyleSheet(
            """
            QScrollArea {
                background: #ffffff;
                border: 1px solid #d0d5dd;
                border-radius: 4px;
            }
            """
        )
        self.tag_chip_container = QWidget()
        self.tag_chip_layout = FlowLayout(self.tag_chip_container, margin=6, spacing=6)
        self.tag_chip_scroll.setWidget(self.tag_chip_container)
        self.add_related_tag_combo = QComboBox()
        self.add_related_tag_combo.setMinimumWidth(180)
        self.add_related_tag_combo.activated.connect(
            self._add_selected_related_tag_to_current_image
        )
        self.add_tag_combo = QComboBox()
        self.add_tag_combo.setMinimumWidth(180)
        self.add_tag_combo.activated.connect(self._add_selected_tag_to_current_image)
        self.info_table = QTableWidget(0, 2)
        self.info_table.verticalHeader().hide()
        self.info_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.info_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.info_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.info_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)

        self.status = QLabel()
        self.status.setWordWrap(False)
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.status.setFixedHeight(
            self.status.fontMetrics().height() + STATUS_BAR_VERTICAL_PADDING
        )
        self.status.setAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )

        self._build_ui()
        self._retranslate_ui()
        self._refresh_folder_tree()
        self._resume_pending_thumbnails()

    def _build_ui(self) -> None:
        self._build_menu_bar()

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(8, 8, 8, 8)
        left_layout.addWidget(self.folder_label)
        left_layout.addWidget(self.folder_tree)

        button_row = QHBoxLayout()
        self.add_folder_button.clicked.connect(self.add_root_folder)
        self.remove_folder_button.clicked.connect(self.remove_selected_root)
        button_row.addWidget(self.add_folder_button)
        button_row.addWidget(self.remove_folder_button)
        left_layout.addLayout(button_row)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 8, 8, 8)
        right_layout.addWidget(self.preview, 3)
        copy_row = QHBoxLayout()
        copy_row.addStretch(1)
        copy_row.addWidget(self.copy_image_button)
        copy_row.addWidget(self.image_edit_button)
        copy_row.addWidget(self.copy_tweet_text_button)
        copy_row.addWidget(self.open_tweet_button)
        copy_row.addWidget(self.raw_develop_button)
        right_layout.addLayout(copy_row)
        status_row = QHBoxLayout()
        status_row.addWidget(self.favorite_checkbox)
        status_row.addWidget(self.posted_checkbox)
        status_row.addStretch(1)
        right_layout.addLayout(status_row)
        right_layout.addWidget(self.tags_label)
        related_tag_control_row = QHBoxLayout()
        related_tag_control_row.addWidget(self.add_related_tag_combo, 1)
        right_layout.addLayout(related_tag_control_row)
        tag_control_row = QHBoxLayout()
        tag_control_row.addWidget(self.add_tag_combo, 1)
        right_layout.addLayout(tag_control_row)
        right_layout.addWidget(self.tag_chip_scroll)
        right_layout.addWidget(self.information_label)
        right_layout.addWidget(self.info_table, 2)

        file_panel = QWidget()
        file_layout = QVBoxLayout(file_panel)
        file_layout.setContentsMargins(0, 0, 0, 0)
        file_layout.setSpacing(6)

        filter_panel = QWidget()
        filter_layout = QVBoxLayout(filter_panel)
        filter_layout.setContentsMargins(6, 6, 6, 2)
        filter_layout.setSpacing(4)
        filter_layout.addWidget(self.tag_filter_label)

        status_filter_row = QHBoxLayout()
        status_filter_row.setSpacing(6)
        include_status_layout = QHBoxLayout(self.include_status_filter_group)
        include_status_layout.setContentsMargins(8, 4, 8, 6)
        include_status_layout.addWidget(self.include_favorite_filter_checkbox)
        include_status_layout.addWidget(self.include_posted_filter_checkbox)
        include_status_layout.addStretch(1)
        exclude_status_layout = QHBoxLayout(self.exclude_status_filter_group)
        exclude_status_layout.setContentsMargins(8, 4, 8, 6)
        exclude_status_layout.addWidget(self.exclude_favorite_filter_checkbox)
        exclude_status_layout.addWidget(self.exclude_posted_filter_checkbox)
        exclude_status_layout.addStretch(1)
        status_filter_row.addWidget(self.include_status_filter_group, 1)
        status_filter_row.addWidget(self.exclude_status_filter_group, 1)
        filter_layout.addLayout(status_filter_row)

        include_row = QHBoxLayout()
        include_row.addWidget(self.include_filter_label)
        include_row.addWidget(self.include_filter_combo, 1)
        include_row.addWidget(self.clear_include_filter_button)
        filter_layout.addLayout(include_row)
        filter_layout.addWidget(self.include_filter_chip_container)

        exclude_row = QHBoxLayout()
        exclude_row.addWidget(self.exclude_filter_label)
        exclude_row.addWidget(self.exclude_filter_combo, 1)
        exclude_row.addWidget(self.clear_exclude_filter_button)
        exclude_row.addWidget(self.clear_all_filter_button)
        filter_layout.addLayout(exclude_row)
        filter_layout.addWidget(self.exclude_filter_chip_container)
        structure_filter_row = QHBoxLayout()
        structure_filter_row.setSpacing(10)
        structure_filter_row.addWidget(self.raw_developed_filter_checkbox)
        structure_filter_row.addWidget(self.ignore_folder_structure_filter_checkbox)
        structure_filter_row.addStretch(1)
        filter_layout.addLayout(structure_filter_row)

        analysis_row = QHBoxLayout()
        analysis_row.addWidget(self.similar_checkbox)
        analysis_row.addWidget(self.bright_checkbox)
        analysis_row.addWidget(self.brightness)
        analysis_row.addWidget(self.analysis_label)
        analysis_row.addStretch()
        filter_layout.addLayout(analysis_row)
        file_layout.addWidget(filter_panel)
        file_layout.addWidget(self.file_list, 1)

        self.center_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.center_splitter.addWidget(file_panel)
        self.center_splitter.addWidget(right_panel)
        self.center_splitter.setSizes([720, 420])

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(left_panel)
        self.main_splitter.addWidget(self.center_splitter)
        self.main_splitter.setSizes([260, 1000])

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.main_splitter)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status, 1)
        self.mobile_indicator = QPushButton()
        self.mobile_indicator.clicked.connect(self.mobile_dialog.exec)
        self.mobile_dialog.sharing_changed.connect(self._refresh_mobile_status)
        status_row.addWidget(self.mobile_indicator)
        layout.addLayout(status_row)
        self.setCentralWidget(root)
        self._reload_add_tag_combo()
        self._reload_filter_tag_combos()
        self._refresh_filter_chips()
        self._refresh_current_image_tags()
        self._restore_window_layout()

    def _build_menu_bar(self) -> None:
        self.file_menu = self.menuBar().addMenu("")
        self.image_edit_action = QAction(self)
        self.image_edit_action.triggered.connect(
            lambda _checked=False: self._open_image_editor_for_current_image()
        )
        self.file_menu.addAction(self.image_edit_action)
        self.photo_editorial_action = QAction(self)
        self.photo_editorial_action.triggered.connect(
            lambda _checked=False: self.open_photo_editorial()
        )
        self.file_menu.addAction(self.photo_editorial_action)
        self.file_menu.addSeparator()
        self.settings_action = QAction(self)
        self.settings_action.triggered.connect(self.open_settings)
        self.file_menu.addAction(self.settings_action)
        self.mobile_dialog = MobileDialog(self)
        self.mobile_action = self.file_menu.addAction(self._tr("mobile"))
        self.mobile_action.triggered.connect(self.mobile_dialog.exec)
        self.file_menu.addSeparator()
        self.exit_action = QAction(self)
        self.exit_action.triggered.connect(self.close)
        self.file_menu.addAction(self.exit_action)

        self.view_menu = self.menuBar().addMenu("")
        self.preview_window_action = QAction(self)
        self.preview_window_action.triggered.connect(self.open_preview_window)
        self.view_menu.addAction(self.preview_window_action)
        self.slideshow_action = QAction(self)
        self.slideshow_action.setShortcut("F5")
        self.slideshow_action.triggered.connect(self.start_slideshow_from_main_window)
        self.view_menu.addAction(self.slideshow_action)
        self.view_menu.addSeparator()
        self.thumbnail_size_menu = self.view_menu.addMenu("")
        self.thumbnail_size_group = QActionGroup(self)
        for key in THUMBNAIL_SIZES:
            action = self.thumbnail_size_menu.addAction("")
            action.setCheckable(True)
            action.setData(key)
            self.thumbnail_size_group.addAction(action)
        self.thumbnail_size_group.triggered.connect(
            lambda action: self._apply_thumbnail_settings(
                action.data(), self.thumbnail_generation_mode
            )
        )

        self.tag_menu = self.menuBar().addMenu("")
        self.tag_menu.aboutToShow.connect(self._rebuild_tag_menu)

        self.language_menu = self.menuBar().addMenu("")
        self.language_group = QActionGroup(self)
        self.language_group.setExclusive(True)
        self.japanese_action = QAction(self)
        self.japanese_action.setCheckable(True)
        self.japanese_action.setData("ja")
        self.english_action = QAction(self)
        self.english_action.setCheckable(True)
        self.english_action.setData("en")
        self.language_group.addAction(self.japanese_action)
        self.language_group.addAction(self.english_action)
        self.japanese_action.triggered.connect(lambda: self._set_language("ja"))
        self.english_action.triggered.connect(lambda: self._set_language("en"))
        self.language_menu.addAction(self.japanese_action)
        self.language_menu.addAction(self.english_action)

        self.help_menu = self.menuBar().addMenu("")
        self.about_action = QAction(self)
        self.about_action.triggered.connect(self._show_about)
        self.help_menu.addAction(self.about_action)

    def _rebuild_tag_menu(self) -> None:
        self.tag_menu.clear()
        images = self._selected_images()
        related_tag_menu = self.tag_menu.addMenu(self._tr("add_related_tag"))
        related_tags = self._related_tag_candidates_for_current_folder()
        related_tag_menu.setEnabled(bool(images) and bool(related_tags))
        if images:
            self._populate_flat_tag_menu(related_tag_menu, related_tags, images)

        tag_menu = self.tag_menu.addMenu(self._tr("add_tag"))
        tag_menu.setEnabled(bool(images) and bool(self.tag_store.tags))
        if images:
            self._populate_tag_menu(tag_menu, images)

        self.tag_menu.addSeparator()
        manage_action = self.tag_menu.addAction(self._tr("manage_tags"))
        manage_action.triggered.connect(self.open_tag_manager)

    def open_settings(self) -> None:
        current_image = self._current_image()
        dialog = SettingsDialog(
            self.thumbnail_generation_mode,
            self.settings.photo_order(),
            self.tag_store.categories,
            self.tag_store.tags,
            self._effective_related_tag_source_category_ids(),
            set(self.folder_list_tag_category_ids),
            self.settings.file_delete_mode(),
            self.settings.confirm_file_delete(),
            self.settings.delete_raw_files_with_images(),
            self.settings.slideshow_settings(),
            self.settings.photo_editorial_font_size(),
            self.settings.copy_behavior(),
            self.settings.tweet_text_settings(),
            self.settings.has_tweet_text_category_settings(),
            current_image.path if current_image is not None else None,
            self._copy_preview_image_for_settings,
            self.language,
            self,
            thumbnail_size=self.thumbnail_size,
            thumbnail_cache_dir=self.thumbnail_cache.cache_dir,
        )
        while dialog.exec() == QDialog.DialogCode.Accepted:
            directory = dialog.thumbnail_cache_dir()
            cache_changed = directory != self.thumbnail_cache.cache_dir
            if not cache_changed or self._change_thumbnail_cache(
                directory, dialog.move_cache_checkbox.isChecked()
            ):
                break
        else:
            return
        self._apply_thumbnail_settings(
            dialog.thumbnail_size(), dialog.thumbnail_generation_mode(),
            cache_changed=cache_changed,
        )
        self.related_tag_source_category_ids = dialog.related_tag_source_category_ids()
        self.settings.set_related_tag_source_category_ids(
            self.related_tag_source_category_ids
        )
        self.folder_list_tag_category_ids = dialog.folder_list_tag_category_ids()
        self.settings.set_folder_list_tag_category_ids(
            self.folder_list_tag_category_ids
        )
        self.settings.set_file_delete_mode(dialog.file_delete_mode())
        self.settings.set_confirm_file_delete(dialog.confirm_file_delete())
        self.settings.set_delete_raw_files_with_images(
            dialog.delete_raw_files_with_images()
        )
        self.settings.set_slideshow_settings(dialog.slideshow_settings())
        photo_editorial_font_size = dialog.photo_editorial_font_size()
        self.settings.set_photo_editorial_font_size(photo_editorial_font_size)
        if self.photo_editorial_window is not None:
            self.photo_editorial_window.set_editor_font_size(
                photo_editorial_font_size
            )
        self.settings.set_copy_behavior(dialog.copy_behavior_settings())
        for image_editor_window in self.image_editor_windows.values():
            image_editor_window.refresh_output()
        self.settings.set_tweet_text_settings(dialog.tweet_text_settings())
        if dialog.photo_order() != self.settings.photo_order():
            self.settings.set_photo_order(dialog.photo_order())
            if self.current_folder is not None:
                self.load_folder_images(self.current_folder, preserve_view_state=True)
                if self.file_list.currentItem() is not None:
                    self.file_list.scrollToItem(self.file_list.currentItem())
        self.related_tag_candidates_cache = None
        self._reload_add_related_tag_combo()
        self._refresh_folder_tag_icons()

    def _copy_preview_image_for_settings(
        self,
        image_path: Path,
        copy_behavior: CopyBehaviorSettings,
    ) -> QImage:
        reader = QImageReader(str(image_path))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            return QImage()
        return self._apply_copy_behavior_to_image(image, copy_behavior, image_path)

    def _set_language(self, language: str) -> None:
        if language == self.language:
            return
        self.language = language
        self.settings.set_language(language)
        self._retranslate_ui()
        self._reload_add_tag_combo()
        self._refresh_current_image_tags()
        self._refresh_current_image_status_controls()
        current = self._current_image()
        if current is not None:
            self._show_info(current.path, current.root)
        else:
            self._set_info_rows([])
        if self.current_folder is not None:
            self._update_thumbnail_status()
        else:
            self.status.setText(self._tr("add_root_prompt"))

    def _refresh_mobile_status(self) -> None:
        active = self.mobile_dialog.server is not None
        self.mobile_action.setText(self._tr("mobile_active" if active else "mobile"))
        self.mobile_indicator.setText(self._tr("mobile_active"))
        self.mobile_indicator.setVisible(active)
        self.mobile_dialog.setWindowTitle(self._tr("mobile"))

    def _retranslate_ui(self) -> None:
        self._refresh_mobile_status()
        self.setWindowTitle(self._tr("app_title"))
        self.file_menu.setTitle(self._tr("file"))
        self.view_menu.setTitle(self._tr("view"))
        self.thumbnail_size_menu.setTitle(self._tr("thumbnail_size"))
        for action in self.thumbnail_size_group.actions():
            action.setText(_thumbnail_size_label(action.data(), self._tr))
            action.setChecked(action.data() == self.thumbnail_size)
        self.preview_window_action.setText(self._tr("preview_window"))
        self.slideshow_action.setText(self._tr("start_slideshow"))
        self.tag_menu.setTitle(self._tr("tag"))
        self.language_menu.setTitle(self._tr("language"))
        self.help_menu.setTitle(self._tr("help"))
        self.settings_action.setText(self._tr("settings"))
        self.photo_editorial_action.setText(self._tr("photo_editorial_create"))
        self.image_edit_action.setText(self._tr("edit_image"))
        self.exit_action.setText(self._tr("exit"))
        self.japanese_action.setText(self._tr("japanese"))
        self.english_action.setText(self._tr("english"))
        self.japanese_action.setChecked(self.language == "ja")
        self.english_action.setChecked(self.language == "en")
        self.about_action.setText(self._tr("about"))
        self.folder_label.setText(self._tr("folders"))
        self.copy_image_button.setText(self._tr("copy_image"))
        self.image_edit_button.setText(self._tr("edit_image"))
        self.copy_tweet_text_button.setText(self._tr("copy_tweet_text"))
        self.open_tweet_button.setText(self._tr("open_tweet"))
        self.raw_develop_button.setText(self._tr("develop_raw"))
        self.favorite_checkbox.setText(self._tr("favorite"))
        self.posted_checkbox.setText(self._tr("posted"))
        self.tag_filter_label.setText(self._tr("tag_filters"))
        self.include_status_filter_group.setTitle(self._tr("include_status"))
        self.exclude_status_filter_group.setTitle(self._tr("exclude_status"))
        self.include_favorite_filter_checkbox.setText(self._tr("favorite"))
        self.include_posted_filter_checkbox.setText(self._tr("posted"))
        self.exclude_favorite_filter_checkbox.setText(self._tr("favorite"))
        self.exclude_posted_filter_checkbox.setText(self._tr("posted"))
        self.similar_checkbox.setText(self._tr("similar"))
        self.bright_checkbox.setText(self._tr("bright"))
        self.raw_developed_filter_checkbox.setText(
            self._tr("show_raw_developed_photos")
        )
        self.ignore_folder_structure_filter_checkbox.setText(
            self._tr("ignore_folder_structure")
        )
        self.include_filter_label.setText(self._tr("include_tags"))
        self.exclude_filter_label.setText(self._tr("exclude_tags"))
        self.tags_label.setText(self._tr("tags"))
        self.information_label.setText(self._tr("information"))
        self.add_folder_button.setText(self._tr("add"))
        self.remove_folder_button.setText(self._tr("remove"))
        self.clear_include_filter_button.setText(self._tr("clear_include_tags"))
        self.clear_exclude_filter_button.setText(self._tr("clear_exclude_tags"))
        self.clear_all_filter_button.setText(self._tr("clear_all_tag_filters"))
        self.info_table.setHorizontalHeaderLabels([self._tr("item"), self._tr("value")])
        self._reload_filter_tag_combos()
        self._refresh_status_filter_controls()
        self._refresh_filter_chips()
        if not self.status.text():
            self.status.setText(self._tr("ready"))

    def _show_about(self) -> None:
        QMessageBox.about(self, self._tr("about"), self._tr("about_text"))

    def _tr(self, key: str, **values: object) -> str:
        text = TRANSLATIONS.get(self.language, TRANSLATIONS["en"]).get(
            key, TRANSLATIONS["en"].get(key, key)
        )
        return text.format(**values) if values else text

    def _begin_busy_operation(self, message: str) -> None:
        self.status.setText(message)
        self.status.repaint()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()

    @staticmethod
    def _end_busy_operation() -> None:
        QApplication.restoreOverrideCursor()
        QApplication.processEvents()

    def add_root_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self._tr("select_root_folder"))
        if not folder:
            return

        path = Path(folder).expanduser().resolve()
        if path not in self.roots:
            self.roots.append(path)
            self.mobile_dialog.stop()
            self.settings.set_root_folders(self.roots)
            self._refresh_folder_tree(select_path=path)

    def remove_selected_root(self) -> None:
        item = self.folder_tree.currentItem()
        if item is None:
            return
        root_value = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if not root_value:
            return
        root = Path(root_value)
        self.roots = [registered for registered in self.roots if registered != root]
        self.mobile_dialog.stop()
        self.settings.set_root_folders(self.roots)
        self._refresh_folder_tree()

    def refresh_current_folder(self) -> None:
        item = self.folder_tree.currentItem()
        if item is not None:
            folder_value = item.data(0, Qt.ItemDataRole.UserRole)
            if not folder_value:
                return
            item.setData(0, Qt.ItemDataRole.UserRole + 2, False)
            self._clear_tree_item_children(item)
            self._add_placeholder_if_needed(item, Path(folder_value))
            self._load_tree_item_children(item)
        self.load_folder_images(self.current_folder)

    def open_tag_manager(self) -> None:
        dialog = TagManagerDialog(self.tag_store, self.language, self)
        dialog.exec()
        self.related_tag_candidates_cache = None
        self.thumbnail_icon_cache.clear()
        valid_tag_ids = {tag.id for tag in self.tag_store.tags}
        valid_category_ids = {category.id for category in self.tag_store.categories}
        if self.related_tag_source_category_ids is not None:
            self.related_tag_source_category_ids = [
                category_id
                for category_id in self.related_tag_source_category_ids
                if category_id in valid_category_ids
            ]
            self.settings.set_related_tag_source_category_ids(
                self.related_tag_source_category_ids
            )
        self.folder_list_tag_category_ids = [
            category_id
            for category_id in self.folder_list_tag_category_ids
            if category_id in valid_category_ids
        ]
        self.settings.set_folder_list_tag_category_ids(
            self.folder_list_tag_category_ids
        )
        self.include_filter_tag_ids = [
            tag_id for tag_id in self.include_filter_tag_ids if tag_id in valid_tag_ids
        ]
        self.exclude_filter_tag_ids = [
            tag_id for tag_id in self.exclude_filter_tag_ids if tag_id in valid_tag_ids
        ]
        self._reload_add_tag_combo()
        self._reload_filter_tag_combos()
        self._refresh_filter_chips()
        self._refresh_after_tag_data_change()
        self._refresh_folder_tag_icons()

    def _open_file_context_menu(self, position: QPoint) -> None:
        item = self.file_list.itemAt(position)
        if item is None:
            return
        clicked_image = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(clicked_image, ImageFile):
            return
        if not item.isSelected():
            self.file_list.clearSelection()
            item.setSelected(True)
            self.file_list.setCurrentItem(item)

        images = self._selected_images()
        if not images:
            return

        menu = self._make_image_context_menu(
            images,
            self._related_tag_candidates_for_current_folder(),
            copy_image=clicked_image,
            include_photo_editorial=True,
        )
        menu.exec(self.file_list.viewport().mapToGlobal(position))

    def _open_folder_context_menu(self, position: QPoint) -> None:
        item = self.folder_tree.itemAt(position)
        if item is None:
            return

        folder_value = item.data(0, Qt.ItemDataRole.UserRole)
        root_value = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if not folder_value or not root_value:
            return

        self.folder_tree.setCurrentItem(item)
        folder = Path(folder_value)
        root = Path(root_value)
        try:
            images = [
                ImageFile(path=path, root=root)
                for path in self._image_paths_in_folder(folder, self.settings.photo_order())
            ]
        except OSError as exc:
            self.status.setText(self._tr("cannot_open_folder", error=exc))
            images = []

        menu = self._make_image_context_menu(
            images,
            self._related_tag_candidates_for_images(images),
        )
        menu.exec(self.folder_tree.viewport().mapToGlobal(position))

    def _open_preview_context_menu(self, global_position: QPoint) -> None:
        image = self._current_image()
        if image is None:
            return

        images = self._target_images_for_tag_panel()
        if not images:
            return

        menu = self._make_image_context_menu(
            images,
            self._related_tag_candidates_for_current_folder(),
            copy_image=image,
            include_photo_editorial=True,
        )
        slideshow_action = QAction(self._tr("start_slideshow"), menu)
        slideshow_action.triggered.connect(
            lambda _checked=False, position=QPoint(global_position): (
                self.start_slideshow_from_position(position)
            )
        )
        before_action = menu.actions()[0] if menu.actions() else None
        menu.insertAction(before_action, slideshow_action)
        menu.insertSeparator(before_action)
        menu.exec(global_position)

    def _make_image_context_menu(
        self,
        images: list[ImageFile],
        related_tags: list[Tag],
        copy_image: ImageFile | None = None,
        include_photo_editorial: bool = False,
    ) -> QMenu:
        menu = QMenu(self)
        if include_photo_editorial:
            editorial_action = menu.addAction(self._tr("photo_editorial_create"))
            editorial_action.triggered.connect(
                lambda _checked=False, target_images=images: (
                    self.open_photo_editorial(target_images)
                )
            )
            menu.addSeparator()
        if copy_image is not None:
            copy_action = menu.addAction(self._tr("copy_image"))
            copy_action.triggered.connect(
                lambda _checked=False, image=copy_image: self._copy_image_to_clipboard(
                    image
                )
            )
            edit_action = menu.addAction(self._tr("edit_image"))
            edit_action.triggered.connect(
                lambda _checked=False, image=copy_image: (
                    self._open_image_editor_for_image(image)
                )
            )
            raw_develop_action = menu.addAction(self._tr("develop_raw"))
            raw_develop_action.setEnabled(
                find_raw_file_for_image(copy_image.path, copy_image.root) is not None
            )
            raw_develop_action.triggered.connect(
                lambda _checked=False, image=copy_image: (
                    self._open_raw_development_for_image(image)
                )
            )
            menu.addSeparator()
        related_tag_menu = menu.addMenu(self._tr("add_related_tag"))
        related_tag_menu.setEnabled(bool(images) and bool(related_tags))
        self._populate_flat_tag_menu(related_tag_menu, related_tags, images)
        tag_menu = menu.addMenu(self._tr("add_tag"))
        tag_menu.setEnabled(bool(images) and bool(self.tag_store.tags))
        self._populate_tag_menu(tag_menu, images)
        menu.addSeparator()
        favorite_action = menu.addAction(self._tr("favorite"))
        favorite_action.setCheckable(True)
        favorite_action.setEnabled(bool(images))
        favorite_action.setChecked(
            bool(images)
            and all(
                self.tag_store.image_status(image.path).favorite for image in images
            )
        )
        favorite_action.triggered.connect(
            lambda checked=False, target_images=images: (
                self._set_status_for_target_images(
                    favorite=checked,
                    images=target_images,
                )
            )
        )
        posted_action = menu.addAction(self._tr("posted"))
        posted_action.setCheckable(True)
        posted_action.setEnabled(bool(images))
        posted_action.setChecked(
            bool(images)
            and all(self.tag_store.image_status(image.path).posted for image in images)
        )
        posted_action.triggered.connect(
            lambda checked=False, target_images=images: (
                self._set_status_for_target_images(
                    posted=checked,
                    images=target_images,
                )
            )
        )
        menu.addSeparator()
        clear_tags_action = menu.addAction(self._tr("clear_assigned_tags"))
        clear_tags_action.setEnabled(self._images_have_assigned_tags(images))
        clear_tags_action.triggered.connect(
            lambda _checked=False, target_images=images: self._clear_tags_from_images(
                target_images
            )
        )
        if copy_image is not None:
            raw_action = menu.addAction(self._tr("raw_only"))
            raw_action.setEnabled(any(i.path.suffix.lower() in {".jpg", ".jpeg"} for i in images))
            raw_action.triggered.connect(lambda: self._delete_raw_only(images))
            delete_action = menu.addAction(self._tr("delete_files"))
            delete_action.setEnabled(bool(images))
            delete_action.triggered.connect(
                lambda _checked=False, target_images=images: self._delete_images(
                    target_images
                )
            )
        menu.addSeparator()
        manage_action = menu.addAction(self._tr("manage_tags"))
        manage_action.triggered.connect(self.open_tag_manager)
        return menu

    def _populate_tag_menu(self, menu: QMenu, images: list[ImageFile]) -> None:
        uncategorized_tags = sorted(
            [tag for tag in self.tag_store.tags if tag.category_id is None],
            key=lambda tag: tag.name,
        )
        for tag in uncategorized_tags:
            action = menu.addAction(tag.name)
            self._apply_tag_action_style(action, tag)
            action.triggered.connect(
                lambda _checked=False, selected_tag=tag: self._add_tag_to_images(
                    selected_tag, images
                )
            )

        if uncategorized_tags and self.tag_store.categories:
            menu.addSeparator()

        for category in self.tag_store.categories:
            tags = sorted(
                self.tag_store.tags_for_category(category.id),
                key=lambda tag: tag.name,
            )
            if not tags:
                continue
            category_menu = menu.addMenu(category.name)
            for tag in tags:
                action = category_menu.addAction(tag.name)
                self._apply_tag_action_style(action, tag)
                action.triggered.connect(
                    lambda _checked=False, selected_tag=tag: self._add_tag_to_images(
                        selected_tag, images
                    )
                )

    def _populate_flat_tag_menu(
        self, menu: QMenu, tags: list[Tag], images: list[ImageFile]
    ) -> None:
        for tag in tags:
            action = menu.addAction(self._tag_display_name(tag))
            self._apply_tag_action_style(action, tag)
            action.triggered.connect(
                lambda _checked=False, selected_tag=tag: self._add_tag_to_images(
                    selected_tag, images
                )
            )

    def _images_have_assigned_tags(self, images: list[ImageFile]) -> bool:
        return any(self.tag_store.image_tag_ids(image.path) for image in images)

    def _delete_raw_only(self, images: list[ImageFile]) -> None:
        if self.raw_scan_cancel is not None:
            return
        cancel = self.raw_scan_cancel = Event()
        try:
            self._confirm_raw_deletion(images, cancel)
        finally:
            cancel.set()
            self.raw_scan_cancel = None

    def _scan_raw(
        self, images: list[ImageFile], cancel: Event, batch: RawBatch | None = None
    ) -> dict[Path, RawTarget] | list[tuple[Path, OSError]] | None:
        # A modal event loop keeps the UI responsive without allowing a second delete.
        dialog = RawDeleteProgressDialog(self, cancel) if batch else QDialog(self)
        dialog.setWindowTitle(self._tr("raw_only"))
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(self._tr("delete_raw_progress" if batch else "scan_raw")))
        bar = QProgressBar()
        bar.setRange(0, 0)
        layout.addWidget(bar)
        button = QPushButton(self._tr("thumbnail_cache_cancel"))
        button.clicked.connect(dialog.reject)
        layout.addWidget(button)
        task = batch.run if batch else raw_targets
        future = self.thumbnail_executor.submit(task, images, cancel)

        def poll() -> None:
            if future.done():
                dialog.accept()
            elif cancel.is_set():
                button.setEnabled(False)
                future.cancel()
                if not batch:
                    dialog.reject()

        timer = QTimer(dialog)
        timer.timeout.connect(poll)
        timer.start(50)
        accepted = dialog.exec()
        timer.stop()
        dialog.deleteLater()
        if not accepted or (cancel.is_set() and not batch):
            cancel.set()
            future.cancel()
            return None
        try:
            return future.result()
        except CancelledError:
            return None
        except Exception:
            logging.exception("RAW search failed")
            QMessageBox.warning(self, self._tr("raw_only"), self._tr("no_raw"))
            return None

    def _confirm_raw_deletion(self, images: list[ImageFile], cancel: Event) -> None:
        targets = self._scan_raw(images, cancel)
        if not isinstance(targets, dict) or cancel.is_set():
            return
        title = self._tr("raw_only")
        if not targets:
            QMessageBox.information(self, title, self._tr("no_raw"))
            return
        mode = self.settings.file_delete_mode()
        permanent = mode == FILE_DELETE_MODE_PERMANENT
        key = "delete_files_confirm_permanent" if permanent else "delete_files_confirm_trash"
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(self._tr("keep_jpeg", skipped=len(images) - len(targets))
                       + "\n" + self._tr(key, count=len(targets)))
        pairs = [f"{pair.jpeg} → {pair.raw}" for pair in targets.values()]
        dialog.setInformativeText("\n".join(pairs[:5]))
        if len(targets) > 5:
            dialog.setDetailedText("\n".join(pairs))
        dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        dialog.setDefaultButton(QMessageBox.No)
        if dialog.exec() != QMessageBox.Yes or cancel.is_set():
            return
        # _delete_image_file uses only a worker-local QFile or Path.unlink.
        batch = RawBatch(targets, lambda path: self._delete_image_file(path, mode))
        errors = self._scan_raw(images, cancel, batch)
        if self.thumbnail_closing:
            return
        if batch.count:
            self.raw_developed_filter_cache.clear()
            self._apply_tag_filters()
        self.status.setText(self._tr("raw_result", count=batch.count, skipped=len(images) - batch.count))
        if errors:
            QMessageBox.warning(self, title, "\n".join(
                self._tr("delete_files_failed", name=raw.name, error=exc) for raw, exc in errors
            ))

    def _delete_selected_images(self) -> None:
        images = self._selected_images()
        if images:
            self._delete_images(images)

    def _delete_images(self, images: list[ImageFile]) -> None:
        targets = [image for image in images if image.path.exists()]
        if not targets:
            return
        current_image = self._current_image()
        current_path = current_image.path if current_image is not None else None
        current_row = self.file_list.currentRow()

        delete_mode = self.settings.file_delete_mode()
        delete_raw_files = self.settings.delete_raw_files_with_images()
        if self.settings.confirm_file_delete():
            if delete_mode == FILE_DELETE_MODE_PERMANENT:
                confirm_key = (
                    "delete_files_confirm_permanent_with_raw"
                    if delete_raw_files
                    else "delete_files_confirm_permanent"
                )
            else:
                confirm_key = (
                    "delete_files_confirm_trash_with_raw"
                    if delete_raw_files
                    else "delete_files_confirm_trash"
                )
            if (
                QMessageBox.question(
                    self,
                    self._tr("delete_files"),
                    self._tr(confirm_key, count=len(targets)),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return

        deleted_images: list[ImageFile] = []
        for image in targets:
            try:
                self._delete_image_file(image.path, delete_mode)
            except OSError as exc:
                QMessageBox.warning(
                    self,
                    self._tr("delete_files"),
                    self._tr(
                        "delete_files_failed",
                        name=image.name,
                        error=exc,
                    ),
                )
                continue
            if delete_raw_files:
                raw_path = find_raw_file_for_image(image.path, image.root)
                if raw_path is not None and raw_path.exists():
                    try:
                        self._delete_image_file(raw_path, delete_mode)
                    except OSError as exc:
                        QMessageBox.warning(
                            self,
                            self._tr("delete_files"),
                            self._tr(
                                "delete_files_failed",
                                name=raw_path.name,
                                error=exc,
                            ),
                        )
            deleted_images.append(image)

        if not deleted_images:
            return

        self._remove_deleted_images_from_view(deleted_images, current_path, current_row)
        status_key = (
            "deleted_files_permanent"
            if delete_mode == FILE_DELETE_MODE_PERMANENT
            else "deleted_files_trash"
        )
        self.status.setText(self._tr(status_key, count=len(deleted_images)))

    def _delete_image_file(self, path: Path, delete_mode: str) -> None:
        if delete_mode == FILE_DELETE_MODE_PERMANENT:
            path.unlink()
            return

        file = QFile(str(path))
        if not file.moveToTrash():
            raise OSError("move to Trash failed")

    def _remove_deleted_images_from_view(
        self,
        deleted_images: list[ImageFile],
        previous_current_path: Path | None,
        previous_current_row: int,
    ) -> None:
        deleted_paths = {image.path for image in deleted_images}
        self.images = [
            image for image in self.images if image.path not in deleted_paths
        ]
        for path in deleted_paths:
            self.tag_store.set_image_tag_ids(path, [])
            self.tag_store.clear_image_status(path)

        self.related_tag_candidates_cache = None
        self.thumbnail_icon_cache.clear()
        for path in deleted_paths:
            self.thumbnail_queue.pop(path, None)
            self._invalidate_thumbnail(path)
            self.samples.pop(path, None)
        self.analysis_executor.submit(forget_samples, deleted_paths)
        self._save_pending_thumbnails()
        self._apply_tag_filters(preserve_selection=False)
        self._restore_selection_after_delete(
            previous_current_path,
            previous_current_row,
            deleted_paths,
        )
        self._reload_filter_tag_combos()
        self._refresh_current_image_tags()
        self._refresh_folder_tag_icons()

    def _restore_selection_after_delete(
        self,
        previous_current_path: Path | None,
        previous_current_row: int,
        deleted_paths: set[Path],
    ) -> None:
        item: QListWidgetItem | None = None
        if (
            previous_current_path is not None
            and previous_current_path not in deleted_paths
        ):
            item = self.file_items_by_path.get(str(previous_current_path))
        elif previous_current_row >= 0 and self.file_list.count() > 0:
            item = self.file_list.item(
                min(previous_current_row, self.file_list.count() - 1)
            )

        if item is None:
            self.settings.set_selected_image_path(None)
            return
        self.file_list.setCurrentItem(
            item,
            QItemSelectionModel.SelectionFlag.ClearAndSelect,
        )
        self.file_list.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)

    def load_folder_images(
        self,
        folder: Path | None,
        preserve_view_state: bool = False,
    ) -> None:
        current = self._current_image()
        current_path = (
            current.path if preserve_view_state and current is not None else None
        )
        selected_paths = (
            {image.path for image in self._selected_images()}
            if preserve_view_state
            else set()
        )
        scroll_value = (
            self.file_list.verticalScrollBar().value() if preserve_view_state else 0
        )

        self.thumbnail_priority_queue.clear()
        self.thumbnail_visible_paths.clear()
        self.thumbnail_scroll_idle_timer.stop()
        self.thumbnail_apply_timer.stop()
        self.thumbnail_decoded_images.clear()
        self.thumbnail_finished_paths.clear()
        self.thumbnail_failed_paths.clear()
        self.thumbnail_icon_cache.clear()
        # Existing workers may finish a disk write but cannot publish old icons.
        # Keep their slots accounted for until they actually finish.
        self.thumbnail_ignored_futures.update(self.thumbnail_futures)
        if self.raw_scan_cancel is not None:
            self.raw_scan_cancel.set()
        self._stop_analysis()
        self.samples.clear()
        self.images.clear()
        self.file_list.clear()
        self.file_list.reset_range_selection_anchor()
        self.file_items_by_path.clear()
        self.raw_developed_filter_cache.clear()
        self.thumbnail_applied_paths_by_source.clear()
        self.related_tag_candidates_cache = None
        self.preview.set_image(None)
        self._refresh_current_image_tags()
        self._set_info_rows([])
        self.current_folder = folder

        if folder is None:
            self._reload_filter_tag_combos()
            self.raw_developed_filter_checkbox.setEnabled(False)
            self.ignore_folder_structure_filter_checkbox.setEnabled(False)
            self.status.setText(self._tr("add_root_prompt"))
            self.settings.set_selected_folder_path(None)
            self.settings.set_selected_image_path(None)
            return

        self.settings.set_selected_folder_path(folder)
        self.raw_developed_filter_checkbox.setEnabled(True)
        self.ignore_folder_structure_filter_checkbox.setEnabled(True)
        root = self._root_for_folder(folder)
        image_paths = self._image_paths_for_current_view(folder, root)
        if image_paths is None:
            return

        self.file_list.setUpdatesEnabled(False)
        try:
            for path in image_paths:
                self.images.append(ImageFile(path=path, root=root))
        finally:
            self.file_list.setUpdatesEnabled(True)

        self._start_analysis()
        # The tag panel is refreshed once while the previous folder is being
        # cleared, which caches an empty related-tag result. Invalidate that
        # result after the new folder's images are available so the following
        # refresh derives suggestions from their assigned tags.
        self.related_tag_candidates_cache = None
        self._apply_tag_filters(preserve_selection=False)
        self._reload_filter_tag_combos()
        self._update_thumbnail_status()
        if preserve_view_state:
            self._restore_file_list_view_state(
                current_path,
                selected_paths,
                scroll_value,
            )
        else:
            restored_selected_image = self._restore_or_clear_selected_image(folder)
            if not restored_selected_image:
                self._scroll_file_list_to_top()
        if self._should_create_thumbnails_for_entire_folder():
            self.thumbnail_queue.update(dict.fromkeys(image_paths))
        # Let Qt lay out the viewport before starting disk work.
        self.thumbnail_visible_priority_timer.start(0)

    def _restore_file_list_view_state(
        self,
        current_path: Path | None,
        selected_paths: set[Path],
        scroll_value: int,
    ) -> None:
        for path in selected_paths:
            item = self.file_items_by_path.get(str(path))
            if item is not None:
                item.setSelected(True)

        current_item = (
            self.file_items_by_path.get(str(current_path))
            if current_path is not None
            else None
        )
        if current_item is not None:
            self.file_list.setCurrentItem(
                current_item,
                QItemSelectionModel.SelectionFlag.NoUpdate,
            )

        self.file_list.verticalScrollBar().setValue(scroll_value)

    def _image_paths_for_current_view(
        self,
        folder: Path,
        root: Path,
    ) -> list[Path] | None:
        if self.ignore_folder_structure_filter_checkbox.isChecked():
            return self._tagged_image_paths_in_root(root)
        try:
            return self._image_paths_in_folder(folder, self.settings.photo_order())
        except OSError as exc:
            self.status.setText(self._tr("cannot_open_folder", error=exc))
            return None

    def _tagged_image_paths_in_root(self, root: Path) -> list[Path]:
        order = self.settings.photo_order()
        files: dict[Path, int | None] = {}
        for path in self.tag_store.tagged_image_paths():
            if path in files or not path.is_relative_to(root):
                continue
            if path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            try:
                info = path.stat()
            except OSError:
                continue
            if S_ISREG(info.st_mode):
                files[path] = creation_ns(path, info) if order.by_date else None
        return ordered_paths(files, order)

    def _image_paths_in_folder(
        self, folder: Path, order: PhotoOrder | None = None
    ) -> list[Path]:
        # Folder tag summaries only need membership, so skip date reads and sorting.
        files: dict[Path, int | None] = {}
        with os.scandir(folder) as entries:
            for entry in entries:
                path = Path(entry.path)
                if path.suffix.lower() not in IMAGE_EXTENSIONS or not entry.is_file():
                    continue
                created = None
                if order is not None and order.by_date:
                    try:
                        # Windows scandir already has the timestamps.
                        info = entry.stat() if os.name == "nt" else None
                        created = creation_ns(path, info)
                    except OSError:
                        pass
                files[path] = created
        return ordered_paths(files, order) if order is not None else list(files)

    def _refresh_folder_tree(self, select_path: Path | None = None) -> None:
        self.folder_tree.clear()
        visible = [root for root in self.roots if not is_internal(root.resolve(), self.internal_dirs)]
        for root in visible:
            item = self._make_folder_item(root, root)
            self.folder_tree.addTopLevelItem(item)
            self._refresh_folder_tag_widget(item)
            self._add_placeholder_if_needed(item, root)

        target = select_path or self.settings.selected_folder_path()
        if target is None and self.restore_selected_image_path is not None:
            target = self.restore_selected_image_path.parent
        if target is None:
            target = visible[0] if visible else None
        if target is None:
            self.load_folder_images(None)
            return

        found = self._select_folder_path(target)
        if found is not None:
            self.folder_tree.setCurrentItem(found)
        else:
            fallback = visible[0] if visible else None
            self.load_folder_images(fallback)

    def _make_folder_item(self, folder: Path, root: Path) -> QTreeWidgetItem:
        item = QTreeWidgetItem([folder.name or str(folder), ""])
        item.setIcon(0, self.folder_icon)
        item.setToolTip(0, str(folder))
        item.setData(0, Qt.ItemDataRole.UserRole, str(folder))
        item.setData(0, Qt.ItemDataRole.UserRole + 1, str(root))
        item.setData(0, Qt.ItemDataRole.UserRole + 2, False)
        return item

    def _add_placeholder_if_needed(self, item: QTreeWidgetItem, _folder: Path) -> None:
        item.addChild(QTreeWidgetItem([self._tr("loading"), ""]))

    def _load_tree_item_children(self, item: QTreeWidgetItem) -> None:
        if item.data(0, Qt.ItemDataRole.UserRole + 2):
            return

        folder_value = item.data(0, Qt.ItemDataRole.UserRole)
        root_value = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if not folder_value or not root_value:
            return

        folder = Path(folder_value)
        root = Path(root_value)
        self._clear_tree_item_children(item)

        try:
            folders = sorted(
                [
                    path
                    for path in folder.iterdir()
                    if path.is_dir() and not is_internal(path.resolve(), self.internal_dirs)
                ],
                key=lambda path: path.name.lower(),
            )
        except OSError:
            folders = []

        for child_folder in folders:
            child = self._make_folder_item(child_folder, root)
            item.addChild(child)
            self._refresh_folder_tag_widget(child)
            self._add_placeholder_if_needed(child, child_folder)

        item.setData(0, Qt.ItemDataRole.UserRole + 2, True)

    def _clear_tree_item_children(self, item: QTreeWidgetItem) -> None:
        while item.childCount():
            item.removeChild(item.child(0))

    def _refresh_folder_tag_icons(self) -> None:
        for index in range(self.folder_tree.topLevelItemCount()):
            self._refresh_folder_tag_widget_recursive(
                self.folder_tree.topLevelItem(index)
            )

    def _refresh_folder_tag_widget_recursive(self, item: QTreeWidgetItem) -> None:
        self._refresh_folder_tag_widget(item)
        for index in range(item.childCount()):
            child = item.child(index)
            if child.data(0, Qt.ItemDataRole.UserRole):
                self._refresh_folder_tag_widget_recursive(child)

    def _refresh_folder_tag_widget(self, item: QTreeWidgetItem) -> None:
        folder_value = item.data(0, Qt.ItemDataRole.UserRole)
        if not folder_value:
            self.folder_tree.removeItemWidget(item, 1)
            return

        tags = self._folder_list_tags_for_folder(Path(folder_value))
        if not tags:
            self.folder_tree.removeItemWidget(item, 1)
            return

        panel = QWidget()
        panel.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(TAG_BADGE_GAP)
        max_badges = max(
            1,
            FOLDER_TAG_COLUMN_WIDTH // (TAG_BADGE_WIDTH + TAG_BADGE_GAP),
        )
        for tag in tags[:max_badges]:
            layout.addWidget(self._make_folder_tag_badge(tag))
        layout.addStretch(1)
        self.folder_tree.setItemWidget(item, 1, panel)

    def _make_folder_tag_badge(self, tag: Tag) -> QLabel:
        background = self._valid_tag_color(tag)
        text_color = _readable_text_color(background)
        border_color = _chip_border_color(background, text_color)
        badge = QLabel(tag.name[:2])
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(TAG_BADGE_WIDTH, TAG_BADGE_HEIGHT)
        badge.setToolTip(self._tag_tooltip(tag))
        badge.setStyleSheet(
            "QLabel {"
            f"background: {background.name()};"
            f"color: {text_color};"
            f"border: 1px solid {border_color};"
            f"border-radius: {TAG_BADGE_HEIGHT // 2}px;"
            "font-size: 10px;"
            "font-weight: 700;"
            "}"
        )
        return badge

    def _folder_list_tags_for_folder(self, folder: Path) -> list[Tag]:
        category_ids = self._effective_folder_list_tag_category_ids()
        if not category_ids:
            return []

        tag_ids: set[str] = set()
        try:
            image_paths = self._image_paths_in_folder(folder)
        except OSError:
            return []

        for path in image_paths:
            for tag_id in self.tag_store.image_tag_ids(path):
                tag = self.tag_store.tag_by_id(tag_id)
                if tag is None or tag.category_id not in category_ids:
                    continue
                tag_ids.add(tag.id)
        return sorted(
            [tag for tag in self.tag_store.tags if tag.id in tag_ids],
            key=self._tag_sort_key,
        )

    def _effective_folder_list_tag_category_ids(self) -> set[str]:
        valid_category_ids = {category.id for category in self.tag_store.categories}
        return {
            category_id
            for category_id in self.folder_list_tag_category_ids
            if category_id in valid_category_ids
        }

    def _find_tree_item(self, folder: Path) -> QTreeWidgetItem | None:
        for index in range(self.folder_tree.topLevelItemCount()):
            item = self.folder_tree.topLevelItem(index)
            if Path(item.data(0, Qt.ItemDataRole.UserRole)) == folder:
                return item
        return None

    def _select_folder_path(self, folder: Path) -> QTreeWidgetItem | None:
        root_item: QTreeWidgetItem | None = None
        root_path: Path | None = None
        for index in range(self.folder_tree.topLevelItemCount()):
            item = self.folder_tree.topLevelItem(index)
            candidate = Path(item.data(0, Qt.ItemDataRole.UserRole))
            try:
                folder.relative_to(candidate)
            except ValueError:
                continue
            root_item = item
            root_path = candidate
            break

        if root_item is None or root_path is None:
            return None

        current_item = root_item
        current_path = root_path
        if current_path == folder:
            return current_item

        try:
            relative_parts = folder.relative_to(root_path).parts
        except ValueError:
            return None

        for part in relative_parts:
            self._load_tree_item_children(current_item)
            next_item = self._find_child_folder_item(current_item, current_path / part)
            if next_item is None:
                return None
            current_item.setExpanded(True)
            current_item = next_item
            current_path = current_path / part
        return current_item

    def _find_child_folder_item(
        self, parent: QTreeWidgetItem, folder: Path
    ) -> QTreeWidgetItem | None:
        for index in range(parent.childCount()):
            child = parent.child(index)
            child_path = child.data(0, Qt.ItemDataRole.UserRole)
            if child_path and Path(child_path) == folder:
                return child
        return None

    def _on_current_folder_changed(
        self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None
    ) -> None:
        if current is None:
            self.load_folder_images(None)
            return
        path = current.data(0, Qt.ItemDataRole.UserRole)
        if path:
            self.load_folder_images(Path(path))

    def _root_for_folder(self, folder: Path) -> Path:
        for root in self.roots:
            try:
                folder.relative_to(root)
                return root
            except ValueError:
                continue
        return folder

    def _add_image_item(self, image: ImageFile) -> None:
        self.images.append(image)
        self._add_file_list_item(image)

    def _add_file_list_item(self, image: ImageFile) -> None:
        item = QListWidgetItem()
        if self.ignore_folder_structure_filter_checkbox.isChecked():
            try:
                item.setText(str(image.path.relative_to(image.root)))
            except ValueError:
                item.setText(image.name)
        else:
            item.setText(image.name)
        item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
        item.setToolTip(str(image.path))
        item.setData(Qt.ItemDataRole.UserRole, image)
        self._set_file_item_placeholder_icon(item, image)
        self.file_list.addItem(item)
        self.file_items_by_path[str(image.path)] = item

    def _stop_analysis(self) -> None:
        self.analysis_cancel.set()
        self.analysis_timer.stop()
        self.analysis_future = None
        self.analysis_job = None
        self.analysis_partial = {}
        self.analysis_profile = None
        self.analysis_label.clear()

    def _start_analysis(self, revalidate: bool = False) -> None:
        if not (self.bright_checkbox.isChecked() or self.similar_checkbox.isChecked()):
            self._stop_analysis()
            return
        if self.analysis_future is not None:
            if revalidate:
                self.analysis_job.recheck.set()
            return
        paths = [image.path for image in self.images]
        if not paths or (not revalidate and all(self.samples.get(p) for p in paths)):
            return
        # Keep the full scope available if another feature joins this job.
        self.analysis_profile = start_profile(len(paths), 0)
        # Keep list order within each priority band.
        visible = {item.path for _, item in self._visible_image_items()}
        if visible:
            rows = [i for i, p in enumerate(paths) if p in visible]
            if rows:
                lo, hi = max(0, rows[0] - 16), rows[-1] + 17
                paths = ([p for p in paths if p in visible]
                         + [p for p in paths[lo:hi] if p not in visible]
                         + paths[:lo] + paths[hi:])
        self.analysis_cancel = Event()
        self.analysis_job = AnalysisJob(
            paths, self.thumbnail_cache, self.analysis_cancel, self.analysis_profile,
            self.samples.copy(),
        )
        self.analysis_partial = {}
        self.next_highlight = 0.0
        self.analysis_label.setText(f'{self._tr("analyzing")} 0 / {len(paths)} (0%)')
        self.analysis_future = self.analysis_executor.submit(self.analysis_job.run)
        self.analysis_future.add_done_callback(self._notify_analysis_done)
        self.analysis_timer.start()

    def _notify_analysis_done(self, future: Future) -> None:
        # A queued callback from an old folder can only poll the current job.
        if not self.thumbnail_closing:
            try:
                self.analysis_done.emit()
            except RuntimeError:
                pass  # Window already destroyed.

    def _collect_analysis(self) -> None:
        future = self.analysis_future
        if future is None:
            return
        if not future.done():
            job = self.analysis_job
            if self.similar_checkbox.isChecked() and monotonic() >= self.next_highlight:
                self._highlight_progress(job)
                self.next_highlight = monotonic() + 0.25
            done, total = job.done, len(job.paths)
            self.analysis_label.setText(f'{self._tr("analyzing")} {done} / {total} ({100 * done // total}%)')
            self.analysis_timer.start()
            return
        profile = self.analysis_profile
        job = self.analysis_job
        self._stop_analysis()
        try:
            results = future.result()
        except CancelledError:
            return
        except Exception:
            logging.exception("Photo analysis worker failed")
            self.analysis_label.setText(self._tr("analysis_failed"))
            return
        self.analysis_profile = profile
        for image in self.images:
            if image.path in results:
                self.samples[image.path] = results[image.path]
        # A toggle can arrive between the worker's last check and this Qt slot.
        if job.recheck.is_set():
            self._start_analysis(revalidate=True)
            if self.analysis_future is not None:
                return
        self._apply_tag_filters()

    def _highlight_progress(self, job: AnalysisJob) -> None:
        # Only decorate visible rows, without moving them or applying brightness.
        while True:
            try:
                path, sample = job.updates.get_nowait()
            except Empty:
                break
            self.analysis_partial[path] = sample
        rows = [self.file_list.row(item) for item, _ in self._visible_image_items()]
        if not rows:
            return
        first = max(0, min(rows) - 1)
        last = min(self.file_list.count(), max(rows) + 2)
        paths = [self.file_list.item(i).data(Qt.ItemDataRole.UserRole).path for i in range(first, last)]
        samples = {p: self.analysis_partial.get(p, self.samples.get(p)) for p in paths}
        for path in similar_neighbors(paths, samples):
            item = self.file_items_by_path[str(path)]
            if not item.text().startswith("≈ "):
                self._highlight_item(item)

    @staticmethod
    def _highlight_item(item: QListWidgetItem) -> None:
        item.setText("≈ " + item.text())
        item.setForeground(QColor("#b00020"))
        font = item.font()
        font.setBold(True)
        item.setFont(font)

    def _change_analysis(self) -> None:
        enabled = self.similar_checkbox.isChecked()
        self._start_analysis(revalidate=enabled)
        self._refresh_filter_chips()
        if not enabled or self.analysis_future is None:
            self._apply_tag_filters()

    def _change_brightness(self, enabled: bool) -> None:
        self._start_analysis(revalidate=enabled)
        self._refresh_filter_chips()
        if not enabled or self.analysis_future is None:
            self._apply_tag_filters()

    def _apply_brightness(self) -> None:
        if self.analysis_future is None:
            self._apply_tag_filters()

    @profile_filter
    @timed("list_rebuild")
    def _apply_tag_filters(self, preserve_selection: bool = True) -> None:
        scroll = self.file_list.verticalScrollBar().value()
        current = self._current_image()
        current_path = (
            current.path if preserve_selection and current is not None else None
        )
        selected_paths = (
            {image.path for image in self._selected_images()}
            if preserve_selection
            else set()
        )

        self.file_list.setUpdatesEnabled(False)
        # Avoid clearing the preview while replacing a still-visible current item.
        with QSignalBlocker(self.file_list):
            self.file_list.clear()
        self.file_list.reset_range_selection_anchor()
        self.file_items_by_path.clear()
        self.thumbnail_applied_paths_by_source.clear()
        try:
            for image in self.images:
                if self._image_matches_tag_filters(image):
                    self._add_file_list_item(image)
        finally:
            self.file_list.setUpdatesEnabled(True)

        if self.similar_checkbox.isChecked():
            paths = [image.path for image in self.images if str(image.path) in self.file_items_by_path]
            for path in similar_neighbors(paths, self.samples):
                MainWindow._highlight_item(self.file_items_by_path[str(path)])

        restored_current_item: QListWidgetItem | None = None
        for path in selected_paths:
            item = self.file_items_by_path.get(str(path))
            if item is not None:
                item.setSelected(True)
        if current_path is not None:
            restored_current_item = self.file_items_by_path.get(str(current_path))
        if restored_current_item is None and current_path is not None:
            restored_current_item = min(
                self.file_list.selectedItems(), key=self.file_list.row, default=None
            )
        if restored_current_item is not None:
            # Refresh once below, without also invoking _on_current_file_changed.
            with QSignalBlocker(self.file_list):
                self.file_list.setCurrentItem(
                    restored_current_item,
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
            image = restored_current_item.data(Qt.ItemDataRole.UserRole)
            if isinstance(image, ImageFile):
                self.settings.set_selected_image_path(image.path)
                has_raw = self._show_image(image)
                self._refresh_current_image_tags(has_raw=has_raw)
        elif self.file_list.currentItem() is None:
            self.preview.set_image(None)
            if self.preview_window is not None:
                self.preview_window.set_image(None)
            self._refresh_current_image_tags()
            self._set_info_rows([])
            self.settings.set_selected_image_path(None)

        if preserve_selection:
            self.file_list.verticalScrollBar().setValue(scroll)
        self._update_thumbnail_status()
        self._refresh_visible_thumbnail_icons()
        self._schedule_visible_thumbnail_priority()

    def _image_matches_tag_filters(self, image: ImageFile) -> bool:
        # Missing means pending. A completed decode failure is explicitly None.
        if self.bright_checkbox.isChecked() and image.path in self.samples:
            sample = self.samples[image.path]
            if sample is None or sample.brightness < self.brightness.value():
                return False
        if (
            self.raw_developed_filter_checkbox.isChecked()
            and not self._image_has_developed_raw(image)
        ):
            return False

        if self.include_filter_statuses or self.exclude_filter_statuses:
            status = self.tag_store.image_status(image.path)
            image_statuses = self._status_filter_values_for(status)
            if not self.include_filter_statuses.issubset(image_statuses):
                return False
            if not self.exclude_filter_statuses.isdisjoint(image_statuses):
                return False

        if not self.include_filter_tag_ids and not self.exclude_filter_tag_ids:
            return True
        tag_ids = set(self.tag_store.image_tag_ids(image.path))
        if self.include_filter_tag_ids and not set(
            self.include_filter_tag_ids
        ).issubset(tag_ids):
            return False
        if self.exclude_filter_tag_ids and tag_ids.intersection(
            self.exclude_filter_tag_ids
        ):
            return False
        return True

    def _image_has_developed_raw(self, image: ImageFile) -> bool:
        cache_key = str(image.path)
        cached = self.raw_developed_filter_cache.get(cache_key)
        if cached is not None:
            return cached

        raw_paths = self._raw_development_raw_paths_by_source().get(str(image.path), ())
        image_stem = image.path.stem.casefold()
        has_developed_raw = any(
            raw_path.exists()
            and raw_path.is_file()
            and raw_path.stem.casefold() == image_stem
            and raw_path.suffix.casefold() in RAW_EXTENSIONS
            for raw_path in raw_paths
        )
        self.raw_developed_filter_cache[cache_key] = has_developed_raw
        return has_developed_raw

    def _raw_development_raw_paths_by_source(self) -> dict[str, tuple[Path, ...]]:
        if self.raw_development_raw_paths_by_source is None:
            self.raw_development_raw_paths_by_source = (
                self.tag_store.raw_development_raw_paths_by_source_image_path()
            )
        return self.raw_development_raw_paths_by_source

    def _status_filter_values_for(self, status: ImageStatus) -> set[str]:
        values: set[str] = set()
        if status.favorite:
            values.add(STATUS_FILTER_FAVORITE)
        if status.posted:
            values.add(STATUS_FILTER_POSTED)
        return values

    def _refresh_all_file_item_icons(self) -> None:
        self.thumbnail_icon_cache.clear()
        self.thumbnail_applied_paths_by_source.clear()
        for item in self.file_items_by_path.values():
            image = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(image, ImageFile):
                self._set_file_item_placeholder_icon(item, image)
        self._refresh_visible_thumbnail_icons()

    def _refresh_image_item_icon(self, image: ImageFile) -> None:
        item = self.file_items_by_path.get(str(image.path))
        if item is not None:
            self.thumbnail_applied_paths_by_source.pop(str(image.path), None)
            if not self._refresh_file_item_icon(item, image):
                self._schedule_visible_thumbnail_priority()

    def _refresh_file_item_icon(self, item: QListWidgetItem, image: ImageFile) -> bool:
        decoded = self.thumbnail_decoded_images.get(image.path)
        if decoded is None:
            return False
        thumbnail_path, pixels = decoded
        self.thumbnail_decoded_images.move_to_end(image.path)
        source_key = str(image.path)
        if self.thumbnail_applied_paths_by_source.get(source_key) != thumbnail_path:
            item.setIcon(self._thumbnail_icon_for_image(image, thumbnail_path, pixels))
            self.thumbnail_applied_paths_by_source[source_key] = thumbnail_path
        return True

    def _set_file_item_placeholder_icon(
        self, item: QListWidgetItem, image: ImageFile
    ) -> None:
        item.setIcon(self.placeholder_icon)
        self.thumbnail_applied_paths_by_source.pop(str(image.path), None)

    def _thumbnail_icon_for_image(
        self, image: ImageFile, thumbnail_path: str, pixels: QImage
    ) -> QIcon:
        tag_ids = tuple(self.tag_store.image_tag_ids(image.path))
        status = self.tag_store.image_status(image.path)
        cache_key = (
            str(image.path),
            thumbnail_path or "",
            tag_ids,
            status.favorite,
            status.posted,
        )
        cached_icon = self.thumbnail_icon_cache.get(cache_key)
        if cached_icon is not None:
            self.thumbnail_icon_cache.move_to_end(cache_key)
            return cached_icon

        pixmap = QPixmap.fromImage(pixels)
        tags = [
            tag for tag_id in tag_ids
            if (tag := self.tag_store.tag_by_id(tag_id)) is not None
        ]
        if tags:
            pixmap = self._pixmap_with_tag_badges(pixmap, tags)
        if status.favorite or status.posted:
            pixmap = self._pixmap_with_image_status(pixmap, status)
        icon = QIcon(pixmap)
        self.thumbnail_icon_cache[cache_key] = icon
        if len(self.thumbnail_icon_cache) > THUMBNAIL_ICON_CACHE_LIMIT:
            self.thumbnail_icon_cache.popitem(last=False)
        return icon

    def _pixmap_with_tag_badges(self, source: QPixmap, tags: list[Tag]) -> QPixmap:
        pixmap = QPixmap(source)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(painter.font())
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)

        max_badges = max(
            0,
            (pixmap.height() - (TAG_BADGE_MARGIN * 2) + TAG_BADGE_GAP)
            // (TAG_BADGE_HEIGHT + TAG_BADGE_GAP),
        )
        x = pixmap.width() - TAG_BADGE_MARGIN - TAG_BADGE_WIDTH
        y = TAG_BADGE_MARGIN
        for tag in tags[:max_badges]:
            rect = QRect(x, y, TAG_BADGE_WIDTH, TAG_BADGE_HEIGHT)
            self._draw_tag_badge(painter, rect, tag)
            y += TAG_BADGE_HEIGHT + TAG_BADGE_GAP

        painter.end()
        return pixmap

    def _draw_tag_badge(self, painter: QPainter, rect: QRect, tag: Tag) -> None:
        background = self._valid_tag_color(tag)
        text_color = QColor(_readable_text_color(background))
        border_color = QColor(_chip_border_color(background, text_color.name()))
        painter.setPen(border_color)
        painter.setBrush(background)
        painter.drawRoundedRect(rect, TAG_BADGE_HEIGHT // 2, TAG_BADGE_HEIGHT // 2)
        painter.setPen(text_color)
        painter.drawText(
            rect.adjusted(2, 0, -2, 0),
            Qt.AlignmentFlag.AlignCenter,
            tag.name[:2],
        )

    def _pixmap_with_image_status(
        self,
        source: QPixmap,
        status: ImageStatus,
    ) -> QPixmap:
        pixmap = QPixmap(source)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if status.favorite:
            pen = QPen(QColor(FAVORITE_BORDER_COLOR), FAVORITE_BORDER_WIDTH)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            inset = FAVORITE_BORDER_WIDTH // 2
            painter.drawRect(pixmap.rect().adjusted(inset, inset, -inset, -inset))

        if status.posted:
            font = QFont(painter.font())
            font.setPixelSize(10)
            font.setBold(True)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            label_width = max(44, metrics.horizontalAdvance(POSTED_LABEL_TEXT) + 14)
            rect = QRect(
                TAG_BADGE_MARGIN,
                pixmap.height() - TAG_BADGE_MARGIN - POSTED_LABEL_HEIGHT,
                label_width,
                POSTED_LABEL_HEIGHT,
            )
            painter.setPen(QColor("#111827"))
            painter.setBrush(QColor("#e5e7eb"))
            painter.drawRoundedRect(
                rect,
                POSTED_LABEL_HEIGHT // 2,
                POSTED_LABEL_HEIGHT // 2,
            )
            painter.setPen(QColor("#111827"))
            painter.drawText(
                rect.adjusted(4, 0, -4, 0),
                Qt.AlignmentFlag.AlignCenter,
                POSTED_LABEL_TEXT,
            )

        painter.end()
        return pixmap

    def _thumbnail_timer(self, interval_ms: int, callback: Callable) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval_ms)
        timer.timeout.connect(callback)
        return timer

    def _scroll_file_list_to_top(self) -> None:
        self.file_list.scrollToTop()
        self.file_list.verticalScrollBar().setValue(0)

    def _schedule_visible_thumbnail_priority(self, *args: object) -> None:
        if args and isinstance(args[0], int):
            scroll_value = args[0]
            self.thumbnail_scroll_direction = (
                1
                if scroll_value > self.thumbnail_last_scroll_value
                else -1
                if scroll_value < self.thumbnail_last_scroll_value
                else self.thumbnail_scroll_direction
            )
            self.thumbnail_last_scroll_value = scroll_value
            self.thumbnail_scroll_idle_timer.start()
        # A non-restarting timer samples even while scroll events keep arriving.
        if self.file_list.count() and not self.thumbnail_visible_priority_timer.isActive():
            self.thumbnail_visible_priority_timer.start()

    def _prioritize_visible_thumbnails(self) -> None:
        if self.thumbnail_closing:
            return
        visible_items = self._visible_image_items()
        visible_paths = [image.path for _item, image in visible_items]
        self.thumbnail_visible_paths = set(visible_paths)
        self._apply_thumbnail_icons(visible_items)
        priority = dict.fromkeys(visible_paths)
        if not self.thumbnail_scroll_idle_timer.isActive():
            priority.update(dict.fromkeys([
                *self._viewport_thumbnail_prefetch_paths(visible_items),
                *self._nearby_thumbnail_prefetch_paths(),
            ]))
        self.thumbnail_priority_queue = OrderedDict(
            (path, None) for path in priority
            if path not in self.thumbnail_failed_paths
            and path not in self.thumbnail_decoded_images
            and str(path) not in self.thumbnail_applied_paths_by_source
        )
        self._start_next_thumbnail_job()

    def _viewport_thumbnail_prefetch_paths(
        self, visible_items: list[tuple[QListWidgetItem, ImageFile]]
    ) -> list[Path]:
        if THUMBNAIL_PREFETCH_RADIUS <= 0:
            return []

        visible_rows = sorted(self.file_list.row(item) for item, _image in visible_items)
        if not visible_rows:
            return []

        first_row = visible_rows[0]
        last_row = visible_rows[-1]
        paths: list[Path] = []
        for offset in range(1, THUMBNAIL_PREFETCH_RADIUS + 1):
            if self.thumbnail_scroll_direction < 0:
                candidate_rows = (first_row - offset, last_row + offset)
            else:
                candidate_rows = (last_row + offset, first_row - offset)
            for row in candidate_rows:
                path = self._image_path_at_file_list_row(row)
                if path is not None:
                    paths.append(path)
        return paths

    def _nearby_thumbnail_prefetch_paths(self) -> list[Path]:
        if THUMBNAIL_PREFETCH_RADIUS <= 0:
            return []

        current_row = self.file_list.currentRow()
        if current_row < 0:
            return []

        paths: list[Path] = []
        for offset in range(0, THUMBNAIL_PREFETCH_RADIUS + 1):
            candidate_rows = (
                (current_row,)
                if offset == 0
                else (current_row + offset, current_row - offset)
            )
            for row in candidate_rows:
                path = self._image_path_at_file_list_row(row)
                if path is not None:
                    paths.append(path)
        return paths

    def _image_path_at_file_list_row(self, row: int) -> Path | None:
        if row < 0 or row >= self.file_list.count():
            return None
        item = self.file_list.item(row)
        if item is None:
            return None
        image = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(image, ImageFile):
            return image.path
        return None

    def _refresh_visible_thumbnail_icons(self, *_args: object) -> None:
        self._schedule_visible_thumbnail_priority()

    def _apply_visible_thumbnail_icons(self) -> None:
        self._apply_thumbnail_icons(self._visible_image_items())

    def _apply_thumbnail_icons(
        self, visible_items: list[tuple[QListWidgetItem, ImageFile]]
    ) -> None:
        for item, image in visible_items:
            if str(image.path) not in self.thumbnail_applied_paths_by_source:
                self._refresh_file_item_icon(item, image)

    def _visible_image_items(self) -> list[tuple[QListWidgetItem, ImageFile]]:
        viewport_rect = self.file_list.viewport().rect()
        grid_size = self.file_list.gridSize()
        step_x = max(1, grid_size.width() // 2)
        step_y = max(1, grid_size.height() // 2)
        x_values = list(range(viewport_rect.left(), viewport_rect.right() + 1, step_x))
        y_values = list(range(viewport_rect.top(), viewport_rect.bottom() + 1, step_y))
        if not x_values or x_values[-1] != viewport_rect.right():
            x_values.append(viewport_rect.right())
        if not y_values or y_values[-1] != viewport_rect.bottom():
            y_values.append(viewport_rect.bottom())

        visible_items: list[tuple[QListWidgetItem, ImageFile]] = []
        seen_paths: set[Path] = set()
        for y in y_values:
            for x in x_values:
                item = self.file_list.itemAt(QPoint(x, y))
                if item is None:
                    continue
                image = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(image, ImageFile) and image.path not in seen_paths:
                    seen_paths.add(image.path)
                    visible_items.append((item, image))
        return visible_items

    def _start_next_thumbnail_job(self) -> None:
        if self.thumbnail_closing or self.thumbnail_cache_changing:
            return
        active = {path for path, _decode in self.thumbnail_futures.values()}
        scrolling = self.thumbnail_scroll_idle_timer.isActive()
        capacity = 1 if scrolling else THUMBNAIL_WORKER_COUNT
        while len(self.thumbnail_futures) < capacity:
            path = next(
                (candidate for candidate in self.thumbnail_priority_queue
                 if candidate not in active
                 and (not scrolling or candidate in self.thumbnail_visible_paths)),
                None,
            )
            decode = path is not None
            if path is not None:
                self.thumbnail_priority_queue.pop(path)
                self.thumbnail_queue.pop(path, None)
            elif self.thumbnail_queue and not scrolling:
                # Keep viewport work at full priority; avoid a second stream of
                # background reads competing with the sequential analysis pass.
                if self.analysis_future is not None and self.thumbnail_futures:
                    break
                # An ignored worker may still be finishing the previous size.
                # Keep its replacement queued until that slot is released.
                path = next((p for p in self.thumbnail_queue if p not in active), None)
                if path is None:
                    break
                self.thumbnail_queue.pop(path)
                if path in self.thumbnail_finished_paths:
                    continue
            else:
                break
            future = self.thumbnail_executor.submit(
                load_thumbnail_for_display, path, self.thumbnail_cache.cache_dir,
                self.thumbnail_cache.thumbnail_size.width(),
                self.thumbnail_cache.thumbnail_size.height(),
                decode=decode,
            )
            self.thumbnail_futures[future] = (path, decode)
            future.add_done_callback(self._notify_thumbnail_done)
            active.add(path)
        if (
            self._should_create_thumbnails_for_entire_folder()
            and not self.thumbnail_queue_save_timer.isActive()
        ):
            self.thumbnail_queue_save_timer.start()
        self._update_thumbnail_status()

    def _notify_thumbnail_done(self, _future: Future) -> None:
        # Workers only handle QImage; the queued slot owns all GUI objects.
        if not self.thumbnail_closing:
            try:
                self.thumbnail_worker_done.emit()
            except RuntimeError:
                pass  # The window has already been destroyed.

    def _collect_thumbnail_futures(self) -> None:
        if self.thumbnail_closing:
            return
        done = [future for future in self.thumbnail_futures if future.done()]
        if not done:
            return
        visible_ready = False
        for future in done:
            path, decode = self.thumbnail_futures.pop(future)
            if future in self.thumbnail_ignored_futures:
                self.thumbnail_ignored_futures.remove(future)
                continue
            try:
                cache_path, pixels = future.result()
            except Exception:
                cache_path, pixels = None, None
            if not cache_path:
                self.thumbnail_failed_paths.add(path)
                self.thumbnail_priority_queue.pop(path, None)
                continue
            self.thumbnail_finished_paths.add(path)
            if decode and pixels is not None:
                self.thumbnail_decoded_images[path] = (cache_path, pixels)
                self.thumbnail_decoded_images.move_to_end(path)
                if len(self.thumbnail_decoded_images) > THUMBNAIL_DECODED_CACHE_LIMIT:
                    self.thumbnail_decoded_images.popitem(last=False)
                self.thumbnail_priority_queue.pop(path, None)
                visible_ready |= path in self.thumbnail_visible_paths
        if visible_ready and not self.thumbnail_apply_timer.isActive():
            self.thumbnail_apply_timer.start()
        self._start_next_thumbnail_job()

    def _invalidate_thumbnail(self, path: Path) -> None:
        self.thumbnail_decoded_images.pop(path, None)
        self.thumbnail_finished_paths.discard(path)
        self.thumbnail_failed_paths.discard(path)
        self.thumbnail_priority_queue.pop(path, None)
        self.thumbnail_applied_paths_by_source.pop(str(path), None)
        for future, (source, _decode) in self.thumbnail_futures.items():
            if path == source:
                self.thumbnail_ignored_futures.add(future)
                future.cancel()

    def _cancel_thumbnail_worker(self, clear_saved_queue: bool = True) -> None:
        self.thumbnail_ignored_futures.update(self.thumbnail_futures)
        for future in self.thumbnail_futures:
            future.cancel()
        self.thumbnail_queue.clear()
        self.thumbnail_priority_queue.clear()
        self.thumbnail_queue_save_timer.stop()
        self.thumbnail_visible_priority_timer.stop()
        self.thumbnail_scroll_idle_timer.stop()
        self.thumbnail_apply_timer.stop()
        if clear_saved_queue:
            self._save_pending_thumbnails()

    def _update_thumbnail_status(self) -> None:
        if self.current_folder is None:
            return

        remaining = len(self.thumbnail_queue) + sum(
            path not in self.thumbnail_queue for path in self.thumbnail_priority_queue
        ) + len(self.thumbnail_futures)
        is_filtered = bool(
            self.include_filter_statuses
            or self.exclude_filter_statuses
            or self.include_filter_tag_ids
            or self.exclude_filter_tag_ids
            or self.bright_checkbox.isChecked()
            or self.raw_developed_filter_checkbox.isChecked()
            or self.ignore_folder_structure_filter_checkbox.isChecked()
        )
        if remaining:
            key = "filtered_thumbnail_queue" if is_filtered else "thumbnail_queue"
            self.status.setText(
                self._tr(
                    key,
                    count=self.file_list.count(),
                    shown=self.file_list.count(),
                    total=len(self.images),
                    folder=self.current_folder,
                    remaining=remaining,
                )
            )
        else:
            key = "filtered_image_count" if is_filtered else "image_count"
            self.status.setText(
                self._tr(
                    key,
                    count=self.file_list.count(),
                    shown=self.file_list.count(),
                    total=len(self.images),
                    folder=self.current_folder,
                )
            )

    def _resume_pending_thumbnails(self) -> None:
        if self._should_create_thumbnails_for_visible_files_only():
            self.settings.set_pending_thumbnail_paths([])
            return

        self.thumbnail_queue.update(
            dict.fromkeys(self.settings.pending_thumbnail_paths())
        )
        if self.thumbnail_queue:
            self.thumbnail_visible_priority_timer.start(0)

    def _save_pending_thumbnails(self) -> None:
        if self._should_create_thumbnails_for_visible_files_only():
            self.settings.set_pending_thumbnail_paths([])
            return

        pending_paths = list(self.thumbnail_queue)
        pending_paths.extend(
            path for future, (path, _decode) in self.thumbnail_futures.items()
            if future not in self.thumbnail_ignored_futures
        )
        self.settings.set_pending_thumbnail_paths(pending_paths)

    def _should_create_thumbnails_for_visible_files_only(self) -> bool:
        return self.thumbnail_generation_mode == THUMBNAIL_GENERATION_VISIBLE

    def _should_create_thumbnails_for_entire_folder(self) -> bool:
        return self.thumbnail_generation_mode == THUMBNAIL_GENERATION_FOLDER

    def _update_thumbnail_geometry(self) -> None:
        size = self.thumbnail_cache.thumbnail_size
        self.file_list.setIconSize(size)
        self.file_list.setGridSize(size + QSize(30, 48))

    def _change_thumbnail_cache(self, destination: Path, migrate: bool) -> bool:
        dialog = ThumbnailCacheProgressDialog(self)
        source = self.thumbnail_cache.cache_dir
        active = tuple(self.thumbnail_futures)
        restart_analysis = self.analysis_future is not None
        if restart_analysis:
            self._stop_analysis()
        # Drain any cancelled job still writing to the old location.
        active += (self.analysis_executor.submit(lambda: None),)
        report = dialog.progress.emit
        cancelled = dialog.cancel_requested.is_set

        def transfer() -> int:
            # Use a worker-local QSettings instance, never a GUI-thread object.
            pending = active
            while pending:
                if cancelled():
                    raise CancelledError
                _, pending = wait(pending, timeout=0.1)
            return relocate_thumbnail_cache(
                source, destination, migrate=migrate,
                save_location=AppSettings().set_thumbnail_cache_dir,
                progress=report,
                cancelled=cancelled,
            )

        self.mobile_dialog.stop()
        active += self.mobile_dialog.pending_requests()
        self.thumbnail_cache_changing = True
        try:
            future = self.thumbnail_executor.submit(transfer)
            future.add_done_callback(lambda _: dialog.completed.emit())
            dialog.exec()
            remaining = future.result()
        except CancelledError:
            return False
        except (OSError, ValueError, RuntimeError) as exc:
            error = (
                self._tr("thumbnail_cache_overlap")
                if isinstance(exc, ValueError) else str(exc)
            )
            QMessageBox.warning(
                self, self._tr("thumbnail_cache_dir"),
                self._tr("thumbnail_cache_error", error=error),
            )
            return False
        finally:
            dialog.deleteLater()
            self.thumbnail_cache_changing = False
            self.thumbnail_visible_priority_timer.start(0)
            if restart_analysis:
                QTimer.singleShot(0, self._start_analysis)

        self.thumbnail_cache.cache_dir = destination
        self.internal_dirs = internal_directories(
            destination, self.settings.thumbnail_cache_history()
        )
        if any(destination.is_relative_to(root) or root.is_relative_to(destination)
               for root in self.roots):
            self._refresh_folder_tree(select_path=self.current_folder)
        if remaining:
            QMessageBox.warning(
                self, self._tr("thumbnail_cache_dir"),
                self._tr("thumbnail_cache_left", count=remaining),
            )
        return True

    def _apply_thumbnail_settings(
        self, size: str, mode: str, *, cache_changed: bool = False
    ) -> None:
        if (
            size == self.thumbnail_size
            and mode == self.thumbnail_generation_mode
            and not cache_changed
        ):
            return

        pending = list(self.thumbnail_queue)
        pending.extend(
            path for future, (path, _decode) in self.thumbnail_futures.items()
            if future not in self.thumbnail_ignored_futures
        )
        self._cancel_thumbnail_worker(clear_saved_queue=False)
        self.thumbnail_generation_mode = mode
        self.settings.set_thumbnail_generation_mode(mode)
        self.thumbnail_failed_paths.clear()
        if size != self.thumbnail_size or cache_changed:
            self.thumbnail_size = size
            self.settings.set_thumbnail_size(size)
            for action in self.thumbnail_size_group.actions():
                action.setChecked(action.data() == size)
            self.thumbnail_cache.thumbnail_size = QSize(*THUMBNAIL_SIZES[size])
            self.thumbnail_decoded_images.clear()
            self.thumbnail_finished_paths.clear()
            self.thumbnail_visible_paths.clear()
            self.placeholder_icon = QIcon(self._make_placeholder_thumbnail())
            self._update_thumbnail_geometry()
            self._refresh_all_file_item_icons()
            self._schedule_current_file_list_visibility_check()

        if self._should_create_thumbnails_for_entire_folder():
            self.thumbnail_queue.update(dict.fromkeys(pending))
            self.thumbnail_queue.update(
                (image.path, None) for image in self.images
                if image.path not in self.thumbnail_finished_paths
            )
        self._save_pending_thumbnails()
        self.thumbnail_visible_priority_timer.start(0)
        self._update_thumbnail_status()

    def _make_placeholder_thumbnail(self) -> QPixmap:
        placeholder = QPixmap(self.thumbnail_cache.thumbnail_size)
        placeholder.fill(Qt.GlobalColor.darkGray)
        return placeholder

    def _on_current_file_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        if current is None:
            self.preview.set_image(None)
            self._refresh_current_image_tags()
            self._set_info_rows([])
            self.settings.set_selected_image_path(None)
            return

        image = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(image, ImageFile):
            return
        self.settings.set_selected_image_path(image.path)
        self._show_image(image)
        self._refresh_current_image_tags()
        self._schedule_visible_thumbnail_priority()

    def _restore_or_clear_selected_image(self, folder: Path) -> bool:
        selected_path = (
            self.restore_selected_image_path or self.settings.selected_image_path()
        )
        if selected_path is None or selected_path.parent != folder:
            self.settings.set_selected_image_path(None)
            self.restore_selected_image_path = None
            return False

        item = self.file_items_by_path.get(str(selected_path))
        if item is None:
            self.settings.set_selected_image_path(None)
            self.restore_selected_image_path = None
            return False

        self.file_list.setCurrentItem(item)
        self._scroll_file_list_item_to_center(item)
        for delay_ms in (0, 50, 150):
            QTimer.singleShot(
                delay_ms,
                lambda path=selected_path: self._scroll_image_path_to_center(path),
            )
        self.restore_selected_image_path = None
        return True

    def _scroll_image_path_to_center(self, path: Path) -> None:
        item = self.file_items_by_path.get(str(path))
        if item is not None:
            self._scroll_file_list_item_to_center(item)

    def _scroll_file_list_item_to_center(self, item: QListWidgetItem) -> None:
        row = self.file_list.row(item)
        if row < 0:
            return

        self.file_list.doItemsLayout()
        grid_size = self.file_list.gridSize()
        if grid_size.width() <= 0 or grid_size.height() <= 0:
            self.file_list.scrollToItem(
                item,
                QAbstractItemView.ScrollHint.PositionAtCenter,
            )
            return

        viewport_size = self.file_list.viewport().size()
        columns = max(1, viewport_size.width() // grid_size.width())
        item_line = row // columns
        target_top = item_line * grid_size.height()
        centered_value = target_top - max(
            0,
            (viewport_size.height() - grid_size.height()) // 2,
        )

        scroll_bar = self.file_list.verticalScrollBar()
        scroll_bar.setValue(
            max(scroll_bar.minimum(), min(scroll_bar.maximum(), centered_value))
        )

    def _schedule_current_file_list_visibility_check(self) -> None:
        if self.file_list.currentItem() is None:
            return
        for delay_ms in (0, 80):
            QTimer.singleShot(delay_ms, self._ensure_current_file_list_item_visible)

    def _ensure_current_file_list_item_visible(self) -> None:
        item = self.file_list.currentItem()
        if item is None:
            return

        self.file_list.doItemsLayout()
        item_rect = self.file_list.visualItemRect(item)
        if item_rect.isValid() and self.file_list.viewport().rect().intersects(
            item_rect
        ):
            return

        self._scroll_file_list_item_to_center(item)

    @timed("preview")
    def _show_image(self, image: ImageFile) -> bool:
        self.preview.set_image(image.path)
        if self.preview_window is not None:
            self.preview_window.set_image(image.path)
        return self._show_info(image.path, image.root)

    def open_preview_window(self) -> None:
        if self.preview_window is None:
            self.preview_window = PreviewWindow()
            self.preview_window.closed.connect(self._on_preview_window_closed)
            self.preview_window.navigate_requested.connect(self._move_current_file)
            self.preview_window.context_menu_requested.connect(
                self._open_preview_context_menu
            )
        current = self.file_list.currentItem()
        if current is not None:
            image = current.data(Qt.ItemDataRole.UserRole)
            if isinstance(image, ImageFile):
                self.preview_window.set_image(image.path)
        self.preview_window.show()
        self.preview_window.raise_()

    def _on_preview_window_closed(self) -> None:
        self.preview_window = None

    def open_photo_editorial(
        self, images: list[ImageFile] | None = None
    ) -> None:
        selected_images = images if images is not None else self._selected_images()
        if len(selected_images) < MIN_EDITORIAL_PHOTOS:
            QMessageBox.information(
                self,
                self._tr("photo_editorial_selection_title"),
                self._tr(
                    "photo_editorial_selection_message",
                    minimum=MIN_EDITORIAL_PHOTOS,
                ),
            )
            return

        if self.photo_editorial_window is not None:
            self.photo_editorial_window.show()
            self.photo_editorial_window.raise_()
            self.photo_editorial_window.activateWindow()
            return

        text_keys = (
            "window_title",
            "format",
            "format_magazine",
            "format_newspaper",
            "format_photo_essay",
            "format_profile",
            "layout",
            "font",
            "title_font",
            "body_font",
            "accent_font",
            "header_text",
            "footer_text",
            "publication_title",
            "another_layout",
            "layout_with_limit",
            "layout_magazine_asymmetric",
            "layout_magazine_overlay",
            "layout_newspaper_photo_news",
            "layout_newspaper_columns",
            "layout_newspaper_mosaic",
            "layout_essay_hero",
            "layout_essay_gallery",
            "layout_profile_portrait",
            "layout_profile_banner",
            "layout_profile_atlas",
            "basic_information",
            "title",
            "subtitle",
            "lead",
            "category",
            "date",
            "author",
            "pull_quote",
            "article_sections",
            "section_heading",
            "section_body",
            "section_number",
            "profile_fields",
            "profile_label",
            "profile_value",
            "body",
            "selected_photos",
            "layout_photo_count",
            "caption",
            "title_placeholder",
            "subtitle_placeholder",
            "lead_placeholder",
            "pull_quote_placeholder",
            "section_heading_placeholder",
            "section_body_placeholder",
            "body_placeholder",
            "caption_placeholder",
            "hero_photo",
            "set_hero",
            "crop_photo",
            "crop_title",
            "crop_horizontal",
            "crop_vertical",
            "crop_zoom",
            "crop_reset",
            "crop_help",
            "add",
            "remove",
            "move_up",
            "move_down",
            "copy_image",
            "view_full_resolution",
            "proof_help",
            "close_proof",
            "output_warning_title",
            "output_warning_continue",
            "copied_image",
            "save_png",
            "import_project",
            "export_project",
            "import_project_title",
            "export_project_title",
            "project_filename",
            "project_filter",
            "project_error_title",
            "project_invalid",
            "project_exported",
            "project_imported",
            "photo_limit_reached",
            "field_overflow",
            "select_article_photo",
            "photo_selection_title",
            "missing_photos",
            "text_overflow",
            "default_filename",
            "save_dialog_title",
            "png_filter",
            "overwrite_title",
            "overwrite_message",
            "save_failed_title",
            "save_failed_message",
            "save_complete_title",
            "save_complete_message",
        )
        texts = {
            key: self._tr(f"photo_editorial_{key}") for key in text_keys
        }
        self.photo_editorial_window = PhotoEditorialWindow(
            selected_images,
            texts,
            self.settings.photo_editorial_font_size(),
        )
        self.photo_editorial_window.closed.connect(
            self._on_photo_editorial_window_closed
        )
        self.photo_editorial_window.show()
        self.photo_editorial_window.raise_()

    def _on_photo_editorial_window_closed(self) -> None:
        self.photo_editorial_window = None

    def start_slideshow_from_main_window(self) -> None:
        screen = None
        if self.windowHandle() is not None:
            screen = self.windowHandle().screen()
        if screen is None:
            screen = QApplication.screenAt(self.frameGeometry().center())
        self._start_slideshow(screen.geometry() if screen is not None else None)

    def start_slideshow_from_position(self, global_position: QPoint) -> None:
        screen = QApplication.screenAt(global_position)
        self._start_slideshow(screen.geometry() if screen is not None else None)

    def _start_slideshow(self, screen_geometry: QRect | None) -> None:
        image_paths = self._listed_image_paths()
        if not image_paths:
            return

        current = self._current_image()
        start_index = 0
        if current is not None:
            try:
                start_index = image_paths.index(current.path)
            except ValueError:
                pass

        if self.slideshow_window is not None:
            old_window = self.slideshow_window
            self.slideshow_window = None
            old_window.close()
        self.slideshow_window = SlideshowWindow(
            image_paths,
            start_index,
            self.settings.slideshow_settings(),
            self._tr("exit_slideshow"),
            self.settings.slideshow_navigation_settings(),
            self.settings.set_slideshow_navigation_settings,
            {
                "show_navigation": self._tr("show_slideshow_navigation"),
                "navigation_title": self._tr("slideshow_navigation_title"),
                "previous": self._tr("previous_photo"),
                "next": self._tr("next_photo"),
                "exit": self._tr("exit_slideshow"),
                "close_panel": self._tr("close_panel"),
            },
            screen_geometry,
        )
        self.slideshow_window.closed.connect(self._on_slideshow_window_closed)
        self.slideshow_window.start()

    def _on_slideshow_window_closed(self) -> None:
        self.slideshow_window = None

    def _open_image_editor_for_current_image(self) -> None:
        image = self._current_image()
        if image is not None:
            self._open_image_editor_for_image(image)

    def _open_image_editor_for_image(self, image: ImageFile) -> None:
        existing = self.image_editor_windows.get(image.path)
        if existing is not None:
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return

        text_keys = (
            "window_title",
            "load_failed",
            "selection",
            "tool",
            "crop_bounds",
            "tool_rectangle",
            "tool_ellipse",
            "tool_freehand",
            "aspect",
            "aspect_free",
            "apply_crop",
            "crop_enabled",
            "clear_selection",
            "effects",
            "blur_strength",
            "apply_blur",
            "mosaic_size",
            "apply_mosaic",
            "cancel_preview",
            "preview_pending",
            "undo",
            "reset",
            "output_preview",
            "output_help",
            "copy",
            "save_as",
            "crop_applied",
            "blur_applied",
            "mosaic_applied",
            "undone",
            "reset_done",
            "preview_unavailable",
            "copied",
            "save_title",
            "image_filter",
            "save_failed_title",
            "save_failed",
            "save_separate_file",
            "saved",
        )
        texts = {key: self._tr(f"image_editor_{key}") for key in text_keys}
        try:
            window = ImageEditorWindow(
                image.path,
                texts,
                lambda edited, path: self._apply_copy_behavior_to_image(
                    edited,
                    self.settings.copy_behavior(),
                    path,
                ),
                settings=self.settings,
            )
        except ValueError as exc:
            QMessageBox.warning(self, self._tr("edit_image"), str(exc))
            return
        self.image_editor_windows[image.path] = window
        window.closed.connect(
            lambda path=image.path, target=window: self._forget_image_editor(
                path, target
            )
        )
        window.copied.connect(lambda target=image: self._on_edited_image_copied(target))
        window.saved.connect(self._on_edited_image_saved)
        window.show()
        window.raise_()

    def _forget_image_editor(
        self, path: Path, window: ImageEditorWindow
    ) -> None:
        if self.image_editor_windows.get(path) is window:
            self.image_editor_windows.pop(path, None)

    def _on_edited_image_copied(self, image: ImageFile) -> None:
        copy_behavior = self.settings.copy_behavior()
        self._add_copy_auto_tags(image, copy_behavior.auto_tag_ids or [])
        if copy_behavior.mark_posted_on_copy:
            self._set_status_for_target_images(posted=True, images=[image])
        self.status.setText(self._tr("image_editor_copied"))

    def _on_edited_image_saved(self, path: Path) -> None:
        self.analysis_executor.submit(forget_samples, {path})
        if self.current_folder is not None and (
            path.parent == self.current_folder or any(image.path == path for image in self.images)
        ):
            self.load_folder_images(self.current_folder, preserve_view_state=True)

    def _open_raw_development_for_current_image(self) -> None:
        image = self._current_image()
        if image is None:
            return
        self._open_raw_development_for_image(image)

    def _open_raw_development_for_image(self, image: ImageFile) -> None:
        for existing in self.raw_development_windows:
            if existing.source_image_path == image.path:
                if existing.isMinimized():
                    existing.showNormal()
                existing.raise_()
                existing.activateWindow()
                return
        raw_path = find_raw_file_for_image(image.path, image.root)
        if raw_path is None:
            QMessageBox.warning(
                self, self._tr("develop_raw"), self._tr("raw_file_not_found")
            )
            return
        if not RawDevelopmentWindow.can_open(raw_path):
            QMessageBox.warning(
                self,
                self._tr("develop_raw"),
                self._tr("unsupported_raw_file", name=raw_path.name),
            )
            return
        if not RawDevelopmentWindow.dependencies_available():
            QMessageBox.warning(
                self,
                self._tr("develop_raw"),
                self._tr("raw_development_dependencies_missing"),
            )
            return

        saved_settings = self.tag_store.raw_development_settings(raw_path, image.path)
        window = RawDevelopmentWindow(
            raw_path,
            source_image_path=image.path,
            initial_settings=saved_settings.settings
            if saved_settings is not None
            else None,
            language=self.language,
            save_settings=self.tag_store.set_raw_development_settings,
        )
        window.developed.connect(self._on_raw_developed)
        window.settings_saved.connect(self._on_raw_settings_saved)
        window.closed.connect(
            lambda target=window: self._forget_raw_development_window(target)
        )
        self.raw_development_windows.append(window)
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry().adjusted(16, 16, -16, -48)
            window.resize(window.size().boundedTo(available.size()))
            window.move(available.center() - window.rect().center())
        window.show()
        window.raise_()

    def _forget_raw_development_window(self, window: RawDevelopmentWindow) -> None:
        try:
            self.raw_development_windows.remove(window)
        except ValueError:
            pass

    def _on_raw_settings_saved(self, source_image_path: Path) -> None:
        self.raw_development_raw_paths_by_source = None
        self.raw_developed_filter_cache.pop(str(source_image_path), None)
        if self.raw_developed_filter_checkbox.isChecked():
            self._apply_tag_filters()
        self.status.setText(self._tr("raw_development_settings_saved"))

    def _on_raw_developed(self, path: Path) -> None:
        self.analysis_executor.submit(forget_samples, {path})
        image = next((image for image in self.images if image.path == path), None)
        if image is None:
            if path.parent == self.current_folder:
                self.load_folder_images(self.current_folder, preserve_view_state=True)
            return

        self.thumbnail_icon_cache.clear()
        self._invalidate_thumbnail(path)
        self.samples.pop(path, None)
        self._stop_analysis()
        self._start_analysis()
        self._refresh_image_item_icon(image)
        if self._current_image() == image:
            self.preview.set_image(image.path)
            if self.preview_window is not None:
                self.preview_window.set_image(image.path)
            self._show_info(image.path, image.root)

    def _move_current_file(self, offset: int) -> None:
        if self.file_list.count() == 0 or offset == 0:
            return

        current_row = self.file_list.currentRow()
        if current_row < 0:
            target_row = 0 if offset > 0 else self.file_list.count() - 1
        else:
            target_row = max(
                0,
                min(self.file_list.count() - 1, current_row + offset),
            )
        if target_row == current_row:
            return

        item = self.file_list.item(target_row)
        if item is None:
            return
        self.file_list.setCurrentItem(
            item,
            QItemSelectionModel.SelectionFlag.ClearAndSelect,
        )
        self.file_list.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _show_info(self, path: Path, root: Path) -> bool:
        metadata = read_image_metadata(path)
        raw_path = find_raw_file_for_image(path, root)
        rows: list[tuple[str, str]] = [
            (self._tr("file_name"), path.name),
            (self._tr("raw_file"), str(raw_path) if raw_path is not None else ""),
            (self._tr("full_path"), str(path)),
            (self._tr("root_folder"), str(root)),
            (self._tr("folder"), str(path.parent)),
            (self._tr("extension"), path.suffix.lower()),
        ]
        status = self.tag_store.image_status(path)
        status_names: list[str] = []
        if status.favorite:
            status_names.append(self._tr("status_favorite"))
        if status.posted:
            status_names.append(self._tr("status_posted"))
        if status_names:
            rows.append((self._tr("image_status"), ", ".join(status_names)))

        try:
            stat = path.stat()
            created = creation_ns(path, stat)
            captured_rows = [
                self._localized_info_row(row)
                for row in metadata.rows
                if row[0] == "撮影日時"
            ]
            rows.extend(
                [
                    (self._tr("file_size"), self._format_size(stat.st_size)),
                    *captured_rows,
                    (
                        self._tr("created_at"),
                        datetime.fromtimestamp(created // 1_000_000_000).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        )
                        if created is not None else self._tr("date_unavailable"),
                    ),
                    (
                        self._tr("updated_at"),
                        datetime.fromtimestamp(stat.st_mtime).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                    ),
                ]
            )
        except OSError as exc:
            rows.append((self._tr("file_status"), self._tr("unavailable", error=exc)))

        reader = QImageReader(str(path))
        size = reader.size()
        if size.isValid() and metadata.width is None and metadata.height is None:
            rows.append((self._tr("dimensions"), f"{size.width()} x {size.height()}"))

        rows.extend(
            self._localized_info_row(row)
            for row in metadata.rows
            if row[0] != "撮影日時"
        )

        self._set_info_rows(rows)
        return raw_path is not None

    def _reload_filter_tag_combos(self) -> None:
        available_tag_ids = self._tag_ids_in_current_folder()
        self._reload_filter_tag_combo(
            self.include_filter_combo,
            self._tr("include_tag_placeholder"),
            self.include_filter_tag_ids,
            available_tag_ids,
        )
        self._reload_filter_tag_combo(
            self.exclude_filter_combo,
            self._tr("exclude_tag_placeholder"),
            self.exclude_filter_tag_ids,
            available_tag_ids,
        )
        has_tags = bool(available_tag_ids)
        self.include_filter_combo.setEnabled(has_tags)
        self.exclude_filter_combo.setEnabled(has_tags)

    def _reload_filter_tag_combo(
        self,
        combo: QComboBox,
        placeholder: str,
        selected_tag_ids: list[str],
        available_tag_ids: set[str],
    ) -> None:
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(placeholder, None)
            selected_ids = set(selected_tag_ids)
            for tag in sorted(self.tag_store.tags, key=self._tag_sort_key):
                if tag.id in selected_ids or tag.id not in available_tag_ids:
                    continue
                combo.addItem(
                    self._tag_color_icon(tag),
                    self._tag_display_name(tag),
                    tag.id,
                )
                self._apply_tag_combo_item_style(combo, combo.count() - 1, tag)
            combo.setCurrentIndex(0)
        finally:
            combo.blockSignals(False)

    def _tag_ids_in_current_folder(self) -> set[str]:
        tag_ids: set[str] = set()
        for image in self.images:
            tag_ids.update(self.tag_store.image_tag_ids(image.path))
        valid_tag_ids = {tag.id for tag in self.tag_store.tags}
        return tag_ids.intersection(valid_tag_ids)

    def _refresh_filter_chips(self) -> None:
        self._refresh_filter_chip_layout(
            self.include_filter_chip_layout,
            self.include_filter_tag_ids,
            self._remove_include_filter_tag,
        )
        self._refresh_filter_chip_layout(
            self.exclude_filter_chip_layout,
            self.exclude_filter_tag_ids,
            self._remove_exclude_filter_tag,
        )
        has_include_filters = bool(self.include_filter_tag_ids)
        has_exclude_filters = bool(self.exclude_filter_tag_ids)
        self.clear_include_filter_button.setEnabled(has_include_filters)
        self.clear_exclude_filter_button.setEnabled(has_exclude_filters)
        self.clear_all_filter_button.setEnabled(self._has_active_filters())

    def _has_active_filters(self) -> bool:
        return (
            bool(self.include_filter_tag_ids)
            or bool(self.exclude_filter_tag_ids)
            or bool(self.include_filter_statuses)
            or bool(self.exclude_filter_statuses)
            or self.bright_checkbox.isChecked()
            or self.raw_developed_filter_checkbox.isChecked()
            or self.ignore_folder_structure_filter_checkbox.isChecked()
        )

    def _refresh_status_filter_controls(self) -> None:
        controls = (
            (
                self.include_favorite_filter_checkbox,
                STATUS_FILTER_FAVORITE in self.include_filter_statuses,
            ),
            (
                self.include_posted_filter_checkbox,
                STATUS_FILTER_POSTED in self.include_filter_statuses,
            ),
            (
                self.exclude_favorite_filter_checkbox,
                STATUS_FILTER_FAVORITE in self.exclude_filter_statuses,
            ),
            (
                self.exclude_posted_filter_checkbox,
                STATUS_FILTER_POSTED in self.exclude_filter_statuses,
            ),
        )
        for checkbox, checked in controls:
            checkbox.blockSignals(True)
            try:
                checkbox.setChecked(checked)
            finally:
                checkbox.blockSignals(False)

    def _set_status_filter(
        self,
        target_statuses: set[str],
        opposite_statuses: set[str],
        status: str,
        checked: bool,
    ) -> None:
        if checked:
            target_statuses.add(status)
            opposite_statuses.discard(status)
        else:
            target_statuses.discard(status)
        self._refresh_status_filter_controls()
        self._refresh_filter_chips()
        self._apply_tag_filters()

    def _refresh_filter_chip_layout(
        self,
        layout: FlowLayout,
        tag_ids: list[str],
        remove_callback,
    ) -> None:
        layout.clear()
        for tag_id in tag_ids:
            tag = self.tag_store.tag_by_id(tag_id)
            if tag is None:
                continue
            chip = TagChip(
                text=self._tag_display_name(tag),
                color=tag.color,
                tooltip=self._tag_tooltip(tag),
                remove_tooltip=self._tr("remove_filter_tag"),
            )
            chip.remove_button.clicked.connect(
                lambda _checked=False, selected_tag_id=tag.id: remove_callback(
                    selected_tag_id
                )
            )
            layout.addWidget(chip)

    def _add_include_filter_tag(self, *_args: object) -> None:
        tag_id = self.include_filter_combo.currentData()
        if not isinstance(tag_id, str):
            self.include_filter_combo.setCurrentIndex(0)
            return
        self.exclude_filter_tag_ids = [
            existing_id
            for existing_id in self.exclude_filter_tag_ids
            if existing_id != tag_id
        ]
        self._add_filter_tag(self.include_filter_tag_ids, tag_id)

    def _add_exclude_filter_tag(self, *_args: object) -> None:
        tag_id = self.exclude_filter_combo.currentData()
        if not isinstance(tag_id, str):
            self.exclude_filter_combo.setCurrentIndex(0)
            return
        self.include_filter_tag_ids = [
            existing_id
            for existing_id in self.include_filter_tag_ids
            if existing_id != tag_id
        ]
        self._add_filter_tag(self.exclude_filter_tag_ids, tag_id)

    def _add_filter_tag(self, tag_ids: list[str], tag_id: str) -> None:
        if tag_id not in tag_ids:
            tag_ids.append(tag_id)
        self._reload_filter_tag_combos()
        self._refresh_filter_chips()
        self._apply_tag_filters()

    def _remove_include_filter_tag(self, tag_id: str) -> None:
        self.include_filter_tag_ids = [
            existing_id
            for existing_id in self.include_filter_tag_ids
            if existing_id != tag_id
        ]
        self._reload_filter_tag_combos()
        self._refresh_filter_chips()
        self._apply_tag_filters()

    def _remove_exclude_filter_tag(self, tag_id: str) -> None:
        self.exclude_filter_tag_ids = [
            existing_id
            for existing_id in self.exclude_filter_tag_ids
            if existing_id != tag_id
        ]
        self._reload_filter_tag_combos()
        self._refresh_filter_chips()
        self._apply_tag_filters()

    def _clear_include_filter_tags(self) -> None:
        if not self.include_filter_tag_ids:
            return
        self.include_filter_tag_ids.clear()
        self._reload_filter_tag_combos()
        self._refresh_filter_chips()
        self._apply_tag_filters()

    def _clear_exclude_filter_tags(self) -> None:
        if not self.exclude_filter_tag_ids:
            return
        self.exclude_filter_tag_ids.clear()
        self._reload_filter_tag_combos()
        self._refresh_filter_chips()
        self._apply_tag_filters()

    def _clear_all_filter_tags(self) -> None:
        if not self._has_active_filters():
            return
        scope_changed = self.ignore_folder_structure_filter_checkbox.isChecked()
        self.include_filter_statuses.clear()
        self.exclude_filter_statuses.clear()
        self.include_filter_tag_ids.clear()
        self.exclude_filter_tag_ids.clear()
        for checkbox in (
            self.bright_checkbox,
            self.raw_developed_filter_checkbox,
            self.ignore_folder_structure_filter_checkbox,
        ):
            with QSignalBlocker(checkbox):
                checkbox.setChecked(False)
        self.brightness.setEnabled(False)
        self._start_analysis()
        self._refresh_status_filter_controls()
        self._refresh_filter_chips()
        if scope_changed:
            self.load_folder_images(self.current_folder, preserve_view_state=True)
        else:
            self._reload_filter_tag_combos()
            self._apply_tag_filters()

    def _toggle_ignore_folder_structure_filter(self, _checked: bool) -> None:
        self._refresh_filter_chips()
        self.load_folder_images(self.current_folder, preserve_view_state=True)

    def _toggle_raw_developed_filter(self, _checked: bool) -> None:
        self._refresh_filter_chips()
        self._apply_tag_filters()

    def _refresh_after_tag_data_change(self) -> None:
        if self.ignore_folder_structure_filter_checkbox.isChecked():
            self.load_folder_images(self.current_folder, preserve_view_state=True)
            self._refresh_folder_tag_icons()
            return
        self._apply_tag_filters()
        self._refresh_current_image_tags()
        self._refresh_all_file_item_icons()
        self._refresh_folder_tag_icons()

    def _reload_add_tag_combo(self) -> None:
        current_tag_id = self.add_tag_combo.currentData()
        self.add_tag_combo.blockSignals(True)
        try:
            self.add_tag_combo.clear()
            self.add_tag_combo.addItem(self._tr("add_tag_placeholder"), None)
            for tag in sorted(self._enabled_tags(), key=self._tag_sort_key):
                self.add_tag_combo.addItem(
                    self._tag_color_icon(tag),
                    self._tag_display_name(tag),
                    tag.id,
                )
                self._apply_tag_combo_item_style(
                    self.add_tag_combo,
                    self.add_tag_combo.count() - 1,
                    tag,
                )
            self._select_combo_data(self.add_tag_combo, current_tag_id)
        finally:
            self.add_tag_combo.blockSignals(False)

    def _reload_add_related_tag_combo(self) -> None:
        current_tag_id = self.add_related_tag_combo.currentData()
        self.add_related_tag_combo.blockSignals(True)
        try:
            self.add_related_tag_combo.clear()
            self.add_related_tag_combo.addItem(
                self._tr("add_related_tag_placeholder"),
                None,
            )
            for tag in self._related_tag_candidates_for_current_folder():
                self.add_related_tag_combo.addItem(
                    self._tag_color_icon(tag),
                    self._tag_display_name(tag),
                    tag.id,
                )
                self._apply_tag_combo_item_style(
                    self.add_related_tag_combo,
                    self.add_related_tag_combo.count() - 1,
                    tag,
                )
            self._select_combo_data(self.add_related_tag_combo, current_tag_id)
        finally:
            self.add_related_tag_combo.blockSignals(False)

    def _refresh_current_image_tags(self, *, has_raw: bool | None = None) -> None:
        self.tag_chip_layout.clear()
        self._reload_add_related_tag_combo()
        image = self._current_image()
        enabled = image is not None
        self.copy_image_button.setEnabled(enabled)
        self.image_edit_button.setEnabled(enabled)
        self.image_edit_action.setEnabled(enabled)
        self.copy_tweet_text_button.setEnabled(enabled)
        self.open_tweet_button.setEnabled(enabled)
        if has_raw is None and image is not None:
            has_raw = find_raw_file_for_image(image.path, image.root) is not None
        self.raw_develop_button.setEnabled(enabled and bool(has_raw))
        self.add_tag_combo.setEnabled(enabled and bool(self._enabled_tags()))
        self.add_related_tag_combo.setEnabled(
            enabled and self.add_related_tag_combo.count() > 1
        )
        self._refresh_current_image_status_controls()
        if image is None:
            return

        for tag_id in self.tag_store.image_tag_ids(image.path):
            tag = self.tag_store.tag_by_id(tag_id)
            if tag is None:
                continue
            chip = TagChip(
                text=self._tag_display_name(tag),
                color=tag.color,
                tooltip=self._tag_tooltip(tag),
                remove_tooltip=self._tr("remove_tag"),
            )
            chip.tag_button.clicked.connect(
                lambda _checked=False, selected_tag_id=tag.id: self._filter_by_tag(
                    selected_tag_id
                )
            )
            chip.remove_button.clicked.connect(
                lambda _checked=False, assigned_tag_id=tag.id: (
                    self._remove_tag_from_current_image(assigned_tag_id)
                )
            )
            self.tag_chip_layout.addWidget(chip)

    def _refresh_current_image_status_controls(self) -> None:
        image = self._current_image()
        enabled = image is not None
        status = (
            self.tag_store.image_status(image.path)
            if image is not None
            else ImageStatus()
        )
        for checkbox, checked in (
            (self.favorite_checkbox, status.favorite),
            (self.posted_checkbox, status.posted),
        ):
            checkbox.blockSignals(True)
            try:
                checkbox.setEnabled(enabled)
                checkbox.setChecked(checked)
            finally:
                checkbox.blockSignals(False)

    def _set_favorite_for_target_images(self, favorite: bool) -> None:
        self._set_status_for_target_images(favorite=favorite)

    def _set_posted_for_target_images(self, posted: bool) -> None:
        self._set_status_for_target_images(posted=posted)

    def _set_status_for_target_images(
        self,
        favorite: bool | None = None,
        posted: bool | None = None,
        images: list[ImageFile] | None = None,
    ) -> None:
        target_images = (
            images if images is not None else self._target_images_for_tag_panel()
        )
        if not target_images:
            self._refresh_current_image_status_controls()
            return
        self.thumbnail_icon_cache.clear()
        for image in target_images:
            if favorite is not None:
                self.tag_store.set_image_favorite(image.path, favorite)
            if posted is not None:
                self.tag_store.set_image_posted(image.path, posted)
            self._refresh_image_item_icon(image)
        self._apply_tag_filters()
        self._refresh_current_image_status_controls()
        current = self._current_image()
        if current is not None:
            self._show_info(current.path, current.root)

    def _add_selected_tag_to_current_image(self, *_args: object) -> None:
        image = self._current_image()
        tag_id = self.add_tag_combo.currentData()
        tag = self.tag_store.tag_by_id(tag_id)
        if image is None or tag is None:
            self.add_tag_combo.setCurrentIndex(0)
            return

        self._add_tag_to_images(tag, self._target_images_for_tag_panel())
        self.add_tag_combo.setCurrentIndex(0)
        self._refresh_current_image_tags()

    def _add_selected_related_tag_to_current_image(self, *_args: object) -> None:
        image = self._current_image()
        tag_id = self.add_related_tag_combo.currentData()
        tag = self.tag_store.tag_by_id(tag_id)
        if image is None or tag is None:
            self.add_related_tag_combo.setCurrentIndex(0)
            return

        self._add_tag_to_images(tag, self._target_images_for_tag_panel())
        self.add_related_tag_combo.setCurrentIndex(0)
        self._refresh_current_image_tags()

    def _add_tag_to_images(self, tag: Tag, images: list[ImageFile]) -> None:
        paths = tuple(dict.fromkeys(str(image.path) for image in images))
        if not paths or self.bulk_tag_dialog is not None:
            return
        tag_ids = (tag.id, *self.tag_store.related_tag_ids_for(tag))
        if len(paths) == 1:
            path = Path(paths[0])
            current_ids = self.tag_store.image_tag_ids(path)
            self.tag_store.set_image_tag_ids(path, [*current_ids, *tag_ids])
            self.related_tag_candidates_cache = None
            self._reload_filter_tag_combos()
            self._refresh_after_tag_data_change()
            return

        self.bulk_tag_name = self._tag_display_name(tag)
        self.bulk_tag_dialog = BulkTagProgressDialog(
            self._tr("processing_tags", count=len(paths)), len(paths), self
        )
        self.bulk_tag_dialog.show()
        future = self.bulk_tag_executor.submit(
            append_image_tags_to_database,
            self.tag_store.database_path,
            paths,
            tag_ids,
            self.bulk_tag_progress.emit,
        )
        future.add_done_callback(self.bulk_tag_done.emit)

    def _update_bulk_tag_progress(self, count: int) -> None:
        if self.bulk_tag_dialog is not None:
            self.bulk_tag_dialog.progress.setValue(count)

    def _finish_bulk_tags(self, future: Future) -> None:
        dialog = self.bulk_tag_dialog
        if dialog is None:
            return
        self.bulk_tag_dialog = None
        try:
            changed = future.result()
        except Exception as exc:
            dialog.accept()
            dialog.deleteLater()
            self.status.setText(self._tr("bulk_tag_error", error=str(exc)))
            return
        dialog.progress.setValue(dialog.progress.maximum())
        dialog.accept()
        dialog.deleteLater()
        if not changed:
            self.status.setText(self._tr("bulk_tag_unchanged"))
            return

        # Update the GUI's in-memory tag index only after SQLite committed.
        self.tag_store.image_tag_ids_by_path.update(changed)
        self.related_tag_candidates_cache = None
        self.thumbnail_icon_cache.clear()
        for source in changed:
            self.thumbnail_applied_paths_by_source.pop(source, None)
        self._reload_filter_tag_combos()
        if self.ignore_folder_structure_filter_checkbox.isChecked():
            self.load_folder_images(self.current_folder, preserve_view_state=True)
        elif self.include_filter_tag_ids or self.exclude_filter_tag_ids:
            scrollbar = self.file_list.verticalScrollBar()
            value = scrollbar.value()
            self._apply_tag_filters()
            scrollbar.setValue(value)
        else:
            # No tag filter: leave the list and selection intact.
            self._refresh_visible_thumbnail_icons()
            self._refresh_current_image_tags()
        folders = {Path(path).parent for path in changed}
        self._refresh_affected_folder_tag_icons(folders)
        self.status.setText(self._tr(
            "added_tags", tag=self.bulk_tag_name, count=len(changed)
        ))

    def _refresh_affected_folder_tag_icons(self, folders: set[Path]) -> None:
        stack = [
            self.folder_tree.topLevelItem(index)
            for index in range(self.folder_tree.topLevelItemCount())
        ]
        while stack:
            item = stack.pop()
            path = item.data(0, Qt.ItemDataRole.UserRole)
            if path and Path(path) in folders:
                self._refresh_folder_tag_widget(item)
            stack.extend(item.child(index) for index in range(item.childCount()))

    def _remove_tag_from_current_image(self, tag_id: str) -> None:
        images = self._target_images_for_tag_panel()
        if not images:
            return
        show_busy = len(images) > 1
        if show_busy:
            self._begin_busy_operation(self._tr("processing_tags", count=len(images)))
        try:
            self.related_tag_candidates_cache = None
            self.thumbnail_icon_cache.clear()
            for image in images:
                remaining = [
                    assigned_id
                    for assigned_id in self.tag_store.image_tag_ids(image.path)
                    if assigned_id != tag_id
                ]
                self.tag_store.set_image_tag_ids(image.path, remaining)
                self._refresh_image_item_icon(image)
            self._reload_filter_tag_combos()
            self._refresh_after_tag_data_change()
        finally:
            if show_busy:
                self._end_busy_operation()
        if len(images) > 1:
            self.status.setText(self._tr("removed_tags", count=len(images)))

    def _clear_tags_from_images(self, images: list[ImageFile]) -> None:
        tagged_images: list[ImageFile] = []
        show_busy = len(images) > 1
        if show_busy:
            self._begin_busy_operation(self._tr("processing_tags", count=len(images)))
        try:
            tagged_images = [
                image for image in images if self.tag_store.image_tag_ids(image.path)
            ]
            if tagged_images:
                if not self._confirm_clear_tags(len(tagged_images)):
                    return
                self.related_tag_candidates_cache = None
                self.thumbnail_icon_cache.clear()
                for image in tagged_images:
                    self.tag_store.set_image_tag_ids(image.path, [])
                    self._refresh_image_item_icon(image)

                self._reload_filter_tag_combos()
                self._refresh_after_tag_data_change()
        finally:
            if show_busy:
                self._end_busy_operation()

        if tagged_images:
            self.status.setText(self._tr("cleared_tags", count=len(tagged_images)))

    def _confirm_clear_tags(self, count: int) -> bool:
        return (
            QMessageBox.question(
                self,
                self._tr("clear_assigned_tags"),
                self._tr("clear_assigned_tags_confirm", count=count),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def _target_images_for_tag_panel(self) -> list[ImageFile]:
        current = self._current_image()
        if current is None:
            return []
        selected = self._selected_images()
        return selected if selected else [current]

    def _copy_current_image_to_clipboard(self) -> None:
        image = self._current_image()
        if image is None:
            return
        self._copy_image_to_clipboard(image)

    def _copy_tweet_text_to_clipboard(self) -> None:
        image = self._current_image()
        if image is None:
            return
        tweet_text = self._tweet_text_for_image(image)
        if not tweet_text:
            self.status.setText(self._tr("copy_tweet_text_empty"))
            return
        QApplication.clipboard().setText(tweet_text)
        self.status.setText(self._tr("copied_tweet_text"))

    def _open_tweet_composer(self) -> None:
        image = self._current_image()
        if image is None:
            return
        tweet_text = self._tweet_text_for_image(image)
        if not tweet_text:
            self.status.setText(self._tr("copy_tweet_text_empty"))
            return

        url = QUrl("https://twitter.com/intent/tweet")
        query = QUrlQuery()
        query.addQueryItem("text", tweet_text)
        url.setQuery(query)
        if QDesktopServices.openUrl(url):
            self.status.setText(self._tr("opened_tweet_composer"))
            return
        self.status.setText(self._tr("open_tweet_failed"))

    def _tweet_text_for_image(self, image: ImageFile) -> str:
        settings = self.settings.tweet_text_settings()
        tags_by_category = self._tweet_tags_by_category(image)
        hashtags: list[str] = []
        seen_hashtags: set[str] = set()
        for category_id in self._tweet_text_category_ids(settings):
            for tag in tags_by_category.get(category_id, []):
                hashtag = self._hashtag_text(tag.name)
                if not hashtag or hashtag in seen_hashtags:
                    continue
                seen_hashtags.add(hashtag)
                hashtags.append(hashtag)
        hashtag_text = settings.delimiter().join(hashtags)
        if not settings.date_enabled:
            return hashtag_text

        date_text = self._date_stamp_text(image.path, settings.date_format)
        if not date_text:
            return hashtag_text
        if not hashtag_text:
            return date_text
        if settings.date_position == TWEET_DATE_POSITION_AFTER:
            return f"{hashtag_text}\n{date_text}"
        return f"{date_text}\n{hashtag_text}"

    def _tweet_tags_by_category(self, image: ImageFile) -> dict[str, list[Tag]]:
        tags_by_category: dict[str, list[Tag]] = {}
        seen_tag_ids: set[str] = set()
        for tag_id in self.tag_store.image_tag_ids(image.path):
            if tag_id in seen_tag_ids:
                continue
            seen_tag_ids.add(tag_id)
            tag = self.tag_store.tag_by_id(tag_id)
            if tag is None or tag.category_id is None:
                continue
            tags_by_category.setdefault(tag.category_id, []).append(tag)
        return tags_by_category

    def _tweet_text_category_ids(self, settings: TweetTextSettings) -> list[str]:
        valid_category_ids = {category.id for category in self.tag_store.categories}
        configured_category_ids = settings.category_ids or []
        if self.settings.has_tweet_text_category_settings():
            return [
                category_id
                for category_id in configured_category_ids
                if category_id in valid_category_ids
            ]
        return [category.id for category in self.tag_store.categories]

    @staticmethod
    def _hashtag_text(text: str) -> str:
        hashtag_body = "".join(text.strip().lstrip("#").split())
        return f"#{hashtag_body}" if hashtag_body else ""

    def _copy_image_to_clipboard(self, image: ImageFile) -> None:
        reader = QImageReader(str(image.path))
        reader.setAutoTransform(True)
        clipboard_image = reader.read()
        if clipboard_image.isNull():
            self.status.setText(
                self._tr("copy_image_failed", error=reader.errorString())
            )
            return

        copy_behavior = self.settings.copy_behavior()
        clipboard_image = self._apply_copy_behavior_to_image(
            clipboard_image,
            copy_behavior,
            image.path,
        )
        clipboard_image = clipboard_image.convertToFormat(QImage.Format.Format_RGB32)
        QApplication.clipboard().setPixmap(QPixmap.fromImage(clipboard_image))
        self._add_copy_auto_tags(image, copy_behavior.auto_tag_ids or [])
        if copy_behavior.mark_posted_on_copy:
            self._set_status_for_target_images(posted=True, images=[image])
        self.status.setText(self._tr("copied_image", name=image.name))

    def _apply_copy_behavior_to_image(
        self,
        image: QImage,
        copy_behavior: CopyBehaviorSettings,
        image_path: Path | None = None,
    ) -> QImage:
        result = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        if copy_behavior.resize_enabled:
            result = self._resized_copy_image(result, copy_behavior)

        return self._image_with_positioned_watermarks(
            result,
            copy_behavior,
            image_path,
        )

    def _resized_copy_image(
        self,
        image: QImage,
        copy_behavior: CopyBehaviorSettings,
    ) -> QImage:
        max_width = max(1, copy_behavior.resize_max_width)
        max_height = max(1, copy_behavior.resize_max_height)
        if image.width() <= max_width and image.height() <= max_height:
            return image
        return image.scaled(
            QSize(max_width, max_height),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    def _image_with_positioned_watermarks(
        self,
        image: QImage,
        copy_behavior: CopyBehaviorSettings,
        image_path: Path | None,
    ) -> QImage:
        items: list[dict[str, object]] = []
        if (
            copy_behavior.text_watermark_enabled
            and copy_behavior.text_watermark_text.strip()
        ):
            items.append(
                self._text_watermark_item(
                    copy_behavior.text_watermark_text,
                    copy_behavior.text_watermark_font,
                    copy_behavior.text_watermark_size,
                    copy_behavior.text_watermark_color,
                    "#ffffff",
                    copy_behavior.text_watermark_opacity,
                    copy_behavior.text_watermark_outline,
                    copy_behavior.text_watermark_outline_size,
                    copy_behavior.text_watermark_outline_color,
                    copy_behavior.text_watermark_position,
                )
            )

        if copy_behavior.image_watermark_enabled:
            image_item = self._image_watermark_item(copy_behavior)
            if image_item is not None:
                items.append(image_item)

        if copy_behavior.date_stamp_enabled and image_path is not None:
            text = self._date_stamp_text(image_path, copy_behavior.date_stamp_format)
            if text:
                items.append(
                    self._text_watermark_item(
                        text,
                        copy_behavior.date_stamp_font,
                        copy_behavior.date_stamp_size,
                        copy_behavior.date_stamp_color,
                        "#f97316",
                        copy_behavior.date_stamp_opacity,
                        copy_behavior.date_stamp_outline,
                        copy_behavior.date_stamp_outline_size,
                        copy_behavior.date_stamp_outline_color,
                        copy_behavior.date_stamp_position,
                    )
                )

        if not items:
            return image

        self._fit_watermark_items_to_image(items, image.width(), image.height())
        positions = self._watermark_item_positions(items, image.width(), image.height())
        result = QImage(image)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        for index, item in enumerate(items):
            x, y = positions[index]
            painter.setOpacity(max(0, min(100, int(item["opacity"]))) / 100)
            if item["kind"] == "image":
                painter.drawImage(x, y, item["image"])  # type: ignore[arg-type]
            else:
                self._draw_text_watermark_item(painter, item, x, y)
        painter.end()
        return result

    def _text_watermark_item(
        self,
        text: str,
        font_family: str,
        font_size: int,
        color: str,
        fallback_color: str,
        opacity: int,
        outline: bool,
        outline_size: int,
        outline_color_text: str,
        position: str,
    ) -> dict[str, object]:
        font = QFont(font_family)
        font.setPixelSize(max(1, font_size))
        item: dict[str, object] = {
            "kind": "text",
            "text": text,
            "font": font,
            "color": color,
            "fallback_color": fallback_color,
            "opacity": opacity,
            "outline": outline,
            "outline_size": outline_size,
            "outline_color": outline_color_text,
            "position": position,
        }
        self._update_text_watermark_item_size(item)
        return item

    def _image_watermark_item(
        self,
        copy_behavior: CopyBehaviorSettings,
    ) -> dict[str, object] | None:
        watermark_path = Path(copy_behavior.image_watermark_path)
        if not watermark_path.is_file():
            return None
        reader = QImageReader(str(watermark_path))
        reader.setAutoTransform(True)
        watermark = reader.read()
        if watermark.isNull():
            return None
        return {
            "kind": "image",
            "image": watermark,
            "opacity": copy_behavior.image_watermark_opacity,
            "position": copy_behavior.image_watermark_position,
            "width": watermark.width(),
            "height": watermark.height(),
        }

    def _update_text_watermark_item_size(self, item: dict[str, object]) -> None:
        font = item["font"]
        metrics = QFontMetrics(font)  # type: ignore[arg-type]
        outline = bool(item["outline"])
        pad = max(1, int(item["outline_size"])) if outline else 0
        item["pad"] = pad
        item["width"] = max(1, metrics.horizontalAdvance(str(item["text"])) + pad * 2)
        item["height"] = max(1, metrics.height() + pad * 2)

    def _fit_watermark_items_to_image(
        self,
        items: list[dict[str, object]],
        image_width: int,
        image_height: int,
    ) -> None:
        max_width = max(1, image_width - WATERMARK_MARGIN * 2)
        max_height = max(1, image_height - WATERMARK_MARGIN * 2)
        for item in items:
            self._fit_watermark_item(item, max_width, max_height)

        for position in (
            WATERMARK_POSITION_TOP_LEFT,
            WATERMARK_POSITION_TOP_RIGHT,
            WATERMARK_POSITION_BOTTOM_LEFT,
            WATERMARK_POSITION_BOTTOM_RIGHT,
        ):
            group = [item for item in items if item["position"] == position]
            if not group:
                continue
            total_height = self._watermark_group_height(group)
            if total_height <= max_height:
                continue
            scale = max_height / max(1, total_height)
            for item in group:
                self._scale_watermark_item(item, scale, max_width, max_height)

    def _fit_watermark_item(
        self,
        item: dict[str, object],
        max_width: int,
        max_height: int,
    ) -> None:
        width = int(item["width"])
        height = int(item["height"])
        if width <= max_width and height <= max_height:
            return
        scale = min(max_width / max(1, width), max_height / max(1, height))
        self._scale_watermark_item(item, scale, max_width, max_height)

    def _scale_watermark_item(
        self,
        item: dict[str, object],
        scale: float,
        max_width: int,
        max_height: int,
    ) -> None:
        scale = max(0.01, min(1.0, scale))
        if item["kind"] == "image":
            image = item["image"]  # type: ignore[assignment]
            width = max(1, min(max_width, math.floor(int(item["width"]) * scale)))
            height = max(1, min(max_height, math.floor(int(item["height"]) * scale)))
            item["image"] = image.scaled(  # type: ignore[union-attr]
                QSize(width, height),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            item["width"] = item["image"].width()  # type: ignore[union-attr]
            item["height"] = item["image"].height()  # type: ignore[union-attr]
            return

        font = QFont(item["font"])  # type: ignore[arg-type]
        font.setPixelSize(max(1, math.floor(font.pixelSize() * scale)))
        item["font"] = font
        self._update_text_watermark_item_size(item)
        while (
            int(item["width"]) > max_width or int(item["height"]) > max_height
        ) and font.pixelSize() > 1:
            font.setPixelSize(font.pixelSize() - 1)
            item["font"] = font
            self._update_text_watermark_item_size(item)

    def _watermark_group_height(self, group: list[dict[str, object]]) -> int:
        if not group:
            return 0
        return sum(int(item["height"]) for item in group) + WATERMARK_STACK_GAP * (
            len(group) - 1
        )

    def _watermark_item_positions(
        self,
        items: list[dict[str, object]],
        image_width: int,
        image_height: int,
    ) -> dict[int, tuple[int, int]]:
        positions: dict[int, tuple[int, int]] = {}
        for position in (
            WATERMARK_POSITION_TOP_LEFT,
            WATERMARK_POSITION_TOP_RIGHT,
            WATERMARK_POSITION_BOTTOM_LEFT,
            WATERMARK_POSITION_BOTTOM_RIGHT,
        ):
            indexed_group = [
                (index, item)
                for index, item in enumerate(items)
                if item["position"] == position
            ]
            if not indexed_group:
                continue
            group = [item for _index, item in indexed_group]
            if position in {
                WATERMARK_POSITION_BOTTOM_LEFT,
                WATERMARK_POSITION_BOTTOM_RIGHT,
            }:
                y = (
                    image_height
                    - WATERMARK_MARGIN
                    - self._watermark_group_height(group)
                )
            else:
                y = WATERMARK_MARGIN
            for index, item in indexed_group:
                width = int(item["width"])
                height = int(item["height"])
                if position in {
                    WATERMARK_POSITION_TOP_RIGHT,
                    WATERMARK_POSITION_BOTTOM_RIGHT,
                }:
                    x = image_width - WATERMARK_MARGIN - width
                else:
                    x = WATERMARK_MARGIN
                positions[index] = (
                    max(0, min(image_width - width, x)),
                    max(0, min(image_height - height, y)),
                )
                y += height + WATERMARK_STACK_GAP
        return positions

    def _draw_text_watermark_item(
        self,
        painter: QPainter,
        item: dict[str, object],
        x: int,
        y: int,
    ) -> None:
        font = item["font"]
        text_color = QColor(str(item["color"]))
        if not text_color.isValid():
            text_color = QColor(str(item["fallback_color"]))
        pad = int(item["pad"])
        metrics = QFontMetrics(font)  # type: ignore[arg-type]
        baseline_y = y + pad + metrics.ascent()
        path = QPainterPath()
        path.addText(x + pad, baseline_y, font, str(item["text"]))  # type: ignore[arg-type]
        if bool(item["outline"]):
            outline_color = QColor(str(item["outline_color"]))
            if not outline_color.isValid():
                outline_color = QColor("#111827")
            painter.strokePath(
                path,
                QPen(
                    outline_color,
                    max(1, int(item["outline_size"])),
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                ),
            )
        painter.fillPath(path, text_color)

    def _date_stamp_text(self, image_path: Path, date_format: str) -> str:
        metadata = read_image_metadata(image_path)
        captured_at = next(
            (value for label, value in metadata.rows if label == "撮影日時"),
            "",
        )
        captured_datetime: datetime | None = None
        if captured_at:
            try:
                captured_datetime = datetime.strptime(
                    captured_at,
                    "%Y-%m-%d %H:%M:%S",
                )
            except ValueError:
                return captured_at
        else:
            try:
                captured_datetime = datetime.fromtimestamp(image_path.stat().st_mtime)
            except OSError:
                return ""

        year = captured_datetime.year
        short_year = year % 100
        month = captured_datetime.month
        day = captured_datetime.day
        if date_format == DATE_STAMP_FORMAT_SHORT_YEAR_DOT:
            return f"{short_year}.{month}.{day}"
        if date_format == DATE_STAMP_FORMAT_YEAR_SLASH:
            return f"{year}/{month}/{day}"
        if date_format == DATE_STAMP_FORMAT_SHORT_YEAR_SLASH:
            return f"{short_year}/{month}/{day}"
        if date_format == DATE_STAMP_FORMAT_YEAR_HYPHEN:
            return f"{year}-{month}-{day}"
        if date_format == DATE_STAMP_FORMAT_SHORT_YEAR_HYPHEN:
            return f"{short_year}-{month}-{day}"
        return f"{year}.{month}.{day}"

    def _add_copy_auto_tags(self, image: ImageFile, tag_ids: list[str]) -> None:
        valid_tag_ids = [
            tag_id for tag_id in tag_ids if self.tag_store.tag_by_id(tag_id)
        ]
        if not valid_tag_ids:
            return

        self.related_tag_candidates_cache = None
        self.thumbnail_icon_cache.clear()
        current_ids = self.tag_store.image_tag_ids(image.path)
        current_ids.extend(valid_tag_ids)
        self.tag_store.set_image_tag_ids(image.path, current_ids)
        self._refresh_image_item_icon(image)
        self._reload_filter_tag_combos()
        self._apply_tag_filters()
        self._refresh_current_image_tags()

    def _filter_by_tag(self, tag_id: str) -> None:
        if self.tag_store.tag_by_id(tag_id) is None:
            return
        self.exclude_filter_tag_ids = [
            existing_id
            for existing_id in self.exclude_filter_tag_ids
            if existing_id != tag_id
        ]
        self._add_filter_tag(self.include_filter_tag_ids, tag_id)

    def _current_image(self) -> ImageFile | None:
        item = self.file_list.currentItem()
        if item is None:
            return None
        image = item.data(Qt.ItemDataRole.UserRole)
        return image if isinstance(image, ImageFile) else None

    def _selected_images(self) -> list[ImageFile]:
        images: list[ImageFile] = []
        for row in range(self.file_list.count()):
            item = self.file_list.item(row)
            if item is None or not item.isSelected():
                continue
            image = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(image, ImageFile):
                images.append(image)
        return images

    def _listed_image_paths(self) -> list[Path]:
        paths: list[Path] = []
        for row in range(self.file_list.count()):
            item = self.file_list.item(row)
            if item is None:
                continue
            image = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(image, ImageFile):
                paths.append(image.path)
        return paths

    def _tags_for_image(self, image: ImageFile) -> list[Tag]:
        tags: list[Tag] = []
        for tag_id in self.tag_store.image_tag_ids(image.path):
            tag = self.tag_store.tag_by_id(tag_id)
            if tag is not None:
                tags.append(tag)
        return tags

    def _related_tag_candidates_for_current_folder(self) -> list[Tag]:
        if self.related_tag_candidates_cache is not None:
            return self.related_tag_candidates_cache

        self.related_tag_candidates_cache = self._related_tag_candidates_for_images(
            self.images
        )
        return self.related_tag_candidates_cache

    def _related_tag_candidates_for_images(self, images: list[ImageFile]) -> list[Tag]:
        source_category_ids = self._effective_related_tag_source_category_ids()
        if not source_category_ids or not self.tag_store.tags:
            return []
        assigned_tag_ids: set[str] = set()
        candidate_ids: set[str] = set()
        for image in images:
            for tag_id in self.tag_store.image_tag_ids(image.path):
                if tag_id in assigned_tag_ids:
                    continue
                tag = self.tag_store.tag_by_id(tag_id)
                if tag is None:
                    continue
                assigned_tag_ids.add(tag.id)
                if (
                    tag.category_id is None
                    or tag.category_id not in source_category_ids
                ):
                    continue
                candidate_ids.add(tag.id)
                candidate_ids.update(self.tag_store.connected_tag_ids_for(tag))

        candidates = [
            tag
            for tag in self.tag_store.tags
            if tag.id in candidate_ids
            and not tag.disabled
            and self._tag_matches_folder_related_tags(
                tag,
                assigned_tag_ids,
                source_category_ids,
            )
        ]
        return sorted(candidates, key=self._tag_sort_key)

    def _tag_matches_folder_related_tags(
        self,
        tag: Tag,
        assigned_tag_ids: set[str],
        source_category_ids: set[str],
    ) -> bool:
        source_tag_ids: set[str] = set()
        for assigned_id in assigned_tag_ids:
            assigned_tag = self.tag_store.tag_by_id(assigned_id)
            if assigned_tag is None or assigned_tag.category_id is None:
                continue
            if assigned_tag.category_id in source_category_ids:
                source_tag_ids.add(assigned_tag.id)

        if not source_tag_ids or tag.id in source_tag_ids:
            return True
        return any(
            related_tag_id in source_tag_ids
            for related_tag_id in tag.related_tag_ids_by_category.values()
        )

    def _effective_related_tag_source_category_ids(self) -> set[str]:
        valid_category_ids = {category.id for category in self.tag_store.categories}
        if self.related_tag_source_category_ids is not None:
            return {
                category_id
                for category_id in self.related_tag_source_category_ids
                if category_id in valid_category_ids
            }

        location_category_ids = {
            category.id
            for category in self.tag_store.categories
            if category.name in {"場所", "Location", "Place"}
        }
        if location_category_ids:
            return location_category_ids
        return valid_category_ids

    def _enabled_tags(self) -> list[Tag]:
        return [tag for tag in self.tag_store.tags if not tag.disabled]

    def _apply_tag_action_style(self, action: QAction, tag: Tag) -> None:
        action.setIcon(self._tag_color_icon(tag))

    def _apply_tag_combo_item_style(
        self,
        combo: QComboBox,
        index: int,
        tag: Tag,
    ) -> None:
        background = self._valid_tag_color(tag)
        combo.setItemData(
            index,
            QBrush(background),
            Qt.ItemDataRole.BackgroundRole,
        )
        combo.setItemData(
            index,
            QBrush(QColor(_readable_text_color(background))),
            Qt.ItemDataRole.ForegroundRole,
        )

    def _tag_color_icon(self, tag: Tag) -> QIcon:
        background = self._valid_tag_color(tag)
        text_color = QColor(_readable_text_color(background))
        border_color = QColor(_chip_border_color(background, text_color.name()))
        pixmap = QPixmap(28, 16)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(border_color)
        painter.setBrush(background)
        painter.drawRoundedRect(QRect(1, 2, 26, 12), 6, 6)
        painter.end()
        return QIcon(pixmap)

    @staticmethod
    def _valid_tag_color(tag: Tag) -> QColor:
        color = QColor(tag.color)
        if not color.isValid():
            return QColor("#3b82f6")
        return color

    def _tag_display_name(self, tag: Tag) -> str:
        category = self.tag_store.category_by_id(tag.category_id)
        if category is None:
            return tag.name
        return f"{category.name}: {tag.name}"

    def _tag_tooltip(self, tag: Tag) -> str:
        related_names: list[str] = []
        for category_id, related_tag_id in tag.related_tag_ids_by_category.items():
            category = self.tag_store.category_by_id(category_id)
            related_tag = self.tag_store.tag_by_id(related_tag_id)
            if category is None or related_tag is None:
                continue
            related_names.append(f"{category.name}: {related_tag.name}")
        if not related_names:
            return tag.name
        return f"{tag.name}\n{self._tr('related')}: {', '.join(related_names)}"

    def _tag_sort_key(self, tag: Tag) -> tuple[str, str]:
        category = self.tag_store.category_by_id(tag.category_id)
        return (category.name if category else "", tag.name)

    @staticmethod
    def _select_combo_data(combo: QComboBox, value: object) -> None:
        for index in range(combo.count()):
            if combo.itemData(index) == value:
                combo.setCurrentIndex(index)
                return
        combo.setCurrentIndex(0)

    def _set_info_rows(self, rows: list[tuple[str, str]]) -> None:
        self.info_table.setRowCount(len(rows))
        for row, (key, value) in enumerate(rows):
            self.info_table.setItem(row, 0, QTableWidgetItem(key))
            self.info_table.setItem(row, 1, QTableWidgetItem(value))

    def _localized_info_row(self, row: tuple[str, str]) -> tuple[str, str]:
        key, value = row
        if self.language == "en":
            return METADATA_LABELS_EN.get(key, key), value
        return key, value

    def _restore_window_layout(self) -> None:
        geometry = self.settings.window_geometry()
        if geometry is not None:
            self.restoreGeometry(geometry)

        main_splitter_state = self.settings.main_splitter_state()
        if main_splitter_state is not None:
            self.main_splitter.restoreState(main_splitter_state)

        center_splitter_state = self.settings.center_splitter_state()
        if center_splitter_state is not None:
            self.center_splitter.restoreState(center_splitter_state)

    def _save_window_layout(self) -> None:
        self.settings.set_window_geometry(self.saveGeometry())
        self.settings.set_main_splitter_state(self.main_splitter.saveState())
        self.settings.set_center_splitter_state(self.center_splitter.saveState())

    @staticmethod
    def _format_size(size: int) -> str:
        value = float(size)
        for unit in ("B", "KB", "MB", "GB"):
            if value < 1024 or unit == "GB":
                return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
            value /= 1024
        return f"{size} B"

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._schedule_current_file_list_visibility_check()
        self._schedule_visible_thumbnail_priority()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.bulk_tag_dialog is not None or self.thumbnail_cache_changing:
            event.ignore()
            return
        # Development windows can still save settings or veto shutdown.
        for window in list(self.raw_development_windows):
            if not window.close():
                event.ignore()
                return
        if self.raw_scan_cancel is not None:
            self.raw_scan_cancel.set()
        self._stop_analysis()
        self.mobile_dialog.stop()
        self.thumbnail_closing = True
        self.bulk_tag_executor.shutdown(wait=False, cancel_futures=True)
        self._save_window_layout()
        self._save_pending_thumbnails()
        self._cancel_thumbnail_worker(clear_saved_queue=False)
        self.analysis_executor.shutdown(wait=False)
        self.thumbnail_executor.shutdown(wait=False, cancel_futures=True)
        self.tag_store.close()
        if self.preview_window is not None:
            self.preview_window.close()
        if self.slideshow_window is not None:
            slideshow_window = self.slideshow_window
            self.slideshow_window = None
            slideshow_window.close()
        if self.photo_editorial_window is not None:
            photo_editorial_window = self.photo_editorial_window
            self.photo_editorial_window = None
            photo_editorial_window.close()
        image_editor_windows = list(self.image_editor_windows.values())
        self.image_editor_windows.clear()
        for image_editor_window in image_editor_windows:
            image_editor_window.close()
        super().closeEvent(event)
