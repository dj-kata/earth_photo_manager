from concurrent.futures import CancelledError
from ipaddress import IPv4Interface
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage

from src import app_paths
from src.mobile_server import Gallery, MobileServer
from src.settings import AppSettings
from src.thumbnail_storage import CUSTOM_CACHE_FOLDER, relocate_thumbnail_cache


class CacheHistoryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(app_paths, "app_root", return_value=root))
        self.a, self.b = root / "A", root / "B"
        self.first = self.a / CUSTOM_CACHE_FOLDER
        self.second = root / "external" / CUSTOM_CACHE_FOLDER
        self.album = self.a / "ordinary" / CUSTOM_CACHE_FOLDER
        self.album.mkdir(parents=True)
        self.b.mkdir()
        self.photo = self.a / "normal.jpg"
        self.private = self.b / "private-B.jpg"
        image = QImage(800, 600, QImage.Format.Format_RGB32)
        for path, color in [(self.photo, 0xff00ff00), (self.private, 0xffff0000)]:
            image.fill(color)
            self.assertTrue(image.save(str(path)))
        settings = AppSettings()
        settings.set_root_folders([self.a, self.b])
        self.switch(self.first)
        self.client = build_opener(ProxyHandler({}))
        self.start()
        self.get("thumb/" + self.gallery.item(self.b, self.private, False)["id"])
        self.server.stop()
        self.cached, = self.first.glob("*/*.jpg")
        settings.set_root_folders([self.a])

    def switch(self, destination, migrate=False, **kwargs):
        settings = AppSettings()
        return relocate_thumbnail_cache(
            settings.thumbnail_cache_dir(), destination, migrate=migrate,
            save_location=settings.set_thumbnail_cache_dir, **kwargs,
        )

    def start(self):
        settings = AppSettings()
        self.gallery = Gallery(settings.root_folders(), settings.thumbnail_cache_dir(), 1920)
        self.server = MobileServer(IPv4Interface("127.0.0.1/32"), 0, self.gallery)
        self.addCleanup(self.server.stop)

    def get(self, route):
        with self.client.open(self.server.url + route, timeout=5) as response:
            return response.read()

    def listing(self, folder):
        return json.loads(self.get("list/" + folder + "/0"))["items"]

    def check_hidden(self):
        self.assertTrue(self.cached.is_file())
        self.start()
        root, = self.listing("roots")
        items = self.listing(root["id"])
        with self.subTest("album"):
            self.assertEqual([i["name"] for i in items], ["ordinary", "normal.jpg"])
        other = next(i for i in items if i["name"] == "ordinary")
        self.assertEqual(self.listing(other["id"])[0]["name"], CUSTOM_CACHE_FOLDER)
        for folder in (self.first, self.cached.parent):
            key = self.gallery.item(self.a, folder, True)["id"]
            with self.subTest(folder=folder):
                with self.assertRaises(HTTPError) as error:
                    self.listing(key)
                self.assertEqual(error.exception.code, 404)
        key = self.gallery.item(self.a, self.cached, False)["id"]
        for kind in ("thumb", "preview"):
            with self.subTest(kind=kind):
                with self.assertRaises(HTTPError) as error:
                    self.get(kind + "/" + key)
                self.assertEqual(error.exception.code, 404)
        photo = self.gallery.item(self.a, self.photo, False)["id"]
        self.assertTrue(self.get("preview/" + photo))
        original = self.get("thumb/" + photo)
        with patch("src.thumbnail_cache.create_thumbnail_file", side_effect=AssertionError):
            self.assertEqual(original, self.get("thumb/" + photo))

    def test_no_migration_and_restart(self):
        self.switch(self.second)
        self.check_hidden()

    def test_partial_migration(self):
        with patch("src.thumbnail_storage.filecmp.cmp", side_effect=[True, False]):
            self.assertEqual(self.switch(self.second, True), 1)
        self.check_hidden()

    def test_multiple_switches_and_default(self):
        self.switch(self.second)
        child = self.second / "nested"
        child.mkdir()
        self.switch(app_paths.thumbnail_dir())
        AppSettings().set_root_folders([self.a, self.first, self.cached.parent, self.second, child])
        self.start()
        self.assertEqual([i["name"] for i in self.listing("roots")], ["A"])

    def test_failed_save_and_cancel(self):
        candidate = self.album
        settings = AppSettings()
        with patch.object(settings._settings, "status", return_value=QSettings.Status.AccessError):
            with self.assertRaises(OSError):
                relocate_thumbnail_cache(self.first, candidate, migrate=False,
                                         save_location=settings.set_thumbnail_cache_dir)
        with self.assertRaises(CancelledError):
            self.switch(candidate, True, cancelled=lambda: True)
        self.assertEqual(AppSettings().thumbnail_cache_dir(), self.first)
        self.switch(self.second)
        self.check_hidden()

    def test_upgrade_records_previous_location_and_paging_skips_it(self):
        legacy = AppSettings()
        legacy._settings.remove("thumbnail_cache_history")
        legacy._settings.sync()
        self.switch(self.second)
        self.assertIn(self.first, AppSettings().thumbnail_cache_history())
        for n in range(60):
            (self.a / f"{n:02}").mkdir()
        self.start()
        root, = self.listing("roots")
        first = json.loads(self.get(f"list/{root['id']}/0"))
        with patch.object(AppSettings, "thumbnail_cache_history", side_effect=AssertionError):
            page = json.loads(self.get(f"list/{root['id']}/{first['next']}"))
            self.assertEqual([item["name"] for item in page["items"]], ["ordinary", "normal.jpg"])
            self.assertTrue(self.get("thumb/" + page["items"][1]["id"]))
