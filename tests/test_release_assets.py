from unittest import TestCase
from unittest.mock import patch

from src.update import LATEST_RELEASE_URL, check_for_updates


class WindowsReleaseAssetTest(TestCase):
    def check_release(self, assets):
        release = {"tag_name": "0.2.0", "assets": assets}
        with patch("src.update.read_current_version", return_value="0.1.0"), patch(
            "src.update._fetch_json", return_value=release
        ) as fetch:
            update = check_for_updates()
        fetch.assert_called_once_with(LATEST_RELEASE_URL)
        return update.asset_url if update else None

    def test_win64_takes_priority_even_when_legacy_is_listed_first(self):
        self.assertEqual(
            self.check_release([
                {"name": "earth_photo_manager.zip", "browser_download_url": "https://example.test/legacy"},
                {"name": "earth_photo_manager_win64.zip", "browser_download_url": "https://example.test/win64"},
            ]),
            "https://example.test/win64",
        )

    def test_falls_back_to_legacy_when_win64_has_no_download_url(self):
        self.assertEqual(
            self.check_release([
                {"name": "earth_photo_manager_win64.zip", "browser_download_url": ""},
                {"name": "earth_photo_manager.zip", "browser_download_url": "https://example.test/legacy"},
            ]),
            "https://example.test/legacy",
        )

    def test_ignores_other_platform_artifacts(self):
        self.assertIsNone(self.check_release([
            {"name": "earth_photo_manager-macos-arm64.tar.gz", "browser_download_url": "https://example.test/mac"},
            {"name": "earth_photo_manager-linux-x64.tar.gz", "browser_download_url": "https://example.test/linux"},
        ]))
