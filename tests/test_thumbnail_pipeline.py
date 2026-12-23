from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

from src import app_paths, main_window
from src.settings import AppSettings, THUMBNAIL_GENERATION_FOLDER, THUMBNAIL_GENERATION_VISIBLE
from src.thumbnail_cache import _save_image_thumbnail, load_thumbnail_for_display
from src.thumbnail_storage import CUSTOM_CACHE_FOLDER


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
        self.window.analysis_executor.shutdown(wait=True)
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

    def test_analysis_progress_selection_and_profile(self):
        import json
        from src import analysis_cache

        album = self.album("analysis", 5)
        for path in album.iterdir():
            self.image("white").save(str(path))
        w = self.window
        w.load_folder_images(album)
        w.file_list.setCurrentRow(1)
        w.file_list.item(3).setSelected(True)
        selected = w._selected_images()
        current = w._current_image()
        gate = threading.Event()
        original = analysis_cache._sample
        log = self.root / "analysis.jsonl"

        def slow(*args):
            if w.analysis_job.done == 2:
                gate.wait(4)
            return original(*args)

        with patch.dict(os.environ, EPM_ANALYSIS_PROFILE="1", EPM_ANALYSIS_PROFILE_LOG=str(log)), \
                patch.object(analysis_cache, "_sample", slow):
            try:
                w.similar_checkbox.setChecked(True)
                self.wait_for(lambda: "2 / 5 (40%)" in w.analysis_label.text())
                self.wait_for(lambda: w.file_list.item(0).text().startswith("≈"))
                w.bright_checkbox.setChecked(True)
                w.brightness.setValue(210)
                self.assertEqual(w.file_list.count(), 5)
                self.assertEqual(w._selected_images(), selected)
                self.assertEqual(w._current_image(), current)
            finally:
                gate.set()
            self.wait_for(lambda: w.analysis_future is None)
        self.assertEqual(w._selected_images(), selected)
        self.assertEqual(w._current_image(), current)
        self.assertFalse(w.analysis_label.text())
        self.assertIsNotNone(w.preview._pixmap)
        event = json.loads(log.read_text().splitlines()[-1])
        self.assertEqual(event["counts"]["total"], 5)
        self.assertGreater(event["ms"]["preview"], 0)
        self.assertGreater(event["ms"]["raw_search"], 0)
        self.assertGreater(event["ms"]["total"], 0)

    def test_deleted_image_does_not_return_from_analysis(self):
        from src import analysis_cache
        import sqlite3
        from contextlib import closing

        album = self.album("delete", 4)
        for path in album.iterdir():
            self.image("white").save(str(path))
        w = self.window
        w.load_folder_images(album)
        gate, ready = threading.Event(), threading.Event()
        completed = []
        original = analysis_cache._sample

        def slow(path, *args):
            if completed:
                ready.set()
                gate.wait(4)
            completed.append(path)
            return original(path, *args)

        with patch.object(analysis_cache, "_sample", slow):
            try:
                w.bright_checkbox.setChecked(True)
                self.wait_for(ready.is_set)
                target = next(i for i in w.images if i.path == completed[0])
                target.path.unlink()
                w._remove_deleted_images_from_view([target], None, -1)
            finally:
                gate.set()
            self.wait_for(lambda: w.analysis_future is None)
        w.analysis_executor.submit(lambda: None).result(timeout=4)
        self.assertNotIn(target.path, w.samples)
        self.assertEqual(w.file_list.count(), 3)
        with closing(sqlite3.connect(analysis_cache.cache_path())) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM samples").fetchone()[0], 3)

    def test_analysis_switch_drops_old_results_and_prioritizes_viewport(self):
        from src import analysis_cache

        old = self.album("first", 60)
        new = self.album("second", 2)
        for album in (old, new):
            for path in album.iterdir():
                self.image("white" if album == new else "black").save(str(path))
        w = self.window
        w.load_folder_images(old)
        w.file_list.scrollToBottom()
        self.app.processEvents()
        visible = {image.path for _, image in w._visible_image_items()}
        self.assertTrue(visible)
        gate, entered = threading.Event(), threading.Event()
        order = []
        original = analysis_cache._sample

        def paused(path, *args):
            order.append(path)
            if path.parent == old:
                entered.set()
                gate.wait(4)
            return original(path, *args)

        with patch.object(analysis_cache, "_sample", paused):
            try:
                w.bright_checkbox.setChecked(True)
                self.wait_for(entered.is_set)
                self.assertIn(order[0], visible)
                cancelled = w.analysis_cancel
                w.load_folder_images(new)
                self.assertTrue(cancelled.is_set())
            finally:
                gate.set()
            self.wait_for(lambda: w.analysis_future is None)
        self.assertEqual(set(w.samples), set(new.iterdir()))
        self.assertEqual(w.file_list.count(), 2)
        self.assertFalse(w.analysis_label.text())

    def check_second_feature(self, similarity_first):
        from src import analysis_cache
        album = self.album("switch", 2)
        first, second = sorted(album.iterdir())
        self.image("#969696").save(str(first))
        self.image("white").save(str(second))
        w = self.window
        w.load_folder_images(album)
        start, finish = w.similar_checkbox, w.bright_checkbox
        if not similarity_first:
            start, finish = finish, start
        start.setChecked(True)
        self.wait_for(lambda: w.analysis_future is None)
        self.assertEqual(w.samples[first].brightness, 150)
        previous = w.samples[second]
        w.file_list.setCurrentItem(w.file_items_by_path[str(second)])
        self.image("white").save(str(first))
        with patch.object(analysis_cache, "_sample", wraps=analysis_cache._sample) as sample:
            finish.setChecked(True)
            self.wait_for(lambda: w.analysis_future is None)
            self.assertEqual(w.samples[first].brightness, 255)
            self.assertIs(w.samples[second], previous)
            sample.assert_called_once()
            self.assertEqual(sample.call_args.args[0], first)
        self.assertEqual(w.file_list.count(), 2)
        self.assertTrue(w.file_list.item(0).text().startswith("≈"))
        self.assertEqual(w._current_image().path, second)
        with patch.object(analysis_cache, "_stat") as stat:
            w.brightness.setValue(180)
            w._apply_tag_filters()
            self.assertIsNone(w.analysis_future)
            stat.assert_not_called()

        item = w.file_list.currentItem()
        self.assertTrue(item.font().bold())
        self.assertEqual(item.foreground().color().name(), "#b00020")
        option = QStyleOptionViewItem()
        w.file_list.itemDelegate().initStyleOption(option, w.file_list.indexFromItem(item))
        self.assertEqual(option.palette.color(QPalette.ColorRole.HighlightedText).name(), "#b00020")
        w.similar_checkbox.setChecked(False)
        item = w.file_list.currentItem()
        self.assertFalse(item.font().bold())
        self.assertIsNone(item.data(Qt.ItemDataRole.ForegroundRole))
        self.assertFalse(item.text().startswith("≈"))

    def test_similarity_then_brightness_revalidates(self):
        self.check_second_feature(True)

    def test_brightness_then_similarity_revalidates(self):
        self.check_second_feature(False)

    def test_second_feature_during_job(self):
        from src import analysis_cache
        album = self.album("during", 2)
        for path in album.iterdir():
            self.image("#969696").save(str(path))
        w = self.window
        w.load_folder_images(album)
        entered, release = threading.Event(), threading.Event()
        seen = []
        original = analysis_cache._sample

        def pause(path, *args):
            if len(seen) == 1:
                entered.set()
                release.wait(4)
            seen.append(path)
            return original(path, *args)

        with patch.object(analysis_cache, "_sample", pause):
            try:
                w.similar_checkbox.setChecked(True)
                self.wait_for(entered.is_set)
                self.image("white").save(str(seen[0]))
                future = w.analysis_future
                w.bright_checkbox.setChecked(True)
                self.assertIs(w.analysis_future, future)
            finally:
                release.set()
            self.wait_for(lambda: w.analysis_future is None)
        self.assertEqual(w.samples[seen[0]].brightness, 255)
        self.assertEqual(w.file_list.count(), 1)
        self.assertEqual(len(seen), 3)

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

    def test_view_menu_changes_size_keeps_selection_and_reuses_small_cache(self):
        album = self.album("photos", 1)
        path = album / "0000.jpg"
        self.assertTrue(self.image().scaled(800, 600).save(str(path), "JPG"))
        view = self.window
        view.load_folder_images(album)
        view.file_list.setCurrentRow(0)
        actions = view.thumbnail_size_group.actions()
        self.assertEqual([a.data() for a in actions], ["small", "medium", "large"])
        self.assertEqual(view.thumbnail_size_group.checkedAction().data(), "small")
        files = []
        for index, size in [(0, QSize(160, 120)), (1, QSize(240, 180)),
                            (2, QSize(320, 240)), (0, QSize(160, 120))]:
            actions[index].trigger()
            self.wait_for(lambda: str(path) in view.thumbnail_applied_paths_by_source)
            files.append(view.thumbnail_applied_paths_by_source[str(path)])
            self.assertEqual(view.file_list.iconSize(), size)
            self.assertEqual(view.file_list.gridSize(), size + QSize(30, 48))
            self.assertEqual(view.placeholder_icon.availableSizes(), [size])
            self.assertEqual(view.thumbnail_decoded_images[path][1].size(), size)
            self.assertEqual(view._current_image().path, path)
            self.assertEqual(AppSettings().thumbnail_size(), actions[index].data())
        self.assertEqual(files[0], files[-1])
        self.assertEqual(len(set(files)), 3)
        view.settings.qsettings().setValue("thumbnail_size", "unknown")
        self.assertEqual(AppSettings().thumbnail_size(), "small")

    def test_settings_size_survives_restart_but_cancel_does_not_apply(self):
        view = self.window
        view._set_language("ja")

        def choose(dialog):
            self.assertEqual(dialog.thumbnail_size(), "small")
            self.assertFalse(dialog._has_unsaved_changes())
            dialog.thumbnail_size_combo.setCurrentIndex(2)
            self.assertTrue(dialog._has_unsaved_changes())
            return result

        with patch.object(main_window.SettingsDialog, "exec", choose):
            result = main_window.QDialog.DialogCode.Rejected
            view.settings_action.trigger()
            self.assertEqual(view.thumbnail_size, "small")
            result = main_window.QDialog.DialogCode.Accepted
            view.settings_action.trigger()
        self.assertEqual(view.thumbnail_size_group.checkedAction().data(), "large")
        view.settings.qsettings().sync()
        reopened = main_window.MainWindow()
        try:
            self.assertEqual(reopened.file_list.iconSize(), QSize(320, 240))
            self.assertTrue(reopened.thumbnail_size_group.checkedAction().text().startswith("大"))
        finally:
            reopened.close()

    def test_large_preset_does_not_cache_an_undersized_embedded_preview(self):
        cache = self.root / "preview.jpg"
        self.assertFalse(_save_image_thumbnail(self.image(), cache, QSize(320, 240)))
        self.assertFalse(cache.exists())
        self.assertTrue(_save_image_thumbnail(self.image(), cache, QSize(160, 120)))

    def test_size_switch_ignores_old_worker_and_requeues_background_images(self):
        album = self.album("photos", 20)
        view = self.window
        view.thumbnail_generation_mode = THUMBNAIL_GENERATION_FOLDER
        release = threading.Event()
        calls = []

        def worker(path, _cache, width, height, *, decode):
            calls.append((path, width))
            if width == 160:
                release.wait(4)
            return f"{path}-{width}", self.image().scaled(width, height) if decode else None

        with patch.object(main_window, "load_thumbnail_for_display", worker):
            try:
                view.load_folder_images(album)
                self.wait_for(lambda: bool(calls))
                view.thumbnail_size_group.actions()[1].trigger()
                release.set()
                self.wait_for(lambda: len(view.thumbnail_finished_paths) == 20)
                self.wait_for(lambda: bool(view.thumbnail_applied_paths_by_source))
                self.assertEqual({p for p, w in calls if w == 240}, set(album.iterdir()))
                self.assertTrue(all(
                    value.endswith("-240")
                    for value in view.thumbnail_applied_paths_by_source.values()
                ))
            finally:
                release.set()

    def test_cache_browse_move_reuse_and_restore_default(self):
        album = self.album("photos", 1)
        path = album / "0000.jpg"
        self.assertTrue(self.image().save(str(path), "JPG"))
        view = self.window
        view.load_folder_images(album)
        self.wait_for(lambda: str(path) in view.thumbnail_applied_paths_by_source)
        old = view.thumbnail_cache.cached_path_for(path)
        original = old.read_bytes()
        destination = self.root / "別ドライブ" / CUSTOM_CACHE_FOLDER
        destination.parent.mkdir()
        target = destination / old.relative_to(app_paths.thumbnail_dir())

        def accept(dialog):
            self.assertFalse(dialog.move_cache_checkbox.isEnabled())
            self.assertEqual(dialog.thumbnail_cache_dir(), app_paths.thumbnail_dir())
            dialog._choose_thumbnail_cache()
            self.assertTrue(dialog.move_cache_checkbox.isEnabled())
            self.assertTrue(dialog._has_unsaved_changes())
            return main_window.QDialog.DialogCode.Accepted

        with (
            patch.object(main_window.QFileDialog, "getExistingDirectory",
                         return_value=str(destination.parent)),
            patch.object(main_window.SettingsDialog, "exec", accept),
            patch("src.thumbnail_cache.create_thumbnail_file",
                  side_effect=AssertionError("should reuse copied thumbnail")),
        ):
            view.settings_action.trigger()
            self.wait_for(lambda: str(path) in view.thumbnail_applied_paths_by_source)
        self.assertEqual(view.thumbnail_cache.cache_dir, destination)
        self.assertEqual(view.settings.thumbnail_cache_dir(), destination)
        self.assertEqual(view.thumbnail_applied_paths_by_source[str(path)], str(target))
        self.assertFalse(old.exists())
        self.assertEqual(target.read_bytes(), original)
        reopened = main_window.MainWindow()
        try:
            self.assertEqual(reopened.thumbnail_cache.cache_dir, destination)
        finally:
            reopened.close()
            reopened.thumbnail_executor.shutdown(wait=True)

        def reset(dialog):
            self.assertEqual(dialog.thumbnail_cache_dir(), destination)
            dialog._set_thumbnail_cache_dir(app_paths.thumbnail_dir())
            dialog.move_cache_checkbox.setChecked(False)
            dialog.thumbnail_size_combo.setCurrentIndex(1)
            return main_window.QDialog.DialogCode.Accepted

        with patch.object(main_window.SettingsDialog, "exec", reset):
            view.settings_action.trigger()
        self.wait_for(lambda: str(path) in view.thumbnail_applied_paths_by_source)
        self.assertEqual(view.thumbnail_cache.cache_dir, app_paths.thumbnail_dir())
        self.assertEqual(view.thumbnail_size, "medium")
        self.assertEqual(AppSettings().thumbnail_cache_dir(), app_paths.thumbnail_dir())
        self.assertTrue(target.is_file())
        self.assertIsNotNone(view.thumbnail_cache.cached_path_for(path))

    def test_migration_waits_for_active_writes_and_does_not_block_ui(self):
        album = self.album("photos", 1)
        path = album / "0000.jpg"
        self.assertTrue(self.image().save(str(path), "JPG"))
        view = self.window
        release = threading.Event()
        started = threading.Event()
        destination = self.root / "cache"

        def delayed(*args, **kwargs):
            started.set()
            release.wait(3)
            return load_thumbnail_for_display(*args, **kwargs)

        with patch.object(main_window, "load_thumbnail_for_display", delayed):
            view.load_folder_images(album)
            self.wait_for(started.is_set)
            old = view.thumbnail_cache.path_for(path)
            QTimer.singleShot(30, release.set)
            self.assertTrue(view._change_thumbnail_cache(destination, True))
            self.assertTrue(release.is_set())
            view._apply_thumbnail_settings("small", THUMBNAIL_GENERATION_VISIBLE,
                                           cache_changed=True)
            self.wait_for(lambda: str(path) in view.thumbnail_applied_paths_by_source)
        self.assertFalse(old.exists())
        self.assertIsNotNone(view.thumbnail_cache.cached_path_for(path))
        self.assertEqual(view.thumbnail_applied_paths_by_source[str(path)],
                         str(view.thumbnail_cache.path_for(path)))

    def test_cache_move_failure_resumes_old_directory(self):
        album = self.album("photos", 1)
        path = album / "0000.jpg"
        self.assertTrue(self.image().save(str(path), "JPG"))
        view = self.window
        view.load_folder_images(album)
        with patch.object(main_window.QMessageBox, "warning") as warning:
            self.assertFalse(view._change_thumbnail_cache(path, True))
            warning.assert_called_once()
        self.wait_for(lambda: str(path) in view.thumbnail_applied_paths_by_source)
        self.assertEqual(AppSettings().thumbnail_cache_dir(), app_paths.thumbnail_dir())
        self.assertEqual(view.thumbnail_cache.cache_dir, app_paths.thumbnail_dir())
        self.assertFalse(view.thumbnail_cache_changing)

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
