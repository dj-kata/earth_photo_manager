import json
import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from ipaddress import IPv4Interface
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from PySide6.QtGui import QImage

from src import thumbnail_cache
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
        self.assertEqual(len(self.listing(self.key, page["next"])["items"]), 1)

    @patch("src.thumbnail_cache._save_windows_shell_thumbnail", return_value=False)
    def test_preview_and_cached_thumbnail(self, _shell):
        path = self.root / "a.jpg"
        image = QImage(2400, 1200, QImage.Format.Format_RGB32)
        image.fill(0xff008800)
        self.assertTrue(image.save(str(path)))
        key = self.listing(self.key)["items"][0]["id"]
        preview = QImage.fromData(self.get("preview/" + key))
        self.assertEqual((preview.width(), preview.height()), (1280, 640))
        self.assertEqual(QImage.fromData(self.get("thumb/" + key)).width(), 320)
        with patch("src.thumbnail_cache.create_thumbnail_file") as generate:
            self.assertEqual(QImage.fromData(self.get("thumb/" + key)).width(), 320)
            generate.assert_not_called()

    def test_existing_cache_priority(self):
        path = self.root / "medium.jpg"
        image = QImage(640, 320, QImage.Format.Format_RGB32)
        image.fill(0xff008800)
        self.assertTrue(image.save(str(path)))
        key = self.listing(self.key)["items"][0]["id"]
        for width in (160, 240, 320):
            cached = make_thumbnail_path(self.cache, path, path.stat(), width, width*3//4)
            cached.parent.mkdir(parents=True, exist_ok=True)
            self.assertTrue(image.scaled(width, width//2).save(str(cached)))
            self.assertEqual(QImage.fromData(self.get("thumb/" + key)).width(), width)

    @patch("src.thumbnail_cache._save_windows_shell_thumbnail", return_value=False)
    def test_concurrent_cache_repair_update_and_restart(self, _shell):
        path = self.root / "concurrent.png"
        image = QImage(640, 320, QImage.Format.Format_RGB32)
        image.fill(0xff008800)
        self.assertTrue(image.save(str(path)))
        key = self.listing(self.key)["items"][0]["id"]
        cached = make_thumbnail_path(self.cache, path, path.stat(), 320, 240)
        cached.parent.mkdir(parents=True)
        cached.write_bytes(b"broken")
        # Mock.call_args would keep QImageReader and its Windows file handle alive.
        original = thumbnail_cache.read_original
        decodes = 0

        def counted(reader):
            nonlocal decodes
            decodes += 1
            return original(reader)

        with patch.object(thumbnail_cache, "read_original", counted):
            with ThreadPoolExecutor(6) as pool:
                results = list(pool.map(lambda _: self.gallery.image(key, True), range(12)))
            self.assertEqual(decodes, 1)
            self.assertEqual(set(results), {cached.read_bytes()})
            decodes = 0
            other = Gallery([self.root], self.cache, 1920)
            new_key = other.item(self.root, path, False)["id"]
            self.assertEqual(other.image(new_key, True), results[0])
            self.assertEqual(decodes, 0)
            self.assertTrue(image.scaled(80, 80).save(str(path)))
            self.assertEqual(QImage.fromData(other.image(new_key, True)).width(), 80)
            self.assertEqual(decodes, 1)

    def test_pc_generation_and_cache_deletion(self):
        path = self.root / "shared.png"
        image = QImage(600, 300, QImage.Format.Format_RGB32)
        image.fill(0xff112233)
        self.assertTrue(image.save(str(path)))
        key = self.listing(self.key)["items"][0]["id"]
        target = make_thumbnail_path(self.cache, path, path.stat(), 320, 240)

        def pc_update():
            with thumbnail_cache.thumbnail_lock(path):
                target.unlink(missing_ok=True)
                thumbnail_cache.load_thumbnail_for_display(
                    path, self.cache, 320, 240, decode=True,
                )

        with ThreadPoolExecutor(4) as pool:
            updates = []
            reads = []
            for _ in range(6):
                updates.append(pool.submit(pc_update))
                reads.append(pool.submit(self.gallery.image, key, True))
            for update in updates:
                update.result()
            for read in reads:
                self.assertFalse(QImage.fromData(read.result()).isNull())
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_cache_write_failure(self):
        path = self.root / "sample.png"
        image = QImage(600, 300, QImage.Format.Format_RGB32)
        image.fill(0xff112233)
        self.assertTrue(image.save(str(path)))
        self.cache.touch()
        key = self.listing(self.key)["items"][0]["id"]
        self.assertEqual(QImage.fromData(self.gallery.image(key, True)).width(), 320)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_stateless_ids_across_clients(self):
        image = QImage(80, 80, QImage.Format.Format_RGB32)
        for i in range(5):
            folder = self.root / str(i)
            folder.mkdir()
            image.fill(0xff008800 + i)
            self.assertTrue(image.save(str(folder / "same.png")))
        folders = self.listing(self.key)["items"]
        first = self.listing(folders[0]["id"])["items"][0]["id"]
        second = build_opener(ProxyHandler({}))
        for folder in folders[1:]:
            with second.open(self.server.url + "list/" + folder["id"] + "/0") as response:
                item = json.load(response)["items"][0]
                self.assertNotEqual(first, item["id"])
        self.assertEqual(self.gallery.lookup(first)[1], self.root / "0" / "same.png")
        self.assertFalse(QImage.fromData(self.get("preview/" + first)).isNull())
        self.assertEqual(self.listing(folders[0]["id"])["items"][0]["id"], first)
        self.assertFalse(any(isinstance(v, dict) for v in vars(self.gallery).values()))
        with self.assertRaises(ValueError):
            Gallery([self.root], self.cache, 1280).lookup(first)
        with self.assertRaises(ValueError):
            self.gallery.lookup(("A" if first[0] != "A" else "B") + first[1:])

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

    def test_immediate_restart(self):
        interface = self.server.interface
        port = self.server.server_port
        for edge in (1280, 1920, 3840):
            old = self.server.url
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.sendall(f"GET /{self.server.token}/ HTTP/1.0\r\n\r\n".encode())
                self.assertIn(b"200 OK", client.recv(1024))
                while client.recv(4096):
                    pass
            self.server.stop()
            self.server = MobileServer(interface, port, Gallery([self.root], self.cache, edge))
            self.addCleanup(self.server.stop)
            self.assertNotEqual(old, self.server.url)
            with self.assertRaises(HTTPError) as error:
                self.client.open(old)
            self.assertEqual(error.exception.code, 404)
            self.assertIn(b"Earth Photo Manager", self.get(""))
            with self.assertRaises(OSError):
                MobileServer(interface, port, self.gallery)

    def test_internal_directories(self):
        from src import app_paths
        from src.thumbnail_storage import CUSTOM_CACHE_FOLDER
        with patch.object(app_paths, "app_root", return_value=self.root):
            cache = self.root / CUSTOM_CACHE_FOLDER
            ordinary = self.root / "other" / CUSTOM_CACHE_FOLDER
            ordinary.mkdir(parents=True)
            photo = self.root / "photo.png"
            image = QImage(400, 300, QImage.Format.Format_RGB32)
            image.fill(0xff112233)
            self.assertTrue(image.save(str(photo)))
            gallery = Gallery([self.root], cache, 1280)
            key = gallery.item(self.root, self.root, True)["id"]
            pid = gallery.item(self.root, photo, False)["id"]
            for _ in range(2):
                self.assertTrue(gallery.image(pid, True))
                self.assertTrue(gallery.image(pid, False))
                names = [i["name"] for i in gallery.listing(key, 0)["items"]]
                self.assertNotIn(CUSTOM_CACHE_FOLDER, names)
                self.assertNotIn("data", names)
            self.assertEqual(len(list(cache.rglob("*.jpg"))), 1)
            other = gallery.item(self.root, ordinary.parent, True)["id"]
            self.assertEqual(gallery.listing(other, 0)["items"][0]["name"], CUSTOM_CACHE_FOLDER)
            for internal in (app_paths.data_dir(), app_paths.thumbnail_dir(), cache):
                child = internal / "private"
                child.mkdir(parents=True)
                hidden = child / "hidden.jpg"
                self.assertTrue(image.save(str(hidden)))
                roots = Gallery([self.root, internal, child], cache, 1280)
                self.assertEqual(len(roots.listing("roots", 0)["items"]), 1)
                with self.assertRaises(ValueError):
                    gallery.listing(gallery.item(self.root, child, True)["id"], 0)
                for thumb in (True, False):
                    with self.assertRaises(ValueError):
                        gallery.image(gallery.item(self.root, hidden, False)["id"], thumb)
            self.assertEqual(len(list(cache.rglob("*.jpg"))), 2)

    def test_stable_pages(self):
        a, b = self.root / "A", self.root / "B"
        a.mkdir()
        b.mkdir()
        for i in range(1, 63):
            (a / f"{i:03}.jpg").touch()
        folders = self.listing(self.key)["items"]
        for switch in (True, False):
            for change in ("delete", "insert", "none"):
                with self.subTest(switch=switch, change=change):
                    first = self.listing(folders[0]["id"])
                    if change == "delete":
                        (a / "001.jpg").unlink()
                    if change == "insert":
                        (a / "000.jpg").touch()
                    if switch:
                        self.listing(folders[1]["id"])
                    second = self.listing(folders[0]["id"], first.get("next", PAGE))
                    (a / "001.jpg").touch()
                    (a / "000.jpg").unlink(missing_ok=True)
                    names = [i["name"] for i in first["items"] + second["items"]]
                    self.assertEqual(names[59:], ["060.jpg", "061.jpg", "062.jpg"])
                    self.assertFalse(second["more"])

    def test_cached_page_filters_internal_items_without_rescan(self):
        cache = self.root / "zz-cache"
        for i in range(PAGE + 1):
            (self.root / f"a{i}").mkdir()
        cache.mkdir()
        (self.root / "z-last.jpg").touch()
        gallery = Gallery([self.root], cache, 1280)
        key = gallery.item(self.root, self.root, True)["id"]
        first = gallery.listing(key, 0)
        with patch("src.mobile_server.os.scandir", side_effect=AssertionError("rescanned")):
            rest = gallery.listing(key, first["next"])
        self.assertEqual([i["name"] for i in rest["items"]], ["a9", "z-last.jpg"])
