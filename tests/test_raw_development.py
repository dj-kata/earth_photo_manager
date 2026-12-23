from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from src import app_paths, raw_development_window as raw
from src.main_window import MainWindow
from src.models import ImageFile
from src.tag_store import TagStore


_application = QApplication.instance() or QApplication([])


class RawDevelopmentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "photo.JPG"
        self.raw_path = self.root / "photo.ARW"
        self.critical = self.enterContext(patch.object(QMessageBox, "critical"))
        self.warning = self.enterContext(
            patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Discard)
        )

    def window(self, **kwargs):
        window = raw.RawDevelopmentWindow(self.raw_path, self.source, **kwargs)
        window._render_timer.stop()
        self.addCleanup(window.close)
        return window

    def test_adjustments_are_coalesced_and_contrast_never_reverses_tones(self):
        window = self.window()
        ramp = np.linspace(0, 1, 30, dtype=np.float32).reshape(1, 10, 3)
        window.base_rgb = ramp.copy()
        with patch.object(window, "update_image") as update:
            for value in (-1, -70, -90, -100):
                window.contrast.setValue(value)
                adjusted = window.apply_adjustments(ramp)
                self.assertTrue(np.all(np.diff(adjusted, axis=1) >= 0))
            update.assert_not_called()
            self.assertTrue(window._adjust_timer.isActive())
            # Deliver the single-shot timeout without relying on wall-clock timing.
            window._adjust_timer.stop()
            window._adjust_timer.timeout.emit()
            update.assert_called_once()
        np.testing.assert_array_equal(window.base_rgb, ramp)
        np.testing.assert_array_equal(window.preview_rgb, np.full_like(ramp, 0.5))

    def test_reset_restores_camera_wb_without_resetting_crop_or_size(self):
        window = self.window(initial_settings={
            "wb_mode": "custom", "temperature": 7600, "tint": -12,
            "brightness_ev": 1.5, "saturation": 35, "half_size": False,
            "output_size": "full", "trim_rect": [0.1, 0.2, 0.9, 0.8],
            "trim_aspect": "16:9", "trim_enabled": True,
        })
        before = window.current_settings()
        window.reset_adjustments()
        after = window.current_settings()
        for key in ("half_size", "output_size", "trim_rect", "trim_aspect", "trim_enabled"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["wb_mode"], "camera")
        self.assertEqual(after["temperature"], 5500)
        self.assertEqual(after["tint"], 0)
        self.assertEqual(after["brightness_ev"], 0)
        self.assertEqual(after["saturation"], 0)
        self.assertTrue(window._render_timer.isActive())
        self.assertFalse(window._adjust_timer.isActive())

    def test_fit_and_trim_use_the_displayed_image_including_all_edges(self):
        window = self.window(language="ja")
        window.resize(920, 600)
        window.show()
        QApplication.processEvents()
        label = window.image_label
        window.preview_rgb = np.zeros((800, 1200, 3), dtype=np.float32)
        window.update_image()
        self.assertLessEqual(window.height(), 600)
        self.assertLess(label.pixmap().width(), label.width())
        self.assertLess(label.pixmap().height(), label.height())
        with patch.object(window.histogram, "set_image") as histogram:
            left = Qt.MouseButton.LeftButton
            QTest.mousePress(label, left, pos=QPoint(2, 2))
            QTest.mouseMove(label, label.rect().center())
            QTest.mouseRelease(label, left, pos=label.rect().bottomRight())
            self.assertEqual(window.trim_rect, (0, 0, 1, 1))
            histogram.assert_not_called()

        window.trim_rect = (0.25, 0, 0.75, 0.5)
        window.trim_button.click()
        self.assertEqual(window.histogram._histograms["Y"].sum(), 600 * 400)
        window.fit_preview.setChecked(False)
        QApplication.processEvents()
        self.assertEqual(label.pixmap().size().toTuple(), (1200, 800))
        window.resize(960, 650)
        window.fit_preview.setChecked(True)
        QApplication.processEvents()
        self.assertLess(label.pixmap().width(), label.width())
        self.assertEqual(window.trim_rect, (0.25, 0, 0.75, 0.5))
        window.trim_enabled.setChecked(False)
        self.assertEqual(window.histogram._histograms["Y"].sum(), 1200 * 800)

    def test_png_and_tiff_preserve_16_bit_values_after_cropping(self):
        window = self.window(initial_settings={
            "trim_enabled": True, "trim_rect": [0.25, 0.25, 0.75, 1], "output_size": "full",
        })
        pixels = np.random.default_rng(3).integers(0, 65536, (12, 16, 3), dtype=np.uint16)
        developed = Mock()
        window.developed.connect(developed)
        for extension in ("png", "tif", "tiff"):
            path = self.root / f"result.{extension}"
            with (
                self.subTest(extension=extension),
                patch.object(window, "_decode_raw", return_value=pixels) as decode,
                patch.object(raw, "OUTPUT_BLOCK_PIXELS", 16),
            ):
                window._save_developed_image(path)
                self.critical.assert_not_called()
                decode.assert_called_once_with(half_size=False)
                developed.assert_called_with(path)
                image = QImage(str(path))
                self.assertEqual(image.size().toTuple(), (8, 9))
                self.assertEqual(image.depth(), 64)
                self.assertAlmostEqual(image.dotsPerMeterX(), raw.RAW_OUTPUT_DOTS_PER_METER, delta=1)
                values = np.frombuffer(image.constBits(), dtype=np.uint16).reshape(9, 8, 4)
                np.testing.assert_array_equal(values[..., :3], pixels[3:, 4:12])
                self.assertTrue(np.all(values[..., 3] == 65535))

    def test_chunked_output_matches_adjusted_preview_with_padded_rows(self):
        window = self.window(initial_settings={
            "hue": 45, "saturation": 15, "contrast": -30,
            "shadows": 10, "highlights": -30, "brightness_ev": 0.4,
        })
        pixels = np.random.default_rng(4).integers(0, 65536, (17, 11, 3), dtype=np.uint16)
        with (
            patch.object(window, "_decode_raw", return_value=pixels) as decode,
            patch.object(raw, "OUTPUT_BLOCK_PIXELS", 33),
        ):
            actual = window._render_output(high_depth=False)
        decode.assert_called_once_with(half_size=True)
        expected = window._to_qimage(window.apply_adjustments(pixels.astype(np.float32) / 65535))
        self.assertEqual(actual, expected)
        self.assertTrue(window._write_image(self.source, actual))
        self.assertEqual(QImage(str(self.source)).size(), actual.size())

    def test_export_defaults_to_a_new_file_and_checks_completed_name(self):
        window = self.window()
        png_filter = next(key for key, suffix in raw.EXPORT_FILTERS.items() if suffix == ".png")
        with (
            patch.object(QFileDialog, "getSaveFileName") as dialog,
            patch.object(window, "_save_developed_image") as save,
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask,
        ):
            dialog.return_value = (str(self.source), "")
            window.export_developed_image()
            self.assertEqual(Path(dialog.call_args.args[2]), self.root / "photo_developed.jpg")
            self.warning.assert_called_once()
            dialog.return_value = (str(self.root / "new"), png_filter)
            target = self.root / "new.png"
            target.touch()
            window.export_developed_image()
            ask.assert_called_once()
            save.assert_not_called()
            ask.return_value = QMessageBox.StandardButton.Yes
            window.export_developed_image()
            save.assert_called_once_with(target)

    def test_failed_write_preserves_existing_file_and_does_not_signal_success(self):
        window = self.window()
        self.source.write_bytes(b"original")
        developed = Mock()
        window.developed.connect(developed)
        with (
            patch.object(window, "_decode_raw", return_value=np.zeros((5, 5, 3), np.uint16)),
            patch.object(raw.QImageWriter, "write", return_value=False),
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
        ):
            window.overwrite_source_image()
        self.assertEqual(self.source.read_bytes(), b"original")
        self.critical.assert_called_once()
        developed.assert_not_called()
        self.assertEqual(window.statusBar().currentMessage(), "")

    def test_failed_settings_save_keeps_changes_and_window_open(self):
        save = Mock(side_effect=sqlite3.OperationalError("database is locked"))
        window = self.window(save_settings=save)
        window.show()
        window.red.setValue(30)
        window.queue_full_render()
        saved = Mock()
        window.settings_saved.connect(saved)
        self.warning.return_value = QMessageBox.StandardButton.Save
        self.assertFalse(window.close())
        self.assertTrue(window.isVisible())
        self.assertTrue(window._has_unsaved_settings())
        self.assertTrue(window._render_timer.isActive())
        self.critical.assert_called_once()
        saved.assert_not_called()
        save.side_effect = None
        self.assertTrue(window.save_development_settings())
        self.assertFalse(window._has_unsaved_settings())
        saved.assert_called_once_with(self.source)

    def test_reopening_restores_settings_and_stops_old_preview(self):
        self.enterContext(patch.object(app_paths, "app_root", return_value=self.root))
        self.enterContext(patch.object(MainWindow, "_start_next_thumbnail_job"))
        self.raw_path.touch()
        main = MainWindow()
        self.addCleanup(main.close)
        image = ImageFile(self.source, self.root)
        main._open_raw_development_for_image(image)
        first, = main.raw_development_windows
        first._render_timer.stop()
        first.base_rgb = np.zeros((10, 20, 3), dtype=np.float32)
        first.green.setValue(15)
        self.assertTrue(first._adjust_timer.isActive())
        self.assertTrue(first.save_development_settings())
        self.assertTrue(first.close())
        self.assertFalse(first._adjust_timer.isActive())
        self.assertFalse(main.raw_development_windows)
        QApplication.processEvents()
        main._open_raw_development_for_image(image)
        second, = main.raw_development_windows
        self.assertIsNot(second, first)
        self.assertEqual(second.green.value(), 15)
        self.assertFalse(second._has_unsaved_settings())

    def test_main_shutdown_can_be_cancelled_and_saves_before_closing_database(self):
        self.enterContext(patch.object(app_paths, "app_root", return_value=self.root))
        self.enterContext(patch.object(MainWindow, "_start_next_thumbnail_job"))
        self.raw_path.touch()
        main = MainWindow()
        self.addCleanup(main.close)
        main.show()
        image = ImageFile(self.source, self.root)
        main._open_raw_development_for_image(image)
        window, = main.raw_development_windows
        window._render_timer.stop()
        window.red.setValue(42)
        main._open_raw_development_for_image(image)
        self.assertEqual(main.raw_development_windows, [window])
        window.queue_full_render()
        self.warning.return_value = QMessageBox.StandardButton.Cancel
        self.assertFalse(main.close())
        self.assertTrue(window._render_timer.isActive())
        self.assertFalse(main.thumbnail_closing)
        self.assertIsNone(main.tag_store.raw_development_settings(self.raw_path, self.source))
        self.warning.return_value = QMessageBox.StandardButton.Save
        self.assertTrue(main.close())
        self.assertFalse(window._render_timer.isActive())
        self.assertEqual(main.raw_development_windows, [])
        store = TagStore(main.tag_store.database_path)
        self.addCleanup(store.close)
        settings = store.raw_development_settings(self.raw_path, self.source)
        self.assertEqual(settings.settings["red"], 42)

    def test_export_refresh_keeps_the_current_selection_and_preview(self):
        view = Mock(spec=MainWindow)
        view.analysis_executor = Mock()
        view.samples = {self.source: None}
        original = ImageFile(self.source, self.root)
        other = ImageFile(self.root / "other.jpg", self.root)
        view.images = [original, other]
        view.current_folder = self.root
        view.thumbnail_icon_cache = {}
        view.preview = Mock()
        view._current_image.return_value = other
        MainWindow._on_raw_developed(view, self.source)
        self.assertNotIn(self.source, view.samples)
        view._refresh_image_item_icon.assert_called_once_with(original)
        view.preview.set_image.assert_not_called()
        MainWindow._on_raw_developed(view, self.root / "photo_developed.jpg")
        view.load_folder_images.assert_called_once_with(self.root, preserve_view_state=True)
