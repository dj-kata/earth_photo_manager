import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import struct
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage, QPainter

from src import analysis_cache as cache
from src import app_paths, thumbnail_cache as thumbs
from src.analysis_profile import Profile


class AnalysisCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=self.root))
        self.enterContext(patch.object(thumbs, "_save_windows_shell_thumbnail", return_value=False))
        self.cache = thumbs.ThumbnailCache(QSize(160, 120))
        self.path = self.root / "original.jpg"
        self.save("red")

    def save(self, color):
        image = QImage(640, 480, QImage.Format_RGB32)
        image.fill(QColor(color))
        self.assertTrue(image.save(str(self.path)))

    def analyze(self, **kwargs):
        self.profile = Profile(1, 0)
        job = cache.AnalysisJob([self.path], self.cache, Event(), self.profile, **kwargs)
        return job.run()[self.path]

    def generate(self, width=160, height=120):
        name, _ = thumbs.load_thumbnail_for_display(
            self.path, self.cache.cache_dir, width, height, decode=False,
        )
        return Path(name)

    def test_other_size_never_decodes_original(self):
        self.generate(240, 180)
        with patch.object(thumbs, "read_original") as original, patch.object(cache, "sample_image") as fallback:
            self.assertEqual(len(self.analyze().pixels), 3072)
            original.assert_not_called()
            fallback.assert_not_called()
        self.assertEqual(self.profile.counts["thumbnail_hits"], 1)
        self.assertIsNone(self.cache.cached_path_for(self.path))

    def test_restart_size_change_and_memory(self):
        expected = self.analyze()
        self.cache = thumbs.ThumbnailCache(QSize(320, 240), self.root / "elsewhere")
        with patch.object(cache, "_sample") as decode:
            self.assertEqual(self.analyze(), expected)
            self.assertEqual(self.profile.counts["persistent_hits"], 1)
            with patch.object(cache, "_open_cache") as db:
                self.assertEqual(self.analyze(memory={self.path: expected}), expected)
                self.assertEqual(self.profile.counts["memory_hits"], 1)
                db.assert_not_called()
            decode.assert_not_called()

    def test_source_and_algorithm_change(self):
        old = self.analyze()
        self.save("white")
        new = self.analyze(memory={self.path: old})
        self.assertGreater(new.brightness, old.brightness)
        with patch.object(cache, "VERSION", cache.VERSION + 1):
            self.assertEqual(self.analyze(), new)
            self.assertEqual(self.profile.counts["persistent_hits"], 0)
            self.assertEqual(self.profile.counts["thumbnail_hits"], 1)

    def test_same_timestamp_and_size_replacement(self):
        self.path = self.root / "replacement.bmp"
        self.save("white")
        old = self.analyze()
        stamp = self.path.stat()
        other = self.root / "other.bmp"
        self.path.rename(other)
        self.save("black")
        os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(self.path.stat().st_size, stamp.st_size)
        self.assertLess(self.analyze().brightness, old.brightness)

    def test_corrupt_jpeg_and_database(self):
        jpeg = self.generate()
        jpeg.write_bytes(b"broken")
        cache.cache_path().write_bytes(b"invalid")
        sample = self.analyze()
        self.assertFalse(QImage(str(jpeg)).isNull())
        self.assertIsNotNone(sample)
        self.assertEqual(self.analyze(), sample)
        self.assertEqual(self.profile.counts["persistent_hits"], 1)
        with closing(sqlite3.connect(cache.cache_path())) as db, db:
            db.execute("UPDATE samples SET pixels=zeroblob(3072)")
        self.assertEqual(self.analyze(), sample)
        self.assertEqual(self.profile.counts["thumbnail_hits"], 1)

    def test_write_errors_do_not_discard_results(self):
        with patch.object(cache, "_write", side_effect=sqlite3.OperationalError("full")):
            with self.assertLogs(level="WARNING"):
                expected = self.analyze()
        self.assertIsNotNone(expected)
        self.assertEqual(self.analyze(), expected)
        self.assertEqual(self.profile.counts["thumbnail_hits"], 1)

    def test_generation_failure_falls_back_and_failures_retry(self):
        with patch.object(cache, "load_thumbnail_for_display", return_value=(None, None)):
            with patch.object(cache, "sample_image", return_value=None):
                self.assertIsNone(self.analyze())
                self.assertEqual(self.profile.counts["failures"], 1)
            self.assertIsNotNone(self.analyze())
            self.assertEqual(self.profile.counts["original_decodes"], 1)

    def test_forget_after_deletion(self):
        self.analyze()
        self.path.unlink()
        cache.forget_samples({self.path})
        with closing(sqlite3.connect(cache.cache_path())) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM samples").fetchone()[0], 0)

    def test_single_generation_across_workers(self):
        with patch.object(thumbs, "create_thumbnail_file", wraps=thumbs.create_thumbnail_file) as generate:
            with ThreadPoolExecutor(2) as pool:
                analysis = pool.submit(self.analyze)
                display = pool.submit(self.generate)
                self.assertIsNotNone(analysis.result())
                self.assertTrue(display.result().is_file())
            generate.assert_called_once()

    def test_batched_lookup_and_cancel(self):
        cancel = Event()
        paths = [self.root / f"{i}.jpg" for i in range(5)]
        for p in paths:
            p.write_bytes(self.path.read_bytes())
        job = cache.AnalysisJob(paths, self.cache, cancel)
        original = cache._sample

        def stop(path, *args):
            if path == paths[2]:
                cancel.set()
            return original(path, *args)

        with patch.object(cache, "_sample", stop), patch.object(cache, "BATCH", 2), \
                patch.object(cache, "_write", wraps=cache._write) as write, \
                patch.object(cache, "_lookup", wraps=cache._lookup) as lookup:
            self.assertEqual(list(job.run()), paths[:3])
            self.assertEqual(job.done, 3)
            self.assertEqual(write.call_count, 2)
            self.assertEqual(lookup.call_count, 2)

    def test_embedded_preview_orientation(self):
        # A black left half must become the top half after clockwise rotation.
        image = QImage(160, 120, QImage.Format_RGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        painter.fillRect(0, 0, 80, 120, QColor("black"))
        painter.end()
        preview = self.root / "embedded.jpg"
        image.save(str(preview))
        jpeg = preview.read_bytes()
        tiff = (b"II" + struct.pack("<HIH", 42, 8, 1)
                + struct.pack("<HHIII", 0x112, 3, 1, 6, 26)
                + struct.pack("<H", 2) + struct.pack("<HHII", 0x201, 4, 1, 56)
                + struct.pack("<HHIII", 0x202, 4, 1, len(jpeg), 0) + jpeg)
        data = b"Exif\0\0" + tiff
        self.path.write_bytes(b"\xff\xd8\xff\xe1" + struct.pack(">H", len(data)+2)
                              + data + self.path.read_bytes()[2:])
        sample = self.analyze()
        self.assertEqual(self.profile.counts["original_decodes"], 0)
        self.assertLess(max(sample.pixels[:96]), 10)
        self.assertGreater(min(sample.pixels[-96:]), 240)

    def test_unwritable_thumbnail_reuses_original_read(self):
        self.cache.cache_dir = self.root / "not_a_directory"
        self.cache.cache_dir.touch()
        sample = self.analyze()
        self.assertIsNotNone(sample)
        self.assertEqual(self.profile.counts["original_decodes"], 1)

    def test_unavailable_database_still_uses_thumbnail(self):
        self.generate()
        with patch.object(cache, "_connect", side_effect=sqlite3.OperationalError("denied")):
            with self.assertLogs(level="WARNING"):
                self.assertIsNotNone(self.analyze())
        self.assertEqual(self.profile.counts["original_decodes"], 0)
        self.assertEqual(self.profile.counts["thumbnail_hits"], 1)

    def test_source_changed_during_read_is_not_saved(self):
        read = cache._sample

        def replace(*args):
            sample = read(*args)
            self.save("black")
            return sample

        with patch.object(cache, "_sample", replace):
            self.assertIsNone(self.analyze())
        self.assertLess(self.analyze().brightness, 1)
        self.assertEqual(self.profile.counts["persistent_hits"], 0)

    def check_replacement(self, suffix, forget=False):
        self.path = self.root / ("same" + suffix)
        self.save("white")
        original = self.path.stat()
        self.generate()
        if forget:
            self.assertEqual(self.analyze().brightness, 255)
            cache.forget_samples({self.path})
        else:
            self.assertFalse(cache.cache_path().exists())
        self.path.rename(self.path.with_name("previous" + suffix))
        self.save("black")
        os.utime(self.path, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertEqual(self.path.stat().st_size, original.st_size)
        self.assertEqual(self.path.stat().st_mtime_ns, original.st_mtime_ns)
        self.assertEqual(self.analyze().brightness, 0)
        self.cache = thumbs.ThumbnailCache(QSize(160, 120))
        self.assertEqual(self.analyze().brightness, 0)
        self.assertEqual(self.profile.counts["persistent_hits"], 1)

    def test_display_only_jpeg_replacement(self):
        self.check_replacement(".jpg")

    def test_display_only_bmp_replacement(self):
        self.check_replacement(".bmp")

    def test_replacement_after_forget(self):
        self.check_replacement(".jpg", forget=True)

    def test_legacy_thumbnail_stays_provisional(self):
        jpeg = self.generate()
        old = thumbs.make_thumbnail_path(
            self.cache.cache_dir, self.path, self.path.stat(), 160, 120, legacy=True,
        )
        self.assertNotEqual(jpeg, old)
        old.parent.mkdir(parents=True, exist_ok=True)
        jpeg.rename(old)
        self.assertEqual(self.generate(), old)
        for _ in range(2):
            self.assertIsNotNone(self.analyze())
            self.assertEqual(self.profile.counts["original_decodes"], 0)
            self.assertEqual(self.profile.counts["legacy_hits"], 1)
            self.assertEqual(self.profile.counts["persistent_hits"], 0)
        with closing(sqlite3.connect(cache.cache_path())) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM samples").fetchone()[0], 0)

    def test_old_analysis_cannot_mask_new_source(self):
        with patch.object(cache, "VERSION", 1):
            previous = self.analyze()
        with closing(sqlite3.connect(cache.cache_path())) as db, db:
            db.execute("UPDATE samples SET brightness=255.0, checksum=?",
                       (cache._checksum(previous.pixels, 255.0),))
        self.assertLess(self.analyze().brightness, 100)
