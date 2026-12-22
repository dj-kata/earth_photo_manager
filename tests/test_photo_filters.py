import os
from pathlib import Path
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QSpinBox

from src.main_window import MainWindow, STATUS_FILTER_FAVORITE
from src.models import ImageFile
from src.tag_store import ImageStatus


class PhotoFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        view = self.view = Mock(spec=MainWindow)
        view.current_folder = Path("photos")
        view.include_filter_statuses = set()
        view.exclude_filter_statuses = set()
        view.include_filter_tag_ids = []
        view.exclude_filter_tag_ids = []
        view.raw_developed_filter_checkbox = QCheckBox()
        view.bright_checkbox = QCheckBox()
        view.brightness = QSpinBox()
        view.ignore_folder_structure_filter_checkbox = QCheckBox()
        view.clear_all_filter_button = QPushButton()
        view.clear_include_filter_button = QPushButton()
        view.clear_exclude_filter_button = QPushButton()
        view.include_filter_chip_layout = Mock()
        view.exclude_filter_chip_layout = Mock()
        view._has_active_filters = MainWindow._has_active_filters.__get__(view)
        view._refresh_filter_chips = MainWindow._refresh_filter_chips.__get__(view)
        view._status_filter_values_for = MainWindow._status_filter_values_for.__get__(view)
        view.tag_store = Mock()
        self.image = ImageFile(path=Path("photos/a.jpg"), root=view.current_folder)

    def test_brightness_is_inclusive_and_clearable(self):
        view = self.view
        view.samples = {self.image.path: Mock(brightness=75)}
        view.bright_checkbox.setChecked(True)
        view.brightness.setValue(76)
        self.assertFalse(MainWindow._image_matches_tag_filters(view, self.image))
        view.brightness.setValue(75)
        self.assertTrue(MainWindow._image_matches_tag_filters(view, self.image))
        MainWindow._clear_all_filter_tags(view)
        self.assertFalse(view.bright_checkbox.isChecked())

    def test_only_active_filters_query_store(self):
        view = self.view
        matches = MainWindow._image_matches_tag_filters
        self.assertTrue(matches(view, self.image))
        view.tag_store.image_status.assert_not_called()
        view.tag_store.image_tag_ids.assert_not_called()
        view.include_filter_tag_ids.extend(["a", "b"])
        view.tag_store.image_tag_ids.return_value = ["a"]
        self.assertFalse(matches(view, self.image))
        view.tag_store.image_status.assert_not_called()
        view.include_filter_tag_ids.clear()
        view.exclude_filter_statuses.add(STATUS_FILTER_FAVORITE)
        view.tag_store.image_status.return_value = ImageStatus(favorite=True)
        self.assertFalse(matches(view, self.image))
        view.tag_store.image_tag_ids.assert_called_once_with(self.image.path)

    def test_clear_local_filters_reuses_images_without_duplicate_signals(self):
        view = self.view
        view.raw_developed_filter_checkbox.setChecked(True)
        view.raw_developed_filter_checkbox.toggled.connect(view._apply_tag_filters)
        view.include_filter_tag_ids.append("a")
        MainWindow._clear_all_filter_tags(view)
        MainWindow._clear_all_filter_tags(view)
        view.load_folder_images.assert_not_called()
        view._apply_tag_filters.assert_called_once_with()
        self.assertFalse(view.clear_all_filter_button.isEnabled())

    def test_scope_alone_enables_clear_and_preserves_view_on_reload(self):
        view = self.view
        view._refresh_filter_chips()
        checkbox = view.ignore_folder_structure_filter_checkbox
        checkbox.toggled.connect(MainWindow._toggle_ignore_folder_structure_filter.__get__(view))
        checkbox.setChecked(True)
        self.assertTrue(view.clear_all_filter_button.isEnabled())
        view.load_folder_images.assert_called_once_with(view.current_folder, preserve_view_state=True)
        view.load_folder_images.reset_mock()
        MainWindow._clear_all_filter_tags(view)
        self.assertFalse(checkbox.isChecked())
        self.assertFalse(view.clear_all_filter_button.isEnabled())
        view.load_folder_images.assert_called_once_with(view.current_folder, preserve_view_state=True)
