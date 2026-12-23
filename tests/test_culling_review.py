import os
import random
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QListWidget, QMessageBox, QSpinBox, QWidget

from src.main_window import MainWindow, FileListWidget, FILE_DELETE_MODE_PERMANENT, FILE_DELETE_MODE_TRASH
from src.models import ImageFile
from src.tag_store import TagStore
from src.photo_culling import RawBatch, Sample, analyze, raw_targets, similar_neighbors


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.jpeg = self.root / "A.jpg"
        self.raw = self.root / "A.nef"
        self.jpeg.write_bytes(b"jpeg")
        self.raw.write_bytes(b"raw")
        self.images = [ImageFile(self.jpeg, self.root)]
        view = self.view = Mock(spec=MainWindow)
        view.settings = Mock()
        view.tag_store = Mock()
        view.status = Mock()
        view.language = "ja"
        view.raw_developed_filter_cache = {}
        view._tr = MainWindow._tr.__get__(view)
        view.raw_scan_cancel = None
        view._confirm_raw_deletion = MainWindow._confirm_raw_deletion.__get__(view)
        view.thumbnail_closing = False
        view._scan_raw = lambda images, cancel, batch=None: (
            batch.run(images, cancel) if batch else raw_targets(images, cancel)
        )
        view.settings.file_delete_mode.return_value = FILE_DELETE_MODE_PERMANENT

    def confirm(self, change=lambda: None):
        with patch("src.main_window.QMessageBox") as box:
            box.Yes, box.No = QMessageBox.Yes, QMessageBox.No
            def approve():
                change()
                return box.Yes
            box.return_value.exec.side_effect = approve
            MainWindow._delete_raw_only(self.view, self.images)
            box.return_value.exec.assert_called_once()

    def test_raw_replaced(self):
        self.confirm(lambda: self.raw.write_bytes(b"replacement"))
        self.view._delete_image_file.assert_not_called()

    def test_jpeg_replaced(self):
        new = self.root / "new.jpg"
        new.write_bytes(b"same")
        self.confirm(lambda: new.replace(self.jpeg))
        self.view._delete_image_file.assert_not_called()

    def test_jpeg_removed(self):
        self.confirm(self.jpeg.unlink)
        self.view._delete_image_file.assert_not_called()

    def test_raw_link(self):
        def change():
            self.raw.unlink()
            self.raw.symlink_to(self.jpeg)
        self.confirm(change)
        self.view._delete_image_file.assert_not_called()

    def test_another_candidate(self):
        self.view.settings.file_delete_mode.return_value = FILE_DELETE_MODE_TRASH
        self.confirm((self.root / "A.cr3").touch)
        self.view._delete_image_file.assert_not_called()

    def test_shared_raw(self):
        sub = self.root / "sub"
        sub.mkdir()
        self.raw.rename(sub / self.raw.name)
        jpeg = sub / self.jpeg.name
        jpeg.touch()
        self.images.append(ImageFile(jpeg, self.root))
        self.assertFalse(raw_targets(self.images))

    def test_incomplete_search(self):
        denied = self.root / "denied"
        denied.mkdir()
        scan = os.scandir
        def limited(path):
            if Path(path) == denied:
                raise PermissionError(path)
            return scan(path)
        with patch("os.scandir", limited):
            self.assertFalse(raw_targets(self.images))

    def test_mixed_trash(self):
        jpeg = self.root / "B.jpg"
        jpeg.touch()
        raw = self.root / "B.cr3"
        raw.touch()
        self.images.append(ImageFile(jpeg, self.root))
        self.view.settings.file_delete_mode.return_value = FILE_DELETE_MODE_TRASH
        self.confirm(lambda: self.raw.write_bytes(b"changed"))
        self.view._delete_image_file.assert_called_once_with(raw, FILE_DELETE_MODE_TRASH)
        self.assertEqual(self.jpeg.read_bytes(), b"jpeg")
        self.assertTrue(jpeg.exists())
        self.assertFalse(self.view.tag_store.mock_calls)

    def test_pending_brightness(self):
        v = self.view
        v.bright_checkbox = QCheckBox()
        v.bright_checkbox.setChecked(True)
        v.raw_developed_filter_checkbox = QCheckBox()
        v.samples = {}
        v.analysis_future = Future()
        v.include_filter_statuses = v.exclude_filter_statuses = set()
        v.include_filter_tag_ids = v.exclude_filter_tag_ids = []
        self.assertTrue(MainWindow._image_matches_tag_filters(v, self.images[0]))

    def test_individual_failure(self):
        good = Sample(bytes(3072), 0)
        with patch("src.photo_culling.sample_image", side_effect=[ValueError(), good]):
            self.assertEqual(analyze([self.jpeg, self.raw], Event()), {self.jpeg: None, self.raw: good})

    def test_comparison(self):
        rng = random.Random(12)
        black = bytes(3072)
        edge = bytes([10]) * 3072
        pairs = [(black, edge), (bytes([11]) + edge[1:], black)]
        for limit in (20, 30, 31, 256):
            for _ in range(10):
                pairs.append(tuple(bytes(rng.randrange(limit) for _ in black) for _ in range(2)))
        for left, right in pairs:
            expected = sum(abs(x-y) for x, y in zip(left, right)) <= 30720
            samples = {self.jpeg: Sample(left, 0), self.raw: Sample(right, 0)}
            self.assertEqual(bool(similar_neighbors(list(samples), samples)), expected)

    def analysis_view(self):
        v = self.view
        for method in (
            "_current_image", "_selected_images", "_add_file_list_item",
            "_image_matches_tag_filters", "_apply_tag_filters", "_start_analysis",
            "_stop_analysis", "_collect_analysis", "_change_brightness", "_apply_brightness",
        ):
            setattr(v, method, getattr(MainWindow, method).__get__(v))
        v.file_list = FileListWidget()
        v.file_list.setSelectionMode(QListWidget.ExtendedSelection)
        v.file_items_by_path = {}
        v.thumbnail_applied_paths_by_source = {}
        v.preview = Mock()
        v.preview_window = None
        v.samples = {}
        v.analysis_future = None
        v.analysis_cancel = Event()
        v.analysis_label = QLabel()
        v.analysis_timer = Mock()
        v.analysis_executor = Mock()
        v.thumbnail_cache = Mock(thumbnail_size=QSize(160, 120), cache_dir=self.root)
        v._visible_image_items.return_value = []
        v.thumbnail_executor = Mock()
        v.analysis_executor.submit.return_value = Future()
        v.ignore_folder_structure_filter_checkbox = QCheckBox()
        v.similar_checkbox = QCheckBox()
        v.bright_checkbox = QCheckBox()
        v.brightness = QSpinBox()
        v.brightness.setRange(0, 255)
        v.brightness.setValue(160)
        v.raw_developed_filter_checkbox = QCheckBox()
        v.include_filter_statuses = v.exclude_filter_statuses = set()
        v.include_filter_tag_ids = v.exclude_filter_tag_ids = []
        v.images = [ImageFile(self.root / f"{i}.jpg", self.root) for i in range(4)]
        v._apply_tag_filters(False)
        v.file_list.setCurrentRow(1)
        v.file_list.selectAll()
        v.preview.reset_mock()
        v.bright_checkbox.setChecked(True)
        v._change_brightness(True)
        return v

    def test_selection_threshold_and_failed_decode(self):
        v = self.analysis_view()
        v.brightness.setValue(190)
        v._apply_brightness()
        self.assertEqual(v._selected_images(), v.images)
        self.assertEqual(v._current_image(), v.images[1])
        v.preview.set_image.assert_not_called()
        v.analysis_future.set_result({
            image.path: Sample(bytes(3072), level) if level else None
            for image, level in zip(v.images, (180, 190, 225, None))
        })
        v._collect_analysis()
        self.assertEqual(v._selected_images(), v.images[1:3])
        self.assertEqual(v._current_image(), v.images[1])
        v._show_image.assert_called_with(v.images[1])
        self.assertFalse(v.analysis_label.text())

    def test_disabled_during_analysis(self):
        v = self.analysis_view()
        old = v.analysis_future
        cancel = v.analysis_cancel
        v.bright_checkbox.setChecked(False)
        v._change_brightness(False)
        self.assertTrue(cancel.is_set())
        old.set_result({v.images[0].path: None})
        v._collect_analysis()
        self.assertFalse(v.samples)
        self.assertEqual(v._selected_images(), v.images)

    def test_folder_switch_ignores_old_results(self):
        v = self.analysis_view()
        old = v.analysis_future
        for name in (
            "thumbnail_priority_queue", "thumbnail_visible_paths", "thumbnail_scroll_idle_timer",
            "thumbnail_apply_timer", "thumbnail_decoded_images", "thumbnail_finished_paths",
            "thumbnail_failed_paths", "thumbnail_icon_cache", "thumbnail_ignored_futures",
        ):
            setattr(v, name, Mock())
        v.thumbnail_futures = {}
        v.thumbnail_queue = {}
        v.thumbnail_visible_priority_timer = Mock()
        v.raw_scan_cancel = Event()
        v.analysis_executor.submit.return_value = Future()
        v._image_paths_for_current_view.return_value = [self.jpeg]
        v._restore_or_clear_selected_image.return_value = True
        MainWindow.load_folder_images(v, self.root)
        self.assertTrue(v.raw_scan_cancel.is_set())
        old.set_result({self.raw: None})
        v.analysis_future.set_result({self.jpeg: Sample(bytes(3072), 190)})
        v._collect_analysis()
        self.assertEqual(list(v.samples), [self.jpeg])

    def test_worker_failure_and_retry(self):
        v = self.analysis_view()
        v.analysis_future.set_exception(RuntimeError("test"))
        with self.assertLogs(level="ERROR"):
            v._collect_analysis()
        self.assertIsNone(v.analysis_future)
        self.assertNotEqual(v.analysis_label.text(), v._tr("analyzing"))
        v.analysis_executor.submit.return_value = Future()
        v._start_analysis()
        v.analysis_future.cancel()
        v._collect_analysis()
        self.assertFalse(v.analysis_label.text())

    def test_scan_dialog_completes_and_cancels(self):
        widget = QWidget()
        widget._tr = self.view._tr
        with ThreadPoolExecutor(1) as pool:
            widget.thumbnail_executor = pool
            result = MainWindow._scan_raw(widget, self.images, Event())
            self.assertIn(self.raw, result)
            cancel = Event()
            with patch("src.main_window.raw_targets", side_effect=lambda *_: cancel.wait(2)):
                QTimer.singleShot(10, lambda: QApplication.activeModalWidget().reject())
                self.assertIsNone(MainWindow._scan_raw(widget, self.images, cancel))
                self.assertTrue(cancel.is_set())

    def test_similarity_filter_and_development(self):
        v = self.analysis_view()
        v.similar_checkbox.setChecked(True)
        a, b, c, d = v.images
        light = Sample(bytes([220]) * 3072, 220)
        dark = Sample(bytes(3072), 0)
        v.analysis_future.set_result({a.path: light, b.path: dark, c.path: light, d.path: None})
        v._collect_analysis()
        self.assertTrue(v.file_list.item(0).text().startswith("≈"))
        v.bright_checkbox.setChecked(False)
        v._change_brightness(False)
        self.assertFalse(v.file_list.item(0).text().startswith("≈"))
        v.thumbnail_icon_cache = {}
        v.analysis_executor.submit.return_value = Future()
        MainWindow._on_raw_developed(v, a.path)
        v.analysis_future.set_result({a.path: dark})
        v._collect_analysis()
        self.assertTrue(v.file_list.item(0).text().startswith("≈"))

    def test_permanent_delete_preserves_jpeg_and_tags(self):
        v = self.view
        v.tag_store = store = TagStore(self.root / "tags.db")
        self.addCleanup(store.close)
        tag = store.create_tag("keep", "#123456", None, {})
        store.set_image_tag_ids(self.jpeg, [tag.id])
        v._delete_image_file = MainWindow._delete_image_file.__get__(v)
        self.confirm()
        self.assertFalse(self.raw.exists())
        self.assertEqual(self.jpeg.read_bytes(), b"jpeg")
        self.assertEqual(store.image_tag_ids(self.jpeg), [tag.id])

    def test_no_switch_to_replacement_path(self):
        self.confirm(lambda: self.raw.rename(self.raw.with_suffix(".cr3")))
        self.view._delete_image_file.assert_not_called()

    def test_directory_link_is_not_followed(self):
        folder = self.root / "photos"
        folder.mkdir()
        jpeg = folder / self.jpeg.name
        jpeg.touch()
        (folder / "linked").symlink_to(self.root, target_is_directory=True)
        self.assertFalse(raw_targets([ImageFile(jpeg, folder)]))

    def test_io_failure_after_confirmation_is_local(self):
        folder = self.root / "independent"
        folder.mkdir()
        b = folder / "B.jpg"
        b.touch()
        raw = folder / "B.nef"
        raw.touch()
        self.images.append(ImageFile(b, folder))
        scan = os.scandir
        denied = Event()

        def fail(path):
            if denied.is_set() and Path(path) == folder:
                raise OSError("network unavailable")
            return scan(path)

        # Both JPEG search scopes include the failing directory.
        with patch("os.scandir", fail), self.assertLogs(level="ERROR"):
            self.confirm(denied.set)
        self.view._delete_image_file.assert_not_called()

    def test_comparison_chunk_boundary_and_missing(self):
        paths = [Path(str(i)) for i in range(258)]
        samples = dict.fromkeys(paths, None)
        samples[paths[255]] = samples[paths[256]] = Sample(bytes(3072), 0)
        self.assertEqual(similar_neighbors(paths, samples), set(paths[255:257]))
        samples[paths[257]] = samples[paths[256]]
        self.assertEqual(similar_neighbors(paths, samples), set(paths[255:]))

    def test_same_size_and_mtime_raw_replacement(self):
        previous = self.raw.stat()
        other = self.root / "replacement.tmp"
        other.write_bytes(b"new")
        os.utime(other, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        self.confirm(lambda: other.replace(self.raw))
        self.view._delete_image_file.assert_not_called()

    def test_stat_failure_during_recheck(self):
        original = Path.lstat
        failed = Event()

        def check(path):
            if failed.is_set() and path == self.raw:
                raise OSError("stat failed")
            return original(path)

        with patch.object(Path, "lstat", check), self.assertLogs(level="ERROR"):
            self.confirm(failed.set)
        self.view._delete_image_file.assert_not_called()

    def test_failed_scope_does_not_block_independent_folder(self):
        good = self.root / "good"
        bad = self.root / "bad"
        good.mkdir()
        bad.mkdir()
        images = []
        for folder in (good, bad):
            path = folder / "a.jpg"
            path.touch()
            path.with_suffix(".nef").touch()
            images.append(ImageFile(path, self.root))
        scan = os.scandir

        def limited(path):
            if Path(path) == bad:
                raise PermissionError(path)
            return scan(path)

        with patch("os.scandir", limited), self.assertLogs(level="ERROR"):
            self.assertEqual(list(raw_targets(images)), [good / "a.nef"])

    def batch(self, change, mode=FILE_DELETE_MODE_PERMANENT):
        other = self.root / "B.jpg"
        other.touch()
        other.with_suffix(".nef").touch()
        self.images.append(ImageFile(other, self.root))
        self.view.settings.file_delete_mode.return_value = mode
        deleted = []

        def delete(path, actual_mode):
            self.assertEqual(actual_mode, mode)
            if mode == FILE_DELETE_MODE_PERMANENT:
                path.unlink()
            else:
                path.rename(path.with_suffix(".trashed"))
            deleted.append(path)
            if len(deleted) == 1:
                remaining = other.with_suffix(".nef") if path == self.raw else self.raw
                change(remaining)

        self.view._delete_image_file.side_effect = delete
        self.confirm()
        return deleted

    def test_batch_new_candidate(self):
        deleted = self.batch(lambda raw: raw.with_suffix(".cr3").touch())
        self.assertEqual(len(deleted), 1)

    def test_batch_nested_candidate_restored_mtime(self):
        child = self.root / "sub"
        child.mkdir()
        def add(raw):
            before = child.stat()
            (child / raw.with_suffix(".arw").name).touch()
            os.utime(child, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(len(self.batch(add, FILE_DELETE_MODE_TRASH)), 1)

    def test_batch_raw_replaced(self):
        self.assertEqual(len(self.batch(lambda raw: raw.write_bytes(b"changed"))), 1)

    def test_batch_jpeg_removed(self):
        self.assertEqual(len(self.batch(lambda raw: raw.with_suffix(".jpg").unlink())), 1)

    def test_batch_normal(self):
        self.assertEqual(len(self.batch(lambda raw: None)), 2)

    def test_batch_normal_trash(self):
        self.assertEqual(len(self.batch(lambda raw: None, FILE_DELETE_MODE_TRASH)), 2)

    def connected_view(self):
        v = self.analysis_view()
        v.preview_window = Mock()
        v._show_image = Mock(wraps=MainWindow._show_image.__get__(v))
        v._refresh_current_image_tags.reset_mock()
        v.file_list.currentItemChanged.connect(MainWindow._on_current_file_changed.__get__(v))
        v.analysis_future.set_result({i.path: Sample(bytes(3072), 190) for i in v.images})
        v._collect_analysis()
        return v

    def test_connected_brightness_preview(self):
        v = self.connected_view()
        v._show_image.assert_called_once_with(v.images[1])
        v._show_info.assert_called_once()
        v._refresh_current_image_tags.assert_called_once()
        self.assertEqual(v._selected_images(), v.images)

    def test_connected_similarity_and_normal_navigation(self):
        v = self.connected_view()
        for enabled in (True, False):
            v._show_image.reset_mock()
            v.similar_checkbox.setChecked(enabled)
            if enabled:
                v.analysis_executor.submit.return_value = Future()
            MainWindow._change_analysis(v)
            if enabled:
                v._show_image.assert_not_called()
                v.analysis_future.set_result(v.samples.copy())
                v._collect_analysis()
            v._show_image.assert_called_once_with(v.images[1])
        v._show_image.reset_mock()
        v.file_list.setCurrentRow(2)
        v._show_image.assert_called_once_with(v.images[2])

    def test_connected_tag_fallback(self):
        v = self.connected_view()
        v._show_image.reset_mock()
        v.include_filter_tag_ids = ["keep"]
        v.tag_store.image_tag_ids.side_effect = lambda p: ["keep"] if p == v.images[2].path else []
        v._apply_tag_filters()
        v._show_image.assert_called_once_with(v.images[2])
        self.assertEqual(v._selected_images(), [v.images[2]])
        v.preview_window.set_image.assert_called_with(v.images[2].path)

    def test_connected_empty(self):
        v = self.connected_view()
        v.preview.reset_mock()
        v.preview_window.reset_mock()
        v.brightness.setValue(200)
        v._apply_brightness()
        v.preview.set_image.assert_called_once_with(None)
        v.preview_window.set_image.assert_called_once_with(None)
        self.assertIsNone(v._current_image())

    def test_batch_failure_isolated(self):
        for name in ("one", "two", "three"):
            folder = self.root / name
            folder.mkdir()
            path = folder / "photo.jpg"
            path.touch()
            path.with_suffix(".nef").touch()
            self.images.append(ImageFile(path, folder))
        # Use disjoint roots and deny the second after deleting the first.
        images = self.images[1:]
        approved = raw_targets(images)
        denied = images[1].folder
        deleted = []
        scan = os.scandir

        def limited(path):
            if deleted and Path(path) == denied:
                raise PermissionError(path)
            return scan(path)

        def remove(path):
            path.unlink()
            deleted.append(path)
            if len(deleted) == 1:
                before = denied.stat()
                (denied / "new").touch()
                # Simulate an actual directory stamp change deterministically.
                # A rapid touch can share the same filesystem timestamp as
                # the original scan, so it need not exercise the denied rescan.
                os.utime(denied, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))

        with patch("os.scandir", limited), self.assertLogs(level="ERROR"):
            RawBatch(approved, remove).run(images, Event())
        self.assertEqual(deleted, [images[i].path.with_suffix(".nef") for i in (0, 2)])

    def test_batch_cancel_during_removal(self):
        cancel = Event()
        second = self.root / "B.jpg"
        second.touch()
        second.with_suffix(".nef").touch()
        self.images.append(ImageFile(second, self.root))
        entered = Event()
        def remove(path):
            entered.set()
            cancel.wait(2)
            path.unlink()
        batch = RawBatch(raw_targets(self.images), remove)
        widget = QWidget()
        widget._tr = self.view._tr
        with ThreadPoolExecutor(1) as pool:
            widget.thumbnail_executor = pool
            def stop():
                if entered.is_set():
                    QApplication.activeModalWidget().reject()
                else:
                    QTimer.singleShot(10, stop)
            QTimer.singleShot(10, stop)
            MainWindow._scan_raw(widget, self.images, cancel, batch)
            self.assertTrue(cancel.is_set())
            self.assertEqual(batch.count, 1)

    def test_batch_expected_removal_avoids_recursive_rescan(self):
        from src import photo_culling
        with patch.object(photo_culling, "_scan_folder", wraps=photo_culling._scan_folder) as scan:
            self.assertEqual(len(self.batch(lambda _: None)), 2)
            self.assertEqual(scan.call_count, 2)

    def test_batch_transient_failure_does_not_reapprove(self):
        scan = os.scandir
        fail = Event()

        def once(folder):
            if fail.is_set():
                fail.clear()
                raise OSError("transient error")
            return scan(folder)

        with patch("os.scandir", once), self.assertLogs(level="ERROR"):
            self.assertEqual(len(self.batch(lambda _: fail.set())), 1)

    def test_connected_scroll_position(self):
        v = self.connected_view()
        v.file_list.resize(100, 34)
        v.file_list.doItemsLayout()
        scroll = v.file_list.verticalScrollBar()
        scroll.setValue(1)
        self.assertEqual(scroll.value(), 1)
        v._apply_tag_filters()
        self.assertEqual(scroll.value(), 1)
        self.assertEqual(v._selected_images(), v.images)
        self.assertEqual(v._current_image(), v.images[1])
