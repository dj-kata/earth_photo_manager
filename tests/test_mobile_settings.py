import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import app_paths
from src.settings import AppSettings


class MobileSettingsTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=root))
        self.settings = AppSettings()

    def test_new_mobile_defaults(self):
        self.assertEqual(self.settings.mobile_options(), (48327, "1920"))

    def test_legacy_and_custom_ports(self):
        for port in (8080, 12345, 1024, 65535):
            for edge in ("1280", "1920", "3840"):
                with self.subTest(port=port, edge=edge):
                    self.settings.set_mobile_options(port, edge)
                    self.settings._settings.sync()
                    self.assertEqual(AppSettings().mobile_options(), (port, edge))

    def test_invalid_mobile_ports_do_not_clamp(self):
        for value in ("", "abc", "1.5", "1e4", 1023, 65536, -1, True, ["8080"], 1.5):
            with self.subTest(value=value):
                self.settings._settings.setValue("mobile/port", value)
                self.settings._settings.sync()
                self.assertEqual(AppSettings().mobile_options()[0], 48327)
