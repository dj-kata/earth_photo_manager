import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.main_window import MainWindow, SettingsDialog
from src.photo_order import PhotoOrder, creation_ns, ordered_paths
from src.settings import AppSettings
from src.tag_store import ImageStatus


class PhotoOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a, self.b, self.c = [self.root / name for name in ("a.jpg", "b.jpg", "c.jpg")]
        for path in (self.a, self.b, self.c):
            path.touch()

    def test_dates_ties_and_unknowns(self):
        a, b, c = self.a, self.b, self.c
        missing = Path("0.jpg")
        files = {c: 1, a: 2, b: 1, missing: None}
        self.assertEqual(ordered_paths(files, PhotoOrder.OLDEST), [b, c, a, missing])
        self.assertEqual(ordered_paths(files, PhotoOrder.NEWEST), [a, b, c, missing])
        self.assertEqual(ordered_paths(files, PhotoOrder.NAME_ASC), [missing, a, b, c])
        self.assertEqual(ordered_paths(files, PhotoOrder.NAME_DESC), [c, b, a, missing])

    def test_views_share_order_and_name_sort_skips_dates(self):
        view = Mock(spec=MainWindow)
        view.settings = Mock()
        view.tag_store = Mock()
        view.tag_store.tagged_image_paths.return_value = [self.a, self.b, self.c, self.root / "missing.jpg"]
        dates = {self.a: 2, self.b: 3, self.c: 1}
        with patch("src.main_window.creation_ns", side_effect=lambda p, _: dates[p]) as read:
            for order in PhotoOrder:
                view.settings.photo_order.return_value = order
                expected = ordered_paths(dates, order)
                self.assertEqual(MainWindow._image_paths_in_folder(view, self.root, order), expected)
                self.assertEqual(MainWindow._tagged_image_paths_in_root(view, self.root), expected)
            self.assertEqual(read.call_count, 12)

    def test_windows_legacy_creation_time_and_properties(self):
        with patch("src.photo_order.os.name", "nt"):
            self.assertEqual(creation_ns(self.a, SimpleNamespace(st_ctime_ns=42)), 42)
        view = Mock(spec=MainWindow)
        view.tag_store = Mock()
        view.tag_store.image_status.return_value = ImageStatus()
        view._tr = lambda key, **kwargs: key
        with patch("src.main_window.creation_ns", return_value=0):
            MainWindow._show_info(view, self.a, self.root)
        rows = dict(view._set_info_rows.call_args.args[0])
        self.assertRegex(rows["created_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertIn("updated_at", rows)

    def test_settings_dialog_and_persistence(self):
        with patch("src.settings.settings_path", return_value=self.root / "settings.ini"):
            s = AppSettings()
            self.assertEqual(s.photo_order(), PhotoOrder.OLDEST)
            dialog = SettingsDialog(
                s.thumbnail_generation_mode(), s.photo_order(), [], [], set(), set(),
                s.file_delete_mode(), True, False, s.slideshow_settings(),
                s.photo_editorial_font_size(), s.copy_behavior(), s.tweet_text_settings(),
                False, None, Mock(), "ja",
            )
            self.assertEqual(dialog.photo_order_combo.currentText(), "作成日時（古い順）")
            dialog.photo_order_combo.setCurrentIndex(1)
            self.assertTrue(dialog._has_unsaved_changes())
            s.set_photo_order(dialog.photo_order())
            s.qsettings().sync()
            self.assertEqual(AppSettings().photo_order(), PhotoOrder.NEWEST)
            s.qsettings().setValue("photo_order", "invalid")
            self.assertEqual(s.photo_order(), PhotoOrder.OLDEST)
