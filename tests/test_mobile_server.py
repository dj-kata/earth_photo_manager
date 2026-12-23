import json
import tempfile
import unittest
from ipaddress import IPv4Interface
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from PySide6.QtGui import QImage

from src.mobile_server import Gallery, MobileServer, PAGE
from src.thumbnail_cache import make_thumbnail_path


class MobileServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "写真"
        self.root.mkdir()
        self.cache = Path(tmp.name) / "cache"
        self.gallery = Gallery([self.root], self.cache, 1280)
        self.server = MobileServer(IPv4Interface("127.0.0.1/32"), 0, self.gallery)
        self.addCleanup(self.server.stop)
        self.client = build_opener(ProxyHandler({}))
        self.key = self.listing("roots")["items"][0]["id"]

    def get(self, path):
        with self.client.open(self.server.url + path, timeout=5) as response:
            return response.read()

    def listing(self, key, offset=0):
        return json.loads(self.get(f"list/{key}/{offset}"))

    def test_session_and_scope(self):
        self.assertFalse(self.server.verify_request(None, ("10.0.0.2", 80)))
        self.assertIn(b"Earth Photo Manager", self.get(""))
        with self.assertRaises(HTTPError) as error:
            self.client.open(self.server.url.replace(self.server.token, "wrong"))
        self.assertEqual(error.exception.code, 404)
        for path in ("list/../0", "preview/%2e%2e", "thumb/unknown", "list/roots/-1"):
            with self.assertRaises(HTTPError):
                self.get(path)

    def test_folder_pagination(self):
        folder = self.root / "動物"
        folder.mkdir()
        (self.root / "private.txt").touch()
        for i in range(PAGE):
            (self.root / f"{i:03}.JPG").touch()
        page = self.listing(self.key)
        self.assertTrue(page["more"])
        self.assertEqual(len(page["items"]), PAGE)
        self.assertEqual(page["items"][0]["name"], "動物")
        self.assertEqual(self.listing(page["items"][0]["id"])["items"], [])
        self.assertEqual(len(self.listing(self.key, PAGE)["items"]), 1)

    def test_preview_and_cached_thumbnail(self):
        path = self.root / "a.jpg"
        image = QImage(2400, 1200, QImage.Format.Format_RGB32)
        image.fill(0xff008800)
        self.assertTrue(image.save(str(path)))
        key = self.listing(self.key)["items"][0]["id"]
        preview = QImage.fromData(self.get("preview/" + key))
        self.assertEqual((preview.width(), preview.height()), (1280, 640))
        self.assertEqual(QImage.fromData(self.get("thumb/" + key)).width(), 320)
        cached = make_thumbnail_path(self.cache, path, path.stat(), 240, 180)
        cached.parent.mkdir(parents=True)
        self.assertTrue(image.scaled(240, 120).save(str(cached)))
        self.assertEqual(QImage.fromData(self.get("thumb/" + key)).width(), 240)

    def test_replaced_directory_is_rejected(self):
        folder = self.root / "folder"
        folder.mkdir()
        key = self.listing(self.key)["items"][0]["id"]
        folder.rmdir()
        try:
            folder.symlink_to(self.root.parent, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.listing(self.key)["items"], [])
        with self.assertRaises(HTTPError):
            self.listing(key)
