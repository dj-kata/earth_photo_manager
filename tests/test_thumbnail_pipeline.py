from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from src import app_paths, main_window
from src.settings import THUMBNAIL_GENERATION_FOLDER, THUMBNAIL_GENERATION_VISIBLE
from src.thumbnail_cache import load_thumbnail_for_display


class ThumbnailPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=self.root))
        self.enterContext(patch.object(main_window, "THUMBNAIL_WORKER_COUNT", 1))
        self.enterContext(patch.object(main_window, "THUMBNAIL_PREFETCH_RADIUS", 0))
        self.window = main_window.MainWindow()
        self.window.thumbnail_generation_mode = THUMBNAIL_GENERATION_VISIBLE
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.thumbnail_executor.shutdown(wait=True)
        self.app.processEvents()

    def wait_for(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.002)
        self.fail("Timed out waiting for thumbnail/UI condition")

    def album(self, name, count):
        album = self.root / name
        album.mkdir()
        for number in range(count):
            (album / f"{number:04}.jpg").touch()
        return album

    @staticmethod
    def image(color="red"):
        image = QImage(240, 160, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        return image

    def test_scrolling_replaces_obsolete_viewport_work_and_deduplicates(self):
        album = self.album("photos", 120)
        release = threading.Event()
        calls = []

        def worker(path, _cache, _width, _height, *, decode):
            calls.append(path)
            release.wait(4)
            return str(path), self.image() if decode else None

        with patch.object(main_window, "load_thumbnail_for_display", worker):
            try:
                self.window.load_folder_images(album)
                self.wait_for(lambda: bool(calls))
                current = calls[0]
                bar = self.window.file_list.verticalScrollBar()
                self.wait_for(lambda: bar.maximum() > 0)
                bar.setValue(bar.maximum() // 2)
                bar.setValue(bar.maximum())
                self.wait_for(lambda: self.window.thumbnail_priority_queue and all(
                    int(path.stem) > 90 for path in self.window.thumbnail_priority_queue
                ))
                latest = set(self.window.thumbnail_priority_queue)
                release.set()
                self.wait_for(lambda: latest.issubset(set(calls)))
                self.assertEqual(calls.count(current), 1)
                self.assertTrue(set(calls[1:]).issubset(latest))
            finally:
                release.set()

    def test_folder_switch_ignores_running_result(self):
        old = self.album("old", 40)
        new = self.album("new", 1)
        release = threading.Event()
        calls = []

        def worker(path, _cache, _width, _height, *, decode):
            calls.append(path)
            if path.parent == old:
                release.wait(4)
            return str(path), self.image() if decode else None

        with patch.object(main_window, "load_thumbnail_for_display", worker):
            try:
                self.window.load_folder_images(old)
                self.wait_for(lambda: bool(calls))
                self.window.load_folder_images(new)
                release.set()
                new_path = new / "0000.jpg"
                self.wait_for(lambda: str(new_path) in self.window.thumbnail_applied_paths_by_source)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[-1], new_path)
                self.assertEqual(set(self.window.thumbnail_decoded_images), {new_path})
            finally:
                release.set()

    def test_real_jpeg_reload_uses_new_file_and_corrupt_cache_recovers(self):
        album = self.album("photos", 1)
        path = album / "0000.jpg"
        self.assertTrue(self.image("red").save(str(path), "JPG"))
        key = str(path)
        self.window.load_folder_images(album)
        self.wait_for(lambda: key in self.window.thumbnail_applied_paths_by_source)
        old_cache = self.window.thumbnail_applied_paths_by_source[key]
        mtime = path.stat().st_mtime_ns
        self.assertTrue(self.image("blue").save(str(path), "JPG"))
        os.utime(path, ns=(mtime + 2_000_000_000, mtime + 2_000_000_000))
        self.window.load_folder_images(album)
        self.wait_for(lambda: key in self.window.thumbnail_applied_paths_by_source)
        new_cache = self.window.thumbnail_applied_paths_by_source[key]
        self.assertNotEqual(new_cache, old_cache)
        _cache, pixels = self.window.thumbnail_decoded_images[path]
        self.assertEqual(pixels.width(), 160)
        self.assertIn(pixels.height(), (106, 107))
        self.assertGreater(pixels.pixelColor(20, 20).blue(), 230)
        Path(new_cache).write_bytes(b"corrupt")
        cache, rebuilt = load_thumbnail_for_display(
            path, self.window.thumbnail_cache.cache_dir, 160, 120, decode=True
        )
        self.assertEqual(cache, new_cache)
        self.assertIsNotNone(rebuilt)
        self.assertGreater(rebuilt.pixelColor(20, 20).blue(), 230)

    def test_whole_folder_mode_generates_offscreen_jpegs(self):
        album = self.album("photos", 36)
        for path in album.iterdir():
            self.assertTrue(self.image().save(str(path), "JPG"))
        self.window.thumbnail_generation_mode = THUMBNAIL_GENERATION_FOLDER
        self.window.load_folder_images(album)
        self.wait_for(lambda: len(self.window.thumbnail_finished_paths) == 36)
        self.assertEqual(len(list(self.window.thumbnail_cache.cache_dir.glob("*/*.jpg"))), 36)
        self.assertFalse(self.window.thumbnail_queue)

    def test_failed_file_retries_after_reload_not_every_viewport_update(self):
        album = self.album("photos", 1)
        path = album / "0000.jpg"
        self.window.load_folder_images(album)
        self.wait_for(lambda: path in self.window.thumbnail_failed_paths)
        for _ in range(5):
            self.window._prioritize_visible_thumbnails()
            self.assertFalse(self.window.thumbnail_futures)
        self.assertTrue(self.image().save(str(path), "JPG"))
        self.window.load_folder_images(album)
        self.wait_for(lambda: str(path) in self.window.thumbnail_applied_paths_by_source)


if __name__ == "__main__":
    unittest.main()
