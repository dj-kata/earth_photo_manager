import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QCheckBox, QListWidget, QMessageBox

from src.main_window import MainWindow, FILE_DELETE_MODE_PERMANENT
from src.models import ImageFile
from src.photo_culling import raw_targets, sample_image, similar_neighbors


class CullingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_neighbors_after_removing_one_or_intervening_photo(self):
        a, b, c = paths = [self.root / name for name in ("a.png", "b.png", "c.png")]
        for path, value in zip(paths, (190, 195, 20)):
            image = QImage(80, 60, QImage.Format_RGB32)
            image.fill(QColor(value, value, value))
            self.assertTrue(image.save(str(path)))
        samples = {path: sample_image(path) for path in paths}
        self.assertEqual(samples[a].brightness, 190)
        self.assertEqual(similar_neighbors(paths, samples), {a, b})
        self.assertFalse(similar_neighbors([b, c], samples))
        self.assertFalse(similar_neighbors([a, c, b], samples))
        self.assertEqual(similar_neighbors([a, b], samples), {a, b})

    def test_raw_only_confirmation_and_ambiguous_matches(self):
        jpeg = self.root / "A.JPEG"
        jpeg.write_bytes(b"original")
        images = [ImageFile(jpeg, self.root)]
        raw = self.root / "a.NEF"
        raw.touch()
        extra = self.root / "A.cr3"
        extra.touch()
        self.assertEqual(raw_targets(images), {})
        extra.unlink()
        view = Mock(spec=MainWindow)
        view.raw_scan_cancel = None
        view._confirm_raw_deletion = MainWindow._confirm_raw_deletion.__get__(view)
        view.thumbnail_closing = False
        view._scan_raw = lambda images, cancel, batch=None: (
            batch.run(images, cancel) if batch else raw_targets(images, cancel)
        )
        view.settings = Mock()
        view.language = "ja"
        view._tr = MainWindow._tr.__get__(view)
        view.raw_developed_filter_cache = {}
        view.status = Mock()
        view.settings.file_delete_mode.return_value = FILE_DELETE_MODE_PERMANENT
        view._delete_image_file = MainWindow._delete_image_file.__get__(view)
        with patch("src.main_window.QMessageBox") as box:
            box.Yes, box.No = QMessageBox.Yes, QMessageBox.No
            box.return_value.exec.return_value = box.No
            MainWindow._delete_raw_only(view, images)
            self.assertTrue(raw.exists())
            box.return_value.exec.return_value = box.Yes
            MainWindow._delete_raw_only(view, images)
        self.assertFalse(raw.exists())
        self.assertEqual(jpeg.read_bytes(), b"original")

    def test_list_rebuild_clears_highlight_after_deletion(self):
        view = Mock(spec=MainWindow)
        view.images = [ImageFile(self.root / name, self.root) for name in ("1.png", "2.png")]
        image = QImage(40, 40, QImage.Format_RGB32)
        image.fill(QColor("white"))
        for photo in view.images:
            image.save(str(photo.path))
        view.samples = {i.path: sample_image(i.path) for i in view.images}
        view.similar_checkbox = QCheckBox()
        view.similar_checkbox.setChecked(True)
        view.ignore_folder_structure_filter_checkbox = QCheckBox()
        view.file_list = QListWidget()
        view.file_list.reset_range_selection_anchor = Mock()
        view.file_items_by_path = {}
        view.thumbnail_applied_paths_by_source = {}
        view._add_file_list_item = MainWindow._add_file_list_item.__get__(view)
        view.preview = Mock()
        view.preview_window = None
        view.settings = Mock()
        MainWindow._apply_tag_filters(view, preserve_selection=False)
        self.assertEqual(view.file_list.item(0).text(), "≈ 1.png")
        self.assertEqual(view.file_list.item(1).text(), "≈ 2.png")
        view.images.pop()
        MainWindow._apply_tag_filters(view, preserve_selection=False)
        self.assertEqual(view.file_list.item(0).text(), "1.png")
