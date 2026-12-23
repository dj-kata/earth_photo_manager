"""R3: refreshed scopes, fixed cursors, and transactional snapshot publication."""
from ipaddress import IPv4Interface
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from src.mobile_server import Gallery, MobileServer


class SnapshotRefreshTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "photos"
        self.a = self.root / "A"
        self.b = self.a / "B"
        self.c = self.b / "C"
        self.d = self.root / "D"
        for directory in (self.c, self.d):
            directory.mkdir(parents=True)
        self.gallery = Gallery([self.root], self.base / "cache", 1280)
        self.server = MobileServer(IPv4Interface("127.0.0.1/8"), 0, self.gallery)
        self.addCleanup(self.server.stop)
        # Scope identities are signed by the same session. No photo decoding.
        self.search = self.gallery.search

    def add(self, directory, name):
        path = directory / name
        path.touch()
        return path

    def request(self, path, body=None, *, cancel=False):
        data = b"" if cancel else json.dumps(body).encode() if body is not None else None
        with urlopen(Request(self.server.url + path, data=data,
                             headers={"Content-Type": "application/json"} if body is not None else {}),
                     timeout=4) as response:
            return json.load(response)

    def start(self, scope="all", directory=None, *, root=None, rescan=False, conditions=None):
        folder = self.gallery.item(root or self.root, directory or self.root, True)["id"]
        return self.request("search/start", dict(scope=scope, folder=folder,
                              rescan=rescan, conditions=conditions or {}))["job"]

    def wait(self, key):
        for _ in range(500):
            result = self.request(f"search/{key}/status")
            if result["status"] not in ("queued", "running"):
                return result
            time.sleep(.01)
        self.fail("search timeout")

    def cancel(self, key):
        job = self.search.jobs[key]
        self.request(f"search/{key}/cancel", cancel=True)
        return job

    def results(self, key):
        result = self.wait(key)
        self.assertEqual(result["status"], "complete")
        rows, cursor = [], "0"
        while cursor is not None:
            page = self.request(f"search/{key}/page/{cursor}")
            rows.extend(page["items"])
            cursor = page["next"]
        self.assertEqual(len(rows), result["count"])
        self.assertEqual(len({row["id"] for row in rows}), len(rows))
        return rows, result

    def count(self, *args, **kwargs):
        key = self.start(*args, **kwargs)
        rows, result = self.results(key)
        self.cancel(key)
        return len(rows), result["incomplete"]

    def names(self, *args, **kwargs):
        key = self.start(*args, **kwargs)
        rows, result = self.results(key)
        self.cancel(key)
        self.assertEqual(result["incomplete"], 0)
        return {self.gallery._decode(row["id"])[1] for row in rows}

    def test_all_rescan_invalidates_recursive_child(self):
        for i in range(25):
            self.add(self.b, f"{i:03}.jpg")
        self.assertEqual(self.count(), (25, 0))
        self.assertEqual(self.count("descendants", self.a), (25, 0))
        self.assertEqual(self.count("current", self.b), (25, 0))
        self.assertEqual(self.search.scans, 3)
        self.add(self.b, "new.jpg")
        self.assertEqual(self.count(rescan=True), (26, 0))
        self.assertEqual(self.count("descendants", self.a), (26, 0))
        self.assertEqual(self.count("current", self.b), (26, 0))
        self.assertEqual(self.search.scans, 6)
        # Reapplying a condition to the refreshed child is not another scan.
        self.assertEqual(self.count("descendants", self.a, conditions={"name": "new.jpg"}), (1, 0))
        self.assertEqual(self.search.scans, 6)

    def test_partial_rescan_updates_all_after_delete_rename_and_add(self):
        deleted = self.add(self.b, "delete.jpg")
        renamed = self.add(self.b, "old.jpg")
        unchanged = self.add(self.d, "other.jpg")
        self.assertEqual(self.count(), (3, 0))
        self.assertEqual(self.count("descendants", self.a), (2, 0))
        deleted.unlink()
        new_name = renamed.with_name("renamed.jpg")
        renamed.rename(new_name)
        added = self.add(self.c, "new.jpg")
        self.assertEqual(self.names("descendants", self.a, rescan=True), {new_name, added})
        self.assertEqual(self.names(), {new_name, added, unchanged})
        self.assertEqual(self.search.scans, 4)

    def test_recursive_child_rescan_keeps_direct_parent_and_sibling(self):
        self.add(self.a, "direct.jpg")
        self.add(self.b, "child.jpg")
        self.add(self.d, "other.jpg")
        self.assertEqual(self.count("current", self.a), (1, 0))
        self.assertEqual(self.count("descendants", self.b), (1, 0))
        self.assertEqual(self.count("descendants", self.d), (1, 0))
        self.add(self.c, "new.jpg")
        self.assertEqual(self.count("descendants", self.b, rescan=True), (2, 0))
        self.assertEqual(self.count("current", self.a), (1, 0))
        self.assertEqual(self.count("descendants", self.d), (1, 0))
        self.assertEqual(self.search.scans, 4)

    def test_current_rescan_invalidates_recursive_ancestor_not_child(self):
        self.add(self.a, "direct.jpg")
        self.add(self.b, "child.jpg")
        self.assertEqual(self.count("descendants", self.root), (2, 0))
        self.assertEqual(self.count("current", self.b), (1, 0))
        self.add(self.a, "new.jpg")
        # Third snapshot fills the LRU; overlap invalidation must remove the
        # ancestor without evicting or scanning the unrelated direct child.
        self.assertEqual(self.count("current", self.a, rescan=True), (2, 0))
        self.assertEqual(self.count("current", self.b), (1, 0))
        self.assertEqual(self.count("descendants", self.root), (3, 0))
        self.assertEqual(self.search.scans, 4)

    def test_recursive_ancestor_invalidates_direct_and_recursive_descendants(self):
        self.add(self.b, "child.jpg")
        self.assertEqual(self.count("current", self.b), (1, 0))
        self.assertEqual(self.count("descendants", self.b), (1, 0))
        self.add(self.b, "new.jpg")
        self.assertEqual(self.count("descendants", self.a, rescan=True), (2, 0))
        self.assertEqual(self.count("current", self.b), (2, 0))
        self.assertEqual(self.count("descendants", self.b), (2, 0))
        self.assertEqual(self.search.scans, 5)

    def test_overlapping_registered_roots_are_compared_by_directory(self):
        self.gallery.roots = (self.root, self.b)
        initial = self.add(self.b, "one.jpg")
        self.assertEqual(self.count("current", self.b), (1, 0))
        self.assertEqual(self.count("descendants", self.a), (1, 0))
        added = self.add(self.b, "two.jpg")
        self.assertEqual(self.count("current", self.b, root=self.b, rescan=True), (2, 0))
        self.assertEqual(self.count("current", self.b), (2, 0))
        self.assertEqual(self.count("descendants", self.a), (2, 0))
        self.assertEqual(self.names(), {initial, added})
        self.assertEqual(self.search.scans, 6)

    def test_other_client_keeps_fixed_count_order_and_cursor(self):
        files = [self.add(self.b, f"{i:03}.jpg") for i in range(65)]
        first = self.start()
        self.assertEqual(self.wait(first)["count"], 65)
        page = self.request(f"search/{first}/page/0")
        self.assertEqual(len(page["items"]), 60)
        prior_paths = [self.gallery._decode(row["id"])[1] for row in page["items"]]
        self.assertEqual(prior_paths, files[:60])
        files[60].unlink()
        files[61].rename(files[61].with_name("renamed.jpg"))
        self.add(self.b, "new.jpg")
        self.add(self.b, "extra.jpg")
        self.assertEqual(self.count("descendants", self.a, rescan=True), (66, 0))
        old_tail = self.request(f"search/{first}/page/{page['next']}")
        self.assertEqual(old_tail["count"], 65)
        self.assertEqual([self.gallery._decode(row["id"])[1] for row in old_tail["items"]], files[60:])
        self.assertEqual([bool(row.get("unavailable")) for row in old_tail["items"]],
                         [True, True, False, False, False])
        self.assertEqual(self.count(), (66, 0))
        self.assertEqual(self.search.scans, 3)

    def test_failed_and_cancelled_refresh_do_not_publish_overlapping_snapshots(self):
        self.add(self.b, "old.jpg")
        self.assertEqual(self.count(), (1, 0))
        self.assertEqual(self.count("descendants", self.a), (1, 0))
        old_snapshots = dict(self.search.snapshots)
        self.add(self.b, "new.jpg")
        with patch.object(self.search, "_metadata", side_effect=OSError("fixture")):
            key = self.start(rescan=True)
            self.assertEqual(self.wait(key)["status"], "failed")
            self.cancel(key)
        self.assertEqual(dict(self.search.snapshots), old_snapshots)

        started, release = threading.Event(), threading.Event()
        original = self.search._metadata
        def delayed(job, entries):
            started.set()
            if not release.wait(4):
                raise TimeoutError("fixture")
            return original(job, entries)
        with patch.object(self.search, "_metadata", side_effect=delayed):
            key = self.start("descendants", self.a, rescan=True)
            try:
                self.assertTrue(started.wait(4))
                job = self.cancel(key)
                release.set()
                job.future.result(4)
                self.assertEqual(job.status, "cancelled")
            finally:
                release.set()
        self.assertEqual(dict(self.search.snapshots), old_snapshots)
        self.assertEqual(self.count(), (1, 0))
        self.assertEqual(self.count("descendants", self.a), (1, 0))
        self.assertEqual(self.search.scans, 4)

    def test_incomplete_refresh_is_visible_but_does_not_replace_healthy_cache(self):
        self.add(self.a, "direct.jpg")
        self.add(self.b, "child.jpg")
        self.assertEqual(self.count(), (2, 0))
        self.assertEqual(self.count("descendants", self.a), (2, 0))
        previous = dict(self.search.snapshots)
        from src import mobile_search
        original = mobile_search.os.scandir
        def incomplete(directory):
            if directory == self.b:
                raise PermissionError("fixture")
            return original(directory)
        with patch.object(mobile_search.os, "scandir", side_effect=incomplete):
            self.assertEqual(self.count(rescan=True), (1, 1))
        self.assertEqual(dict(self.search.snapshots), previous)
        self.assertEqual(self.count(), (2, 0))
        self.assertEqual(self.count("descendants", self.a), (2, 0))
        self.assertEqual(self.search.scans, 3)


if __name__ == "__main__":
    unittest.main()
