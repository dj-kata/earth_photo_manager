import os
import json
import subprocess
import sys
from ipaddress import IPv4Interface
import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from threading import Event
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from src import app_paths, thumbnail_cache
from src.mobile_server import Gallery
from src.mobile_dialog import LanCandidate, interfaces as enumerate_lan
from src.settings import AppSettings
from src.main_window import MainWindow


def candidate(nic="nic-a", ip="127.0.0.1/32", name="Wi-Fi", index=1):
    return LanCandidate(nic, name, IPv4Interface(ip), index)


class MobileDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=self.root))
        self.adapters = self.enterContext(patch("src.mobile_dialog.interfaces", return_value=[candidate()]))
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
        with socket.socket() as listener, patch("src.mobile_dialog.QMessageBox.warning") as warning, \
                patch.object(self.window.settings, "set_mobile_share_options") as save:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.dialog.port.setValue(listener.getsockname()[1])
            self.dialog.switch()
            warning.assert_called_once()
            self.assertEqual(warning.call_args.args[1], "共有を開始できません")
            save.assert_not_called()
            self.assertIsNone(self.dialog.server)
            self.assertTrue(self.indicator.isHidden())
            self.assertFalse(self.dialog.url.text())

    def test_indicator_lifecycle(self):
        self.dialog.show()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.dialog.port.setValue(sock.getsockname()[1])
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
        self.dialog.tags.setChecked(True)
        self.dialog.statuses.setChecked(True)
        self.dialog.switch()
        with patch("src.main_window.QFileDialog.getExistingDirectory", return_value=str(album)):
            self.window.add_root_folder()
        self.assertTrue(self.indicator.isHidden())
        self.assertTrue(self.dialog.tags.isChecked())
        self.assertTrue(self.dialog.statuses.isChecked())
        self.dialog.switch()
        self.window.folder_tree.setCurrentItem(self.window.folder_tree.topLevelItem(0))
        self.window.remove_selected_root()
        self.assertTrue(self.indicator.isHidden())
        self.assertTrue(self.dialog.tags.isChecked())
        self.assertTrue(self.dialog.statuses.isChecked())
        self.dialog.switch()
        self.window.close()
        self.assertIsNone(self.dialog.server)
        self.assertTrue(self.indicator.isHidden())

    def test_cache_switch_drains_stopped_sessions(self):
        album = self.root / "album"
        album.mkdir()
        self.window.roots = [album]
        for migrate in (True, False):
            with self.subTest(migrate=migrate), ThreadPoolExecutor(1) as client:
                self.check_transfer(album, migrate, client)

    def check_transfer(self, album, migrate, client):
        opener = build_opener(ProxyHandler({}))
        source = self.window.thumbnail_cache.cache_dir
        destination = self.root / f"new-{migrate}"
        photo = album / f"{migrate}.png"
        img = QImage(400, 300, QImage.Format.Format_RGB32)
        img.fill(0xff112233)
        self.assertTrue(img.save(str(photo)))
        started, release = Event(), Event()
        save = thumbnail_cache._save_atomic

        def blocked(*args):
            started.set()
            if not release.wait(10):
                raise TimeoutError
            return save(*args)

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.dialog.port.setValue(sock.getsockname()[1])
        self.dialog.tags.setChecked(True)
        self.dialog.statuses.setChecked(True)
        self.dialog.switch()
        server = self.dialog.server
        key = server.gallery.item(album, photo, False)["id"]
        submitted = []
        submit = server.pool.submit

        def track(*args):
            job = submit(*args)
            submitted.append(job)
            return job

        def drain(jobs, *args, **kwargs):
            if submitted and submitted[0] in jobs:
                release.set()
            return wait(jobs, *args, **kwargs)

        with patch.object(thumbnail_cache, "_save_atomic", blocked), \
                patch.object(server.pool, "submit", track), patch("src.main_window.wait", drain):
            try:
                future = client.submit(opener.open, server.url + "thumb/" + key, None, 12)
                self.assertTrue(started.wait(5))
                self.dialog.stop()
                self.dialog.switch()
                self.assertTrue(self.window._change_thumbnail_cache(destination, migrate))
                self.assertTrue(self.dialog.tags.isChecked())
                self.assertTrue(self.dialog.statuses.isChecked())
                self.assertIsNone(self.dialog.server)
                before = set(source.rglob("*.jpg"))
            finally:
                release.set()
            with self.assertRaises(HTTPError) as exc:
                future.result(5)
            self.assertEqual(exc.exception.code, 410)
            self.assertEqual(set(source.rglob("*.jpg")), before)
            if migrate:
                self.assertFalse(before)
                self.assertEqual(len(list(destination.rglob("*.jpg"))), 1)
            gallery = Gallery([album], destination, 1280)
            self.assertTrue(gallery.image(gallery.item(album, photo, False)["id"], True))

    def test_tree_excludes_previous_cache_and_nested_roots(self):
        from src.thumbnail_storage import CUSTOM_CACHE_FOLDER

        album = self.root.resolve() / "photos"
        ordinary = album / "ordinary" / CUSTOM_CACHE_FOLDER
        ordinary.mkdir(parents=True)
        old = album / CUSTOM_CACHE_FOLDER
        nested = old / "nested"
        nested.mkdir(parents=True)
        view = self.window
        view.roots = [old, nested, album]
        view.settings.set_root_folders(view.roots)
        view._refresh_folder_tree(select_path=album)
        self.assertTrue(view._change_thumbnail_cache(old, False))
        self.assertEqual(view.folder_tree.topLevelItemCount(), 1)
        self.assertTrue(view._change_thumbnail_cache(app_paths.thumbnail_dir(), False))
        reopened = MainWindow()
        try:
            self.assertEqual(reopened.folder_tree.topLevelItemCount(), 1)
            self.assertIsNone(reopened._select_folder_path(nested))
            self.assertIsNotNone(reopened._select_folder_path(ordinary))
        finally:
            reopened.close()
            reopened.thumbnail_executor.shutdown(wait=True)

    def free_port(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def request(self, url, path, body=None):
        opener = build_opener(ProxyHandler({}))
        request = Request(url + path, data=None if body is None else json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
        with opener.open(request, timeout=5) as response:
            return json.load(response)

    def check_permissions(self, dialog, tags, statuses):
        self.assertEqual(self.request(dialog.url.text(), "search/capabilities"),
                         {"tags": tags, "statuses": statuses})
        for key, allowed in [("untagged", tags), ("favorite", statuses)]:
            body = {"scope": "all", "conditions": {key: True if key == "untagged" else "yes"}}
            if allowed:
                job = self.request(dialog.url.text(), "search/start", body)["job"]
                self.assertTrue(job)
            else:
                with self.assertRaises(HTTPError) as err:
                    self.request(dialog.url.text(), "search/start", body)
                self.assertEqual(err.exception.code, 400)

    def test_permission_combinations_persist_across_stop_reopen_restart(self):
        self.assertFalse(self.dialog.tags.isChecked())
        self.assertFalse(self.dialog.statuses.isChecked())
        port = self.free_port()
        for tags, statuses in [(True, False), (False, True), (True, True), (False, False)]:
            with self.subTest(tags=tags, statuses=statuses):
                self.dialog.port.setValue(port)
                self.dialog.edge.setCurrentText("3840")
                self.dialog.tags.setChecked(tags)
                self.dialog.statuses.setChecked(statuses)
                self.dialog.switch()
                self.assertIsNotNone(self.dialog.server)
                self.assertEqual(self.dialog.server.server_port, port)
                self.check_permissions(self.dialog, tags, statuses)
                old_url = self.dialog.url.text()
                self.assertEqual(old_url, self.dialog.server.url)
                saved = AppSettings()._settings
                self.assertEqual({key for key in saved.allKeys() if key.startswith("mobile/")},
                                 {"mobile/port", "mobile/edge", "mobile/nic", "mobile/ipv4",
                                  "mobile/tags", "mobile/statuses"})
                self.assertNotIn(self.dialog.server.token, Path(saved.fileName()).read_text(encoding="utf-8"))
                self.assertFalse(self.dialog.qr.pixmap().isNull())
                for widget in (self.dialog.address, self.dialog.port, self.dialog.edge,
                               self.dialog.tags, self.dialog.statuses):
                    self.assertFalse(widget.isEnabled())
                self.dialog.switch()
                self.assertIsNone(self.dialog.server)
                self.assertFalse(self.dialog.url.text())
                self.assertTrue(self.dialog.qr.pixmap().isNull())
                self.assertEqual((self.dialog.tags.isChecked(), self.dialog.statuses.isChecked()), (tags, statuses))
                self.dialog.show()
                self.assertEqual((self.dialog.tags.isChecked(), self.dialog.statuses.isChecked()), (tags, statuses))
                self.dialog.close()
                reopened = MainWindow()
                try:
                    d = reopened.mobile_dialog
                    d.refresh()
                    self.assertIsNone(d.server)
                    self.assertFalse(d.url.text())
                    self.assertEqual(d.port.value(), port)
                    self.assertEqual(d.edge.currentText(), "3840")
                    self.assertEqual((d.tags.isChecked(), d.statuses.isChecked()), (tags, statuses))
                    d.switch()
                    self.assertIsNotNone(d.server)
                    self.assertNotEqual(d.url.text(), old_url)
                    self.check_permissions(d, tags, statuses)
                    with self.assertRaises(HTTPError) as err:
                        self.request(old_url, "search/capabilities")
                    self.assertEqual(err.exception.code, 404)
                    from src.mobile_dialog import qr_pixmap
                    self.assertEqual(d.qr.pixmap().toImage(), qr_pixmap(d.url.text()).toImage())
                    from PySide6.QtWidgets import QPushButton
                    next(b for b in d.findChildren(QPushButton) if b.text() == "URLをコピー").click()
                    self.assertEqual(self.app.clipboard().text(), d.url.text())
                finally:
                    reopened.close()
                    reopened.thumbnail_executor.shutdown(wait=True)

    def test_nic_preference_reorder_and_same_name(self):
        a = candidate("id-a", "192.168.1.3/24", "同じ名前", 1)
        b = candidate("id-b", "192.168.1.4/24", "同じ名前", 2)
        self.adapters.return_value = [b, a]
        self.window.settings.set_mobile_share_options(8080, "1280", a.nic, str(a.interface.ip), True, False)
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentData(), a)
        self.assertIn("同じ名前", self.dialog.address.currentText())
        self.assertIn("192.168.1.3/24", self.dialog.address.currentText())
        self.adapters.return_value = [a, b]
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentData(), a)
        self.assertEqual(self.dialog.port.value(), 8080)
        self.assertTrue(self.dialog.toggle.isEnabled())

    def test_nic_dhcp_and_multiple_ipv4(self):
        a = candidate("id-a", "192.168.1.5/25")
        other = candidate("id-a", "192.168.1.6/24")
        self.window.settings.set_mobile_share_options(8080, "1920", a.nic, "192.168.1.3", False, False)
        self.adapters.return_value = [a]
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentData(), a)
        self.adapters.return_value = [other, a]
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentIndex(), -1)
        self.assertFalse(self.dialog.toggle.isEnabled())
        self.dialog.address.setCurrentIndex(1)
        self.assertTrue(self.dialog.toggle.isEnabled())
        self.window.settings.set_mobile_share_options(8080, "1920", a.nic, str(a.interface.ip), False, False)
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentData(), a)

    def test_nic_disconnect_reconnect_and_same_ip_other_adapter(self):
        a = candidate("id-a", "192.168.1.3/24")
        b = candidate("id-b", "192.168.1.3/24", index=2)
        self.window.settings.set_mobile_share_options(8080, "1920", a.nic, str(a.interface.ip), False, False)
        self.adapters.return_value = [b]
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentIndex(), -1)
        self.assertFalse(self.dialog.toggle.isEnabled())
        self.assertIn("再選択", self.dialog.address_notice.text())
        self.adapters.return_value = []
        self.dialog.refresh()
        self.assertFalse(self.dialog.toggle.isEnabled())
        self.adapters.return_value = [a]
        self.dialog.show()
        self.assertEqual(self.dialog.address.currentData(), a)
        self.assertTrue(self.dialog.toggle.isEnabled())

    def test_ambiguous_nic_identifier_not_restored(self):
        a = candidate("duplicate", "192.168.1.3/24", index=1)
        b = candidate("duplicate", "192.168.1.4/24", index=2)
        self.adapters.return_value = [a, b]
        self.window.settings.set_mobile_share_options(8080, "1920", a.nic, str(a.interface.ip), False, False)
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentIndex(), -1)
        self.assertFalse(self.dialog.toggle.isEnabled())
        self.assertIn("曖昧", self.dialog.address_notice.text())

    def test_first_use_no_candidates_then_available(self):
        self.adapters.return_value = []
        self.dialog.refresh()
        self.assertFalse(self.dialog.toggle.isEnabled())
        self.adapters.return_value = [candidate()]
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentData(), candidate())
        self.assertTrue(self.dialog.toggle.isEnabled())

    def test_failure_and_close_without_start_preserve_successful_settings(self):
        port = self.free_port()
        self.dialog.port.setValue(port)
        self.dialog.edge.setCurrentText("1280")
        self.dialog.tags.setChecked(True)
        self.dialog.switch()
        self.assertIsNotNone(self.dialog.server)
        self.dialog.stop()
        with socket.socket() as listener, patch("src.mobile_dialog.QMessageBox.warning") as warning:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.dialog.port.setValue(listener.getsockname()[1])
            self.dialog.edge.setCurrentText("3840")
            self.dialog.tags.setChecked(False)
            self.dialog.statuses.setChecked(True)
            self.dialog.switch()
            warning.assert_called_once()
            self.assertIsNone(self.dialog.server)
            self.assertEqual(self.dialog.port.value(), listener.getsockname()[1])
        self.dialog.close()
        self.dialog.show()
        self.assertEqual(self.dialog.port.value(), port)
        self.assertEqual(self.dialog.edge.currentText(), "1280")
        self.assertEqual((self.dialog.tags.isChecked(), self.dialog.statuses.isChecked()), (True, False))
        self.dialog.port.setValue(self.free_port())
        self.dialog.tags.setChecked(False)
        self.dialog.close()
        self.dialog.show()
        self.assertEqual(self.dialog.port.value(), port)
        self.assertTrue(self.dialog.tags.isChecked())
        self.assertEqual(AppSettings().mobile_permissions(), (True, False))

    def test_disconnection_just_before_start_no_other_nic_fallback(self):
        self.window.settings.set_mobile_share_options(8080, "1920", "nic-a", "127.0.0.1", True, False)
        self.dialog.refresh()
        self.adapters.return_value = [candidate("nic-b", index=2)]
        with patch("src.mobile_dialog.MobileServer") as server, patch("src.mobile_dialog.QMessageBox.warning") as warning:
            self.dialog.switch()
            server.assert_not_called()
            warning.assert_called_once()
        self.assertIsNone(self.dialog.server)
        self.assertFalse(self.dialog.toggle.isEnabled())
        self.assertEqual(AppSettings().mobile_target(), ("nic-a", "127.0.0.1"))
        self.assertEqual(AppSettings().mobile_permissions(), (True, False))

    def test_actual_enumeration_identity_and_lan_filter(self):
        from PySide6.QtNetwork import QHostAddress, QNetworkAddressEntry, QNetworkInterface

        def entry(address, prefix):
            value = QNetworkAddressEntry()
            value.setIp(QHostAddress(address))
            value.setPrefixLength(prefix)
            return value

        def adapter(nic, up, index, entries):
            obj = Mock()
            obj.name.return_value = nic
            obj.humanReadableName.return_value = "同じ名前"
            obj.flags.return_value = QNetworkInterface.InterfaceFlag.IsUp if up else QNetworkInterface.InterfaceFlag(0)
            obj.index.return_value = index
            obj.addressEntries.return_value = entries
            return obj

        a = adapter("{GUID-A}", True, 7, [entry("192.168.0.2", 24), entry("8.8.8.8", 24),
                                           entry("::1", 128), entry("10.1.1.1", 0)])
        b = adapter("{GUID-B}", True, 8, [entry("10.0.0.2", 8)])
        down = adapter("{GUID-C}", False, 9, [entry("172.16.0.1", 16)])
        with patch.object(QNetworkInterface, "allInterfaces", return_value=[a, down, b]):
            self.assertEqual(list(enumerate_lan()), [
                candidate("{GUID-A}", "192.168.0.2/24", "同じ名前", 7),
                candidate("{GUID-B}", "10.0.0.2/8", "同じ名前", 8),
            ])

    def test_duplicate_ipv4_ownership_requires_selection_and_no_bind(self):
        a = candidate("id-a", "192.168.1.3/24")
        b = candidate("id-b", "192.168.1.3/24", index=2)
        self.window.settings.set_mobile_share_options(8080, "1920", a.nic, str(a.interface.ip), False, False)
        self.adapters.return_value = [a, b]
        self.dialog.refresh()
        self.assertEqual(self.dialog.address.currentIndex(), -1)
        self.assertFalse(self.dialog.toggle.isEnabled())
        self.dialog.address.setCurrentIndex(0)
        with patch("src.mobile_dialog.MobileServer") as server, patch("src.mobile_dialog.QMessageBox.warning") as warning:
            self.dialog.switch()
            server.assert_not_called()
            warning.assert_called_once()
        self.assertFalse(self.dialog.toggle.isEnabled())

    def disk_share_settings(self):
        # An independent process avoids QSettings' process-wide INI cache.
        code = """
import json, sys
from PySide6.QtCore import QSettings
s = QSettings(sys.argv[1], QSettings.Format.IniFormat)
keys = ("mobile/tags", "mobile/statuses", "mobile/nic", "mobile/ipv4",
        "mobile/port", "mobile/edge", "language", "thumbnail_size")
print(json.dumps({key: str(s.value(key)) for key in keys}))
"""
        path = self.window.settings.qsettings().fileName()
        return json.loads(subprocess.check_output([sys.executable, "-c", code, path], text=True, timeout=20))

    def start_saved_on(self):
        self.window.settings.set_language("ja")
        self.window.settings.set_thumbnail_size("large")
        port = self.free_port()
        self.dialog.port.setValue(port)
        self.dialog.edge.setCurrentText("1280")
        self.dialog.tags.setChecked(True)
        self.dialog.statuses.setChecked(True)
        with patch("src.mobile_dialog.QMessageBox.warning") as warning:
            self.dialog.switch()
            warning.assert_not_called()
        self.assertIsNotNone(self.dialog.server)
        self.assertEqual(self.disk_share_settings(), {
            "mobile/tags": "true", "mobile/statuses": "true",
            "mobile/nic": "nic-a", "mobile/ipv4": "127.0.0.1",
            "mobile/port": str(port), "mobile/edge": "1280",
            "language": "ja", "thumbnail_size": "large",
        })
        self.dialog.stop()
        return port

    def check_failed_share_active(self, port):
        self.assertIsNotNone(self.dialog.server)
        self.assertTrue(self.indicator.isVisible())
        self.assertEqual(self.dialog.server.server_port, port)
        self.assertEqual(self.dialog.port.value(), port)
        self.assertEqual(self.dialog.edge.currentText(), "3840")
        self.assertEqual(self.dialog.address.currentData(), candidate())
        self.assertEqual(self.dialog.url.text(), self.dialog.server.url)
        self.assertFalse(self.dialog.qr.pixmap().isNull())
        self.assertFalse(self.dialog.tags.isChecked())
        self.assertFalse(self.dialog.statuses.isChecked())
        self.assertFalse(self.dialog.tags.isEnabled())
        self.assertFalse(self.dialog.statuses.isEnabled())
        self.check_permissions(self.dialog, False, False)

    def check_failed_share_stopped(self):
        self.dialog.toggle.click()
        self.assertIsNone(self.dialog.server)
        self.assertTrue(self.indicator.isHidden())
        self.assertFalse(self.dialog.url.text())
        self.assertTrue(self.dialog.qr.pixmap().isNull())
        self.assertFalse(self.dialog.tags.isChecked())
        self.assertFalse(self.dialog.statuses.isChecked())
        self.dialog.show()
        self.assertFalse(self.dialog.tags.isChecked())
        self.assertFalse(self.dialog.statuses.isChecked())
        self.dialog.close()

    def test_save_access_error_warns_once_keeps_share_and_recovers(self):
        port = self.start_saved_on()
        self.dialog.tags.setChecked(False)
        self.dialog.statuses.setChecked(False)
        self.dialog.edge.setCurrentText("3840")

        def verify_warning(*args):
            # The warning must be issued AFTER the indicator, URL and QR are
            # updated, not while the dialog still looks stopped.
            self.assertEqual(args[1], "共有設定を保存できません")
            self.assertIn("以前の設定", args[2])
            self.check_failed_share_active(port)

        # Cross-platform deterministic injection of QSettings' status.
        # Actual read-only file failure is also tested on POSIX below.
        with patch.object(QSettings, "status", return_value=QSettings.Status.AccessError), \
                patch("src.mobile_dialog.QMessageBox.warning", side_effect=verify_warning) as warning:
            self.dialog.switch()
            warning.assert_called_once()
            self.check_failed_share_stopped()
            warning.assert_called_once()
        with patch("src.mobile_dialog.QMessageBox.warning") as warning:
            self.dialog.switch()
            warning.assert_not_called()
        self.check_failed_share_active(port)
        saved = self.disk_share_settings()
        self.assertEqual((saved["mobile/tags"], saved["mobile/statuses"]), ("false", "false"))
        self.assertEqual(saved["mobile/edge"], "3840")
        self.assertEqual((saved["language"], saved["thumbnail_size"]), ("ja", "large"))

    @unittest.skipUnless(os.name == "posix" and getattr(os, "geteuid", lambda: 0)() != 0,
                         "real chmod denial requires a non-root POSIX user; injected errors run on all OSes")
    def test_real_readonly_ini_failure_and_retry_independent_process(self):
        port = self.start_saved_on()
        path = Path(self.window.settings.qsettings().fileName())
        original_data = path.read_bytes()
        before = self.disk_share_settings()
        permissions = path.stat().st_mode & 0o777
        directory_permissions = path.parent.stat().st_mode & 0o777
        self.dialog.tags.setChecked(False)
        self.dialog.statuses.setChecked(False)
        self.dialog.edge.setCurrentText("3840")
        path.chmod(0o444)
        path.parent.chmod(0o555)
        try:
            with patch("src.mobile_dialog.QMessageBox.warning") as warning:
                self.dialog.switch()
                warning.assert_called_once()
                self.assertEqual(warning.call_args.args[1], "共有設定を保存できません")
                self.check_failed_share_active(port)
                self.assertEqual(path.read_bytes(), original_data)
                self.assertEqual(self.disk_share_settings(), before)
                self.check_failed_share_stopped()
                warning.assert_called_once()
                self.assertEqual(self.disk_share_settings(), before)
        finally:
            path.parent.chmod(directory_permissions)
            path.chmod(permissions)

        with patch("src.mobile_dialog.QMessageBox.warning") as warning:
            self.dialog.switch()
            warning.assert_not_called()
        self.check_failed_share_active(port)
        after = self.disk_share_settings()
        self.assertEqual(after, {**before, "mobile/tags": "false", "mobile/statuses": "false",
                                 "mobile/edge": "3840"})
