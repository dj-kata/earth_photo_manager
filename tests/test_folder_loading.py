from pathlib import Path
import unittest
from unittest.mock import Mock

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
