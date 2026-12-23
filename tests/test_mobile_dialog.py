import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from src import app_paths
from src.main_window import MainWindow


class MobileDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=self.root))
        self.enterContext(patch("src.mobile_dialog.interfaces", return_value=["127.0.0.1/32"]))
        self.window = MainWindow()
        self.window.show()
        self.dialog = self.window.mobile_dialog
        self.dialog.refresh()
        self.indicator = self.window.mobile_indicator
        self.assertTrue(self.indicator.isHidden())

    def tearDown(self):
        if self.window.isVisible():
            self.window.close()
        self.app.processEvents()

    def test_busy_port(self):
        with socket.socket() as listener, patch("src.mobile_dialog.QMessageBox.warning") as warning:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.dialog.port.setValue(listener.getsockname()[1])
            self.dialog.switch()
            warning.assert_called_once()
            self.assertIsNone(self.dialog.server)
            self.assertTrue(self.indicator.isHidden())
            self.assertFalse(self.dialog.url.text())

    def test_indicator_lifecycle(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.dialog.port.setValue(sock.getsockname()[1])
        self.dialog.show()
        self.dialog.switch()
        self.dialog.close()
        self.window.status.setText("temporary")
        for language, text in [("ja", "● スマホ共有中"), ("en", "● Mobile sharing active")]:
            self.window.language = language
            self.window._retranslate_ui()
            self.assertTrue(self.indicator.isVisible())
            self.assertEqual(self.indicator.text(), text)
            self.assertEqual(self.window.mobile_action.text(), text)

        def stop():
            self.dialog.toggle.click()
            self.dialog.accept()

        QTimer.singleShot(0, stop)
        self.indicator.click()
        self.assertTrue(self.indicator.isHidden())
        self.assertIsNone(self.dialog.server)
        album = self.root / "photos"
        album.mkdir()
        self.dialog.switch()
        with patch("src.main_window.QFileDialog.getExistingDirectory", return_value=str(album)):
            self.window.add_root_folder()
        self.assertTrue(self.indicator.isHidden())
        self.dialog.switch()
        self.window.folder_tree.setCurrentItem(self.window.folder_tree.topLevelItem(0))
        self.window.remove_selected_root()
        self.assertTrue(self.indicator.isHidden())
        self.dialog.switch()
        self.window.close()
        self.assertIsNone(self.dialog.server)
        self.assertTrue(self.indicator.isHidden())
