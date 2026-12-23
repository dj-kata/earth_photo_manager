import os
import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from threading import Event
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from src import app_paths, thumbnail_cache
from src.mobile_server import Gallery
from src.main_window import MainWindow


class MobileDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=self.root))
        self.enterContext(patch("src.mobile_dialog.interfaces", return_value=["127.0.0.1/32"]))
        self.window = MainWindow()
        self.window.show()
        self.dialog = self.window.mobile_dialog
        self.dialog.refresh()
        self.indicator = self.window.mobile_indicator
        self.assertTrue(self.indicator.isHidden())

    def tearDown(self):
        if self.window.isVisible():
            self.window.close()
        self.app.processEvents()

    def test_busy_port(self):
        with socket.socket() as listener, patch("src.mobile_dialog.QMessageBox.warning") as warning:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.dialog.port.setValue(listener.getsockname()[1])
            self.dialog.switch()
            warning.assert_called_once()
            self.assertIsNone(self.dialog.server)
            self.assertTrue(self.indicator.isHidden())
            self.assertFalse(self.dialog.url.text())

    def test_indicator_lifecycle(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.dialog.port.setValue(sock.getsockname()[1])
        self.dialog.show()
        self.dialog.switch()
        self.dialog.close()
        self.window.status.setText("temporary")
        for language, text in [("ja", "● スマホ共有中"), ("en", "● Mobile sharing active")]:
            self.window.language = language
            self.window._retranslate_ui()
            self.assertTrue(self.indicator.isVisible())
            self.assertEqual(self.indicator.text(), text)
            self.assertEqual(self.window.mobile_action.text(), text)

        def stop():
            self.dialog.toggle.click()
            self.dialog.accept()

        QTimer.singleShot(0, stop)
        self.indicator.click()
        self.assertTrue(self.indicator.isHidden())
        self.assertIsNone(self.dialog.server)
        album = self.root / "photos"
        album.mkdir()
        self.dialog.switch()
        with patch("src.main_window.QFileDialog.getExistingDirectory", return_value=str(album)):
            self.window.add_root_folder()
        self.assertTrue(self.indicator.isHidden())
        self.dialog.switch()
        self.window.folder_tree.setCurrentItem(self.window.folder_tree.topLevelItem(0))
        self.window.remove_selected_root()
        self.assertTrue(self.indicator.isHidden())
        self.dialog.switch()
        self.window.close()
        self.assertIsNone(self.dialog.server)
        self.assertTrue(self.indicator.isHidden())

    def test_cache_switch_drains_stopped_sessions(self):
        album = self.root / "album"
        album.mkdir()
        self.window.roots = [album]
        for migrate in (True, False):
            with self.subTest(migrate=migrate), ThreadPoolExecutor(1) as client:
                self.check_transfer(album, migrate, client)

    def check_transfer(self, album, migrate, client):
        opener = build_opener(ProxyHandler({}))
        source = self.window.thumbnail_cache.cache_dir
        destination = self.root / f"new-{migrate}"
        photo = album / f"{migrate}.png"
        img = QImage(400, 300, QImage.Format.Format_RGB32)
        img.fill(0xff112233)
        self.assertTrue(img.save(str(photo)))
        started, release = Event(), Event()
        save = thumbnail_cache._save_atomic

        def blocked(*args):
            started.set()
            if not release.wait(10):
                raise TimeoutError
            return save(*args)

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.dialog.port.setValue(sock.getsockname()[1])
        self.dialog.switch()
        server = self.dialog.server
        key = server.gallery.item(album, photo, False)["id"]
        submitted = []
        submit = server.pool.submit

        def track(*args):
            job = submit(*args)
            submitted.append(job)
            return job

        def drain(jobs, *args, **kwargs):
            if submitted and submitted[0] in jobs:
                release.set()
            return wait(jobs, *args, **kwargs)

        with patch.object(thumbnail_cache, "_save_atomic", blocked), \
                patch.object(server.pool, "submit", track), patch("src.main_window.wait", drain):
            try:
                future = client.submit(opener.open, server.url + "thumb/" + key, None, 12)
                self.assertTrue(started.wait(5))
                self.dialog.stop()
                self.dialog.switch()
                self.assertTrue(self.window._change_thumbnail_cache(destination, migrate))
                before = set(source.rglob("*.jpg"))
            finally:
                release.set()
            with self.assertRaises(HTTPError) as exc:
                future.result(5)
            self.assertEqual(exc.exception.code, 410)
            self.assertEqual(set(source.rglob("*.jpg")), before)
            if migrate:
                self.assertFalse(before)
                self.assertEqual(len(list(destination.rglob("*.jpg"))), 1)
            gallery = Gallery([album], destination, 1280)
            self.assertTrue(gallery.image(gallery.item(album, photo, False)["id"], True))

    def test_tree_excludes_previous_cache_and_nested_roots(self):
        from src.thumbnail_storage import CUSTOM_CACHE_FOLDER

        album = self.root.resolve() / "photos"
        ordinary = album / "ordinary" / CUSTOM_CACHE_FOLDER
        ordinary.mkdir(parents=True)
        old = album / CUSTOM_CACHE_FOLDER
        nested = old / "nested"
        nested.mkdir(parents=True)
        view = self.window
        view.roots = [old, nested, album]
        view.settings.set_root_folders(view.roots)
        view._refresh_folder_tree(select_path=album)
        self.assertTrue(view._change_thumbnail_cache(old, False))
        self.assertEqual(view.folder_tree.topLevelItemCount(), 1)
        self.assertTrue(view._change_thumbnail_cache(app_paths.thumbnail_dir(), False))
        reopened = MainWindow()
        try:
            self.assertEqual(reopened.folder_tree.topLevelItemCount(), 1)
            self.assertIsNone(reopened._select_folder_path(nested))
            self.assertIsNotNone(reopened._select_folder_path(ordinary))
        finally:
            reopened.close()
            reopened.thumbnail_executor.shutdown(wait=True)

    def test_status_sharing_requires_separate_opt_in_and_resets(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            self.dialog.port.setValue(sock.getsockname()[1])
        self.assertFalse(self.dialog.statuses.isChecked())
        self.dialog.statuses.setChecked(True)
        self.dialog.switch()
        self.assertEqual(self.dialog.server.gallery.status_database,self.window.tag_store.database_path)
        self.assertIsNone(self.dialog.server.gallery.tag_database)
        self.assertFalse(self.dialog.statuses.isEnabled())
        self.dialog.switch()
        self.assertFalse(self.dialog.statuses.isChecked())
        self.dialog.switch()
        self.assertIsNone(self.dialog.server.gallery.status_database)

    def test_tag_sharing_requires_opt_in_each_session(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.dialog.port.setValue(sock.getsockname()[1])
        self.assertFalse(self.dialog.tags.isChecked())
        self.dialog.tags.setChecked(True)
        self.dialog.switch()
        self.assertEqual(self.dialog.server.gallery.tag_database, self.window.tag_store.database_path)
        self.assertFalse(self.dialog.tags.isEnabled())
        self.dialog.switch()
        self.assertFalse(self.dialog.tags.isChecked())
        self.dialog.switch()
        self.assertIsNone(self.dialog.server.gallery.tag_database)
