from collections import deque
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.main_window import MainWindow
from src.models import ImageFile
from src.tag_store import Tag


class FolderLoadingTests(unittest.TestCase):
    def test_repeated_tags_expand_once_and_keep_related_candidates(self):
        view = Mock(spec=MainWindow)
        view._effective_related_tag_source_category_ids.return_value = {"place"}
        source = Tag("a", "Tokyo", "#000000", "place")
        related = Tag("b", "Station", "#000000", "subject", {"place": "a"})
        view.tag_store = store = Mock()
        store.tags = [source, related]
        store.image_tag_ids.return_value = ["a"]
        store.tag_by_id.return_value = source
        store.connected_tag_ids_for.return_value = ["b"]
        view._tag_sort_key = lambda tag: tag.id
        view._tag_matches_folder_related_tags = (
            MainWindow._tag_matches_folder_related_tags.__get__(view)
        )
        images = [ImageFile(Path(f"{i}.jpg"), Path(".")) for i in range(100)]
        self.assertEqual(
            MainWindow._related_tag_candidates_for_images(view, images),
            [source, related],
        )
        store.connected_tag_ids_for.assert_called_once_with(source)

    @patch("src.main_window.perf_counter", side_effect=[0, 1, 2])
    def test_cached_queue_yields_then_resumes_in_order(self, clock):
        view = Mock(spec=MainWindow)
        paths = [Path("a.jpg"), Path("b.jpg")]
        view.thumbnail_queue = deque(paths)
        view.thumbnail_queued_paths = set(map(str, paths))
        view.thumbnail_futures = {}
        view.thumbnail_scan_timer = Mock()
        view._known_thumbnail_path_for.return_value = "cached.jpg"
        MainWindow._start_next_thumbnail_job(view)
        self.assertEqual(list(view.thumbnail_queue), paths[1:])
        self.assertEqual(view.thumbnail_queued_paths, {"b.jpg"})
        view.thumbnail_scan_timer.start.assert_called_once()
        MainWindow._start_next_thumbnail_job(view)
        self.assertFalse(view.thumbnail_queue)
        self.assertFalse(view.thumbnail_queued_paths)
        view.thumbnail_scan_timer.start.assert_called_once()
