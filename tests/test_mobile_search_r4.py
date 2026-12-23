"""Deterministic fairness/cancellation regression (no wall-clock thresholds)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.mobile_search import BROWSE_WORK_INTERVAL, Conditions, Job, SearchCancelled, SearchManager
from src.mobile_server import Gallery


class VirtualClock:
    def __init__(self):
        self.now = 100.0
        self.waits = []

    def __call__(self):
        return self.now

    def work(self, seconds):
        self.now += seconds

    def wait(self, seconds):
        self.waits.append(seconds)
        # Simulate the actual wait, plus arbitrary scheduler delay.
        self.now += seconds + 0.1
        return False


class SearchFairnessTests(TestCase):
    def test_fixed_busy_state_does_not_wait_per_directory(self):
        with TemporaryDirectory() as temp:
            base=Path(temp).resolve();root=base/"photos";root.mkdir()
            for i in range(25):
                directory=root/f"d{i}";directory.mkdir()
                (directory/"photo.jpg").touch()
            gallery=Gallery([root],base/"cache",1280)
            try:
                clean=gallery.search._scan(Job(("all",),Conditions(),False,False))
                job=Job(("all",),Conditions(),False,False)
                clock=VirtualClock()
                with patch("src.mobile_search.monotonic",clock), gallery.browsing():
                    job.stop.wait=clock.wait
                    busy=gallery.search._scan(job)
                self.assertEqual(clean.entries,busy.entries)
                self.assertEqual(len(busy.entries),25)
                # 26 directories, but no virtual work elapsed between calls.
                # Exactly one priority pause, even if scheduling waited longer.
                self.assertEqual(clock.waits,[.01])
            finally:
                gallery.search.close()

    def test_yield_only_after_work_and_check_cancel_on_every_call(self):
        gallery=Mock()
        gallery.browse_busy.return_value=True
        manager=SearchManager(gallery)
        try:
            job=Job(("all",),Conditions(),False,False)
            clock=VirtualClock(); job.stop.wait=clock.wait
            with patch("src.mobile_search.monotonic",clock):
                manager._yield_to_browse(job)
                for _ in range(30):
                    manager._yield_to_browse(job)
                self.assertEqual(clock.waits,[.01])
                # Useful work, not including the actual wait. The
                # configured interval must elapse before another pause.
                clock.work(BROWSE_WORK_INTERVAL-.001)
                manager._yield_to_browse(job)
                self.assertEqual(clock.waits,[.01])
                clock.work(.002)
                manager._yield_to_browse(job)
                self.assertEqual(clock.waits,[.01,.01])
                job.stop.set()
                # Cancellation is checked even before a yield deadline.
                with self.assertRaises(SearchCancelled):
                    manager._yield_to_browse(job)
        finally:manager.close()

    def test_normal_pause_window_and_sqlite_cap(self):
        gallery=Mock()
        gallery.browse_busy.return_value=True
        manager=SearchManager(gallery)
        try:
            for stage,expected in (("scan",5),("filter",1)):
                with self.subTest(stage=stage):
                    job=Job(("all",),Conditions(),False,False)
                    job.stage=stage
                    clock=VirtualClock()
                    def timely_wait(seconds):
                        clock.waits.append(seconds)
                        clock.work(seconds)
                        return False
                    job.stop.wait=timely_wait
                    with patch("src.mobile_search.monotonic",clock):
                        manager._yield_to_browse(job)
                        for _ in range(30):
                            manager._yield_to_browse(job)
                    self.assertEqual(clock.waits,[.01]*expected)
        finally:manager.close()

    def test_cancel_during_wait_is_immediate(self):
        gallery=Mock()
        gallery.browse_busy.return_value=True
        manager=SearchManager(gallery)
        try:
            job=Job(("all",),Conditions(),False,False)
            def wait(seconds):
                self.assertEqual(seconds,.01)
                job.stop.set()
                return True
            job.stop.wait=wait
            with self.assertRaises(SearchCancelled):
                manager._yield_to_browse(job)
        finally:manager.close()
