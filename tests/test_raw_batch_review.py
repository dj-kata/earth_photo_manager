import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from src import photo_culling as culling
from src.models import ImageFile


class RawBatchReviewTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def pairs(self, *names):
        images = []
        for name in names:
            path = self.root / (name + ".jpg")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            path.with_suffix(".nef").touch()
            images.append(ImageFile(path, self.root))
        return images

    def overlap(self, names, inject_at, reverse=False, add_in=None):
        images = self.pairs(*names)
        targets = culling.raw_targets(images)
        self.assertEqual(len(targets), len(images))
        if reverse:
            targets = dict(reversed(targets.items()))
        folder = self.root / inject_at
        extra = (self.root / add_in if add_in else folder) / "A.cr3"
        extra.parent.mkdir(exist_ok=True)
        scan = os.scandir
        visits = 0

        def inject(path):
            nonlocal visits
            if Path(path) == folder:
                visits += 1
                if visits == 2:
                    before = extra.parent.stat()
                    extra.touch(exist_ok=False)
                    if add_in:
                        # Ensure the independent directory change is observable
                        # even on filesystems with coarse timestamp resolution.
                        os.utime(extra.parent, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
            return scan(path)

        batch = culling.RawBatch(targets, Path.unlink)
        with patch("os.scandir", inject):
            self.assertEqual(batch.run(images, Event()), [])
        self.assertGreaterEqual(visits, 2)
        self.assertTrue(extra.exists())
        self.assertTrue((self.root / "A.nef").exists())
        self.assertEqual(batch.count, len(images) - 1)
        for image in images[1:]:
            self.assertFalse(image.path.with_suffix(".nef").exists())

    def test_parent_first(self):
        self.overlap(["A", "sub/B"], "sub")

    def test_child_first(self):
        self.overlap(["A", "sub/B"], "sub", reverse=True)

    def test_three_levels(self):
        self.overlap(["A", "sub/B", "sub/deep/C"], "sub/deep")

    def test_sibling_addition(self):
        self.overlap(["A", "sub/B"], "sub", add_in="other")

    def test_normal_overlap(self):
        images = self.pairs("A", "sub/B", "sub/deep/C")
        batch = culling.RawBatch(culling.raw_targets(images), Path.unlink)
        with patch.object(culling, "raw_targets", wraps=culling.raw_targets) as scan:
            self.assertEqual(batch.run(images, Event()), [])
        self.assertEqual(batch.count, 3)
        self.assertEqual(scan.call_count, 1)

    def refresh_error(self, error, independent=False, rescan_again=False):
        names = ["photos/A", "photos/B", "photos/C"]
        if independent:
            names.append("elsewhere/D")
        if rescan_again:
            names.extend(["elsewhere/D", "elsewhere/E"])
        images = self.pairs(*names)
        targets = culling.raw_targets(images)
        order = [image.path.with_suffix(".nef") for image in images]
        if rescan_again:
            # A, B, D, E, C: after B fails, D triggers another refresh before C.
            order.append(order.pop(2))
        folder = order[0].parent
        deleted = []
        failures = []
        refreshes = 0
        original_scan = culling.raw_targets
        original_stamp = culling._stamp

        def delete(path):
            path.unlink()
            deleted.append(path)
            if len(deleted) == 1:
                (folder / "unrelated.txt").touch()
            elif rescan_again and len(deleted) == 2:
                (path.parent / "another.txt").touch()

        def scan(*args, **kwargs):
            nonlocal refreshes
            result = original_scan(*args, **kwargs)
            if deleted:
                refreshes += 1
            return result

        def stamp(path):
            if refreshes and not failures and path == folder:
                failures.append(path)
                raise error("temporary failure")
            return original_stamp(path)

        batch = culling.RawBatch({p: targets[p] for p in order}, delete)
        with patch.object(culling, "raw_targets", scan), patch.object(culling, "_stamp", stamp):
            with self.assertLogs(level="ERROR"):
                self.assertEqual(batch.run(images, Event()), [])
        self.assertEqual(failures, [folder])
        self.assertEqual(refreshes, 2 if rescan_again else 1)
        self.assertEqual(deleted, [order[0]] + [p for p in order if p.parent != folder])
        self.assertTrue(all((folder / name).exists() for name in ("B.nef", "C.nef")))

    def test_refresh_permission_error(self):
        self.refresh_error(PermissionError)

    def test_refresh_io_error(self):
        self.refresh_error(OSError)

    def test_independent_scope_continues(self):
        self.refresh_error(PermissionError, independent=True)

    def test_another_refresh_cannot_restore_failed_candidates(self):
        self.refresh_error(OSError, rescan_again=True)

    def test_unlocated_error_stops_all_scopes(self):
        images = self.pairs("one/A", "two/B")
        batch = culling.RawBatch(culling.raw_targets(images), Path.unlink)
        with patch.object(culling._DirectoryIndex, "changed", side_effect=OSError) as check:
            with self.assertLogs(level="ERROR"):
                self.assertEqual(batch.run(images, Event()), [])
        check.assert_called_once()
        self.assertEqual(batch.count, 0)
        self.assertTrue(all(p.exists() for p in batch.approved))

    def test_cancel_during_refresh(self):
        images = self.pairs("A", "B", "C")
        cancel = Event()
        deleted = []
        scan = culling.raw_targets

        def delete(path):
            path.unlink()
            deleted.append(path)
            (self.root / "unrelated.txt").touch()

        def cancel_refresh(*args, **kwargs):
            if deleted:
                cancel.set()
            return scan(*args, **kwargs)

        batch = culling.RawBatch(scan(images), delete)
        with patch.object(culling, "raw_targets", cancel_refresh):
            self.assertEqual(batch.run(images, cancel), [])
        self.assertTrue(cancel.is_set())
        self.assertEqual(len(deleted), 1)
        self.assertEqual(batch.count, 1)
