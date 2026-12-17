from concurrent.futures import CancelledError
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.thumbnail_cache import make_thumbnail_path
from src.thumbnail_storage import relocate_thumbnail_cache


class ThumbnailStorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.old = self.root / "old"
        self.new = self.root / "移行先"
        self.photo = self.root / "写真.jpg"
        self.photo.write_bytes(b"original")
        self.save = Mock()
        self.files = []
        for width in (160, 240, 320):
            path = make_thumbnail_path(
                self.old, self.photo, self.photo.stat(), width, width * 3 // 4
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(str(width).encode())
            self.files.append(path)

    def move(self, **options):
        return relocate_thumbnail_cache(
            self.old, self.new, migrate=True, save_location=self.save, **options
        )

    def target(self, path):
        return self.new / path.relative_to(self.old)

    def test_moves_all_sizes_after_persisting_and_skips_unrelated_files(self):
        extra = [
            self.old / "settings.ini",
            self.old / "earth_photo_manager.db",
            self.files[0].with_name("my-photo.jpg"),
            self.old / "ff" / "photo_ab0123456789abcd.jpg",
        ]
        for path in extra:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"unrelated")
        existing = self.target(self.files[0])
        existing.parent.mkdir(parents=True)
        existing.write_bytes(self.files[0].read_bytes())

        def check_pair(destination):
            self.assertEqual(destination, self.new)
            for path in self.files:
                self.assertEqual(path.read_bytes(), self.target(path).read_bytes())

        self.save.side_effect = check_pair
        self.assertEqual(self.move(), 0)
        self.save.assert_called_once_with(self.new)
        for path in self.files:
            self.assertFalse(path.exists())
            self.assertTrue(self.target(path).is_file())
        for path in extra:
            self.assertEqual(path.read_bytes(), b"unrelated")
            self.assertFalse(self.target(path).exists())
        self.assertEqual(self.photo.read_bytes(), b"original")

    def test_switch_without_moving_and_empty_source(self):
        relocate_thumbnail_cache(
            self.old, self.new, migrate=False, save_location=self.save
        )
        self.save.assert_called_once_with(self.new)
        self.assertTrue(all(path.exists() for path in self.files))
        self.assertEqual(list(self.new.iterdir()), [])
        self.old = self.root / "empty"
        self.assertEqual(self.move(), 0)

    def test_overlap_and_invalid_destination_leave_source_alone(self):
        for target in (self.old / "child", self.root):
            self.new = target
            with self.assertRaises(ValueError):
                self.move()
        self.new = self.photo
        with self.assertRaises(OSError):
            self.move()
        self.save.assert_not_called()
        self.assertTrue(all(path.exists() for path in self.files))

    def test_unrelated_link_and_linked_destination_are_not_followed(self):
        outside = self.root / "outside"
        outside.mkdir()
        shard = self.target(self.files[0]).parent
        shard.parent.mkdir()
        try:
            shard.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Creating symlinks is not available")
        with self.assertRaises(OSError):
            self.move()
        self.assertFalse(list(outside.iterdir()))
        self.save.assert_not_called()
        shard.unlink()
        alias = self.files[0].with_name("alias_" + self.files[0].name)
        alias.symlink_to(self.photo)
        self.assertEqual(self.move(), 0)
        self.assertTrue(alias.is_symlink())
        self.assertFalse(self.target(alias).exists())
        self.assertEqual(self.photo.read_bytes(), b"original")

    def test_conflict_does_not_overwrite_or_lose_preexisting_files(self):
        conflict = self.target(self.files[-1])
        conflict.parent.mkdir(parents=True)
        conflict.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.move()
        self.save.assert_not_called()
        self.assertEqual(conflict.read_bytes(), b"keep")
        self.assertEqual(list(self.new.rglob("*.jpg")), [conflict])
        self.assertTrue(all(path.exists() for path in self.files))

    def test_failed_copy_settings_failure_and_cancel_roll_back(self):
        existing = self.target(self.files[0])
        existing.parent.mkdir(parents=True)
        existing.write_bytes(self.files[0].read_bytes())
        with patch("src.thumbnail_storage.shutil.copyfileobj", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.move()
        self.save.assert_not_called()
        with self.assertRaises(CancelledError):
            self.move(cancelled=lambda: len(list(self.new.rglob("*.jpg"))) > 1)
        self.save.assert_not_called()
        self.save.side_effect = PermissionError("settings")
        with self.assertRaises(PermissionError):
            self.move()
        self.assertEqual(list(self.new.rglob("*.jpg")), [existing])
        self.assertTrue(all(path.exists() for path in self.files))

    def test_changed_copy_after_switch_does_not_delete_the_original(self):
        self.save.side_effect = lambda _: self.target(self.files[0]).write_bytes(b"changed")
        self.assertEqual(self.move(), 1)
        self.assertTrue(self.files[0].exists())
        self.assertFalse(self.files[1].exists())
