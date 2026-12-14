from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from src import app_paths, main_window
from src.settings import THUMBNAIL_GENERATION_FOLDER
from src.tag_store import TagStore, append_image_tags_to_database


class BulkTagDatabaseTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "tags.db"
        self.store = TagStore(self.path)
        self.addCleanup(self.store.close)
        self.first = self.store.create_tag("First", "#123456", None, {})
        self.second = self.store.create_tag("Second", "#654321", None, {})

    def test_existing_order_and_duplicates_and_one_commit(self):
        self.store.set_image_tag_ids(Path("a.jpg"), [self.first.id])
        real_connect = sqlite3.connect
        statements = []

        def connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        with patch("src.tag_store.sqlite3.connect", connect):
            changed = append_image_tags_to_database(
                self.path, ("a.jpg", "b.jpg", "b.jpg"),
                (self.first.id, self.second.id, self.first.id, "not-valid"),
                lambda _: None,
            )
        self.assertEqual(changed, {
            "a.jpg": [self.first.id, self.second.id],
            "b.jpg": [self.first.id, self.second.id],
        })
        self.assertEqual(statements.count("COMMIT"), 1)
        self.assertEqual(
            append_image_tags_to_database(
                self.path, ("a.jpg", "b.jpg"),
                (self.first.id, self.second.id), lambda _: None,
            ),
            {},
        )

    def test_error_rolls_back_all_changes(self):
        with self.store._connection:
            self.store._connection.execute(
                """
                CREATE TRIGGER test_write_failure BEFORE INSERT ON image_tags
                WHEN NEW.path = 'b.jpg' BEGIN SELECT RAISE(ABORT, 'test failure'); END
                """
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "test failure"):
            append_image_tags_to_database(
                self.path, ("a.jpg", "b.jpg"), (self.first.id,), lambda _: None
            )
        self.assertEqual(
            self.store._connection.execute("SELECT path FROM image_tags").fetchall(), []
        )


class BulkTagGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_folder_3000_images_shows_progress_without_rebuilding_unfiltered_view(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=root))
        self.enterContext(patch.object(main_window.MainWindow, "_start_next_thumbnail_job"))
        album = root / "photos"
        album.mkdir()
        image = QImage(24, 16, QImage.Format.Format_RGB32)
        image.fill(QColor("blue"))
        for i in range(3000):
            path = album / f"{i:04}.jpg"
            if i == 0:
                self.assertTrue(image.save(str(path), "JPG"))
            else:
                try:
                    os.link(album / "0000.jpg", path)
                except OSError:
                    path.write_bytes((album / "0000.jpg").read_bytes())
        window = main_window.MainWindow()
        self.addCleanup(window.close)
        window.show()
        window.load_folder_images(album)
        self.app.processEvents()
        self.assertEqual(window.file_list.count(), 3000)
        window.file_list.setCurrentRow(73)
        previous_item = window.file_list.currentItem()
        scrollbar = window.file_list.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum() // 2)
        previous_value = scrollbar.value()
        category = window.tag_store.create_category("Place")
        related = window.tag_store.create_tag("Related", "#A0A0A0", category.id, {})
        tag = window.tag_store.create_tag(
            "Test", "#123456", None, {category.id: related.id}
        )
        ticks = []
        heartbeat = QTimer()
        heartbeat.setInterval(2)
        heartbeat.timeout.connect(lambda: ticks.append(time.monotonic()))
        progress = []
        window.bulk_tag_progress.connect(progress.append)
        worker = append_image_tags_to_database

        def paced_worker(db, paths, tags, notify):
            def paced_progress(n):
                notify(n)
                time.sleep(.003)
            return worker(db, paths, tags, paced_progress)

        with (
            patch.object(main_window, "append_image_tags_to_database", paced_worker),
            patch.object(window, "_reload_filter_tag_combos",
                         wraps=window._reload_filter_tag_combos) as reload_tags,
            patch.object(window, "_apply_tag_filters", wraps=window._apply_tag_filters) as rebuild,
        ):
            heartbeat.start()
            try:
                window._add_tag_to_images(tag, window.images)
                self.assertIsNotNone(window.bulk_tag_dialog)
                self.assertEqual(window.bulk_tag_dialog.progress.maximum(), 3000)
                deadline = time.monotonic() + 10
                while window.bulk_tag_dialog is not None and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.001)
            finally:
                heartbeat.stop()
            self.assertIsNone(window.bulk_tag_dialog)
            reload_tags.assert_called_once()
            rebuild.assert_not_called()

        self.assertGreaterEqual(len(ticks), 5)
        self.assertGreaterEqual(len(progress), 5)
        self.assertEqual(progress, sorted(set(progress)))
        self.assertIs(window.file_list.currentItem(), previous_item)
        self.assertEqual(scrollbar.value(), previous_value)
        self.assertTrue(all(
            window.tag_store.image_tag_ids(photo.path) == [tag.id, related.id]
            for photo in window.images
        ))
        self.assertEqual(window.tag_store._connection.execute(
            "SELECT COUNT(*) FROM image_tags"
        ).fetchone(), (6000,))


    def test_thumbnail_workers_and_bulk_tagging_share_the_view_safely(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=root))
        album = root / "mix"
        album.mkdir()
        image = QImage(640, 480, QImage.Format.Format_RGB32)
        image.fill(QColor("blue"))
        self.assertTrue(image.save(str(album / "0000.jpg"), "JPG"))
        jpeg = (album / "0000.jpg").read_bytes()
        for i in range(1, 40):
            (album / f"{i:04}.jpg").write_bytes(jpeg)

        window = main_window.MainWindow()
        window.thumbnail_generation_mode = THUMBNAIL_GENERATION_FOLDER
        window.show()
        release = threading.Event()
        started = threading.Event()

        def wait_for(predicate):
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                self.app.processEvents()
                if predicate():
                    return
                time.sleep(.002)
            self.fail("Timed out waiting for combined tag and thumbnail change")

        def blocked_tag_writer(db, paths, tags, notify):
            started.set()
            release.wait(5)
            return append_image_tags_to_database(db, paths, tags, notify)

        def cleanup():
            release.set()
            if window.bulk_tag_dialog is not None:
                wait_for(lambda: window.bulk_tag_dialog is None)
            window.close()
            window.thumbnail_executor.shutdown(wait=True)
            self.app.processEvents()

        self.addCleanup(cleanup)
        tag = window.tag_store.create_tag("Trial", "#123456", None, {})
        with patch.object(main_window, "append_image_tags_to_database", blocked_tag_writer):
            window.load_folder_images(album)
            window._add_tag_to_images(tag, window.images)
            wait_for(started.is_set)
            self.assertFalse(window.close())  # active atomic write keeps the app open
            self.assertFalse(window.thumbnail_closing)
            scrollbar = window.file_list.verticalScrollBar()
            wait_for(lambda: scrollbar.maximum() > 0)
            scrollbar.setValue(scrollbar.maximum())
            def current_view_applied():
                visible = [photo.path for _row, photo in window._visible_image_items()]
                return bool(visible) and all(
                    str(path) in window.thumbnail_applied_paths_by_source for path in visible
                )
            wait_for(current_view_applied)
            before_commit = scrollbar.value()
            self.assertIsNotNone(window.bulk_tag_dialog)
            self.assertFalse(window.tag_store.image_tag_ids(window.images[-1].path))
            release.set()
            wait_for(lambda: window.bulk_tag_dialog is None)
            wait_for(current_view_applied)
            self.assertEqual(scrollbar.value(), before_commit)
            self.assertEqual(
                window.tag_store.image_tag_ids(window.images[-1].path), [tag.id]
            )
            self.assertTrue(any(
                tag.id in icon_key[2] for icon_key in window.thumbnail_icon_cache
            ))


if __name__ == "__main__":
    unittest.main()
