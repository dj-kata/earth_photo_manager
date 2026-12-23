from dataclasses import dataclass
from ipaddress import IPv4Interface

import segno
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox,
)

from src.mobile_server import Gallery, LAN, MobileServer
from src.settings import MOBILE_EDGES, MOBILE_PORT_MIN, MOBILE_PORT_MAX


@dataclass(frozen=True)
class LanCandidate:
    nic: str
    name: str
    interface: IPv4Interface
    system_index: int

    @property
    def label(self):
        return f"{self.name}（{self.interface}）"

    @property
    def key(self):
        # Runtime identity includes the index, but it is never persisted.
        return self.nic, self.system_index, self.interface


def interfaces():
    for adapter in QNetworkInterface.allInterfaces():
        if not adapter.flags() & QNetworkInterface.InterfaceFlag.IsUp:
            continue
        nic = adapter.name()
        name = adapter.humanReadableName() or nic
        for entry in adapter.addressEntries():
            ip = entry.ip().toIPv4Address()
            if ip and entry.prefixLength() > 0:
                interface = IPv4Interface((ip, entry.prefixLength()))
                if any(interface.ip in network for network in LAN):
                    yield LanCandidate(nic, name, interface, adapter.index())


def qr_pixmap(url):
    rows = list(segno.make_qr(url).matrix_iter(scale=4))
    image = QImage(len(rows), len(rows), QImage.Format.Format_Grayscale8)
    for y, row in enumerate(rows):
        image.scanLine(y)[:len(row)] = bytes(0 if bit else 255 for bit in row)
    return QPixmap.fromImage(image)


class MobileDialog(QDialog):
    sharing_changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.server = None
        self._draining = set()
        self.setWindowTitle("スマホで閲覧 / Mobile gallery")
        form = QFormLayout(self)
        form.addRow(QLabel("登録フォルダをすべて読み取り専用で共有します。\n"
                           "HTTP通信は暗号化されません。信頼できるLANでのみ使用し、\n"
                           "接続URLとQRコードは他の人に見せないでください。"))
        self.address = QComboBox()
        self.port = QSpinBox()
        self.port.setRange(MOBILE_PORT_MIN, MOBILE_PORT_MAX)
        self.edge = QComboBox()
        self.edge.addItems(list(MOBILE_EDGES))
        self.address.setPlaceholderText("接続先を選択してください")
        form.addRow("接続先", self.address)
        self.address_notice = QLabel()
        self.address_notice.setWordWrap(True)
        form.addRow(self.address_notice)
        form.addRow("ポート", self.port)
        form.addRow("拡大時の長辺 (px)", self.edge)
        self.tags = QCheckBox("写真のタグも表示")
        form.addRow(self.tags)
        form.addRow(QLabel("オンにすると、共有する写真に付けた人名などのタグ名と色も公開されます。"))
        self.statuses = QCheckBox("お気に入り・投稿状態の検索を許可")
        form.addRow(self.statuses)
        form.addRow(QLabel("最後に共有開始した許可設定は次回も保持します。開始前に確認してください。"))
        self.toggle = QPushButton()
        self.toggle.clicked.connect(self.switch)
        form.addRow(self.toggle)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        form.addRow(self.qr)
        self.url = QLineEdit()
        self.url.setReadOnly(True)
        copy = QPushButton("URLをコピー")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.url.text()))
        form.addRow(copy, self.url)
        form.addRow(QLabel("画面を閉じても共有は続きます。終了時は「共有を停止」を押してください。"))
        self.address.currentIndexChanged.connect(self._selection_changed)
        # Enumerate NICs only when the dialog is shown, as before.
        self._restore_options()
        self.toggle.setText("共有を開始")
        self.toggle.setEnabled(False)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def _selection_changed(self):
        if self.server is None:
            self.toggle.setEnabled(self.address.currentData() is not None)
            if self.address.currentData() is not None:
                self.address_notice.clear()

    def _populate_addresses(self, candidates, target, *, require_choice=False):
        # In particular, never restore by IP alone or by combo-box index.
        self.address.blockSignals(True)
        try:
            self.address.clear()
            for candidate in candidates:
                self.address.addItem(candidate.label, candidate)
            selected = -1
            notice = ""
            if not candidates:
                notice = "利用可能なLAN接続がありません"
            elif require_choice:
                notice = "接続先が変更されました。再選択してください。"
            elif target is None:
                selected = 0
            else:
                nic, ip = target
                matches = [(i, c) for i, c in enumerate(candidates) if nic and c.nic == nic]
                if not matches:
                    notice = "前回の接続先NICを利用できません。接続先を再選択してください。"
                elif len({c.system_index for _, c in matches}) != 1:
                    notice = "前回のNICの識別が曖昧です。接続先を再選択してください。"
                else:
                    exact = [i for i, c in matches if str(c.interface.ip) == ip]
                    if len(exact) == 1:
                        selected = exact[0]
                    elif not exact and len(matches) == 1:
                        selected = matches[0][0]
                    else:
                        notice = "前回のNICに複数のIPv4があります。接続先を再選択してください。"
            if selected >= 0 and sum(
                c.interface.ip == candidates[selected].interface.ip for c in candidates
            ) != 1:
                selected = -1
                notice = "複数のNICに同じIPv4が割り当てられています。接続先を確認してください。"
            self.address.setCurrentIndex(selected)
            self.address_notice.setText(notice)
        finally:
            self.address.blockSignals(False)

    def _restore_options(self):
        settings = self.parent().settings
        port, edge = settings.mobile_options()
        self.port.setValue(port)
        self.edge.setCurrentText(edge)
        tags, statuses = settings.mobile_permissions()
        self.tags.setChecked(tags)
        self.statuses.setChecked(statuses)

    def refresh(self):
        active = self.server is not None
        if not active:
            self._restore_options()
            self._populate_addresses(list(interfaces()), self.parent().settings.mobile_target())
        for widget in (self.address, self.port, self.edge, self.tags, self.statuses):
            widget.setEnabled(not active)
        self.toggle.setText("共有を停止" if active else "共有を開始")
        self.toggle.setEnabled(active or self.address.currentData() is not None)
        self.url.setText(self.server.url if active else "")
        self.qr.clear()
        if active:
            self.qr.setPixmap(qr_pixmap(self.server.url))
        elif not self.address.count():
            self.qr.setText("利用可能なLAN接続がありません")

    def switch(self):
        if self.server:
            self.stop()
            return
        parent = self.parent()
        selected = self.address.currentData()
        if selected is None:
            return
        candidates = list(interfaces())
        matches = [c for c in candidates if c.key == selected.key]
        # Binding is to an IPv4 address, so duplicate ownership cannot
        # guarantee that the selected NIC is the interface actually used.
        if len(matches) != 1 or sum(c.interface.ip == selected.interface.ip for c in candidates) != 1:
            self._populate_addresses(candidates, None, require_choice=True)
            self._selection_changed()
            QMessageBox.warning(self, "共有を開始できません", "接続先を確認できません。再選択してください。")
            return
        port = self.port.value()
        edge = self.edge.currentText()
        tags, statuses = self.tags.isChecked(), self.statuses.isChecked()
        database = parent.tag_store.database_path if tags else None
        status_db = parent.tag_store.database_path if statuses else None
        gallery = Gallery(parent.roots, parent.thumbnail_cache.cache_dir, int(edge),
                          tag_database=database, status_database=status_db)
        try:
            self.server = MobileServer(matches[0].interface, port, gallery)
        except OSError as exc:
            gallery.previews.close()
            gallery.search.close()
            QMessageBox.warning(self, "共有を開始できません", str(exc))
            return
        saved = parent.settings.set_mobile_share_options(
            port, edge, selected.nic, str(selected.interface.ip), tags, statuses,
        )
        self.sharing_changed.emit()
        self.refresh()
        if not saved:
            QMessageBox.warning(
                self, "共有設定を保存できません",
                "共有を開始しましたが、設定を保存できませんでした。\n"
                "次回起動時には以前の設定が使用される場合があります。\n"
                "共有開始前に接続先と公開設定を確認してください。",
            )

    def pending_requests(self):
        # Keep unfinished work from earlier sessions through stop/restart.
        self._draining = {job for job in self._draining if not job.done()}
        return tuple(self._draining)

    def stop(self):
        if self.server:
            self._draining.update(self.server.stop())
            self.pending_requests()
            self.server = None
            self.sharing_changed.emit()
            self.refresh()
