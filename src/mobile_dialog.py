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
from src.settings import MOBILE_PORT_MIN, MOBILE_PORT_MAX


def interfaces():
    for adapter in QNetworkInterface.allInterfaces():
        if not adapter.flags() & QNetworkInterface.InterfaceFlag.IsUp:
            continue
        for entry in adapter.addressEntries():
            ip = entry.ip().toIPv4Address()
            if ip and entry.prefixLength() > 0:
                interface = IPv4Interface((ip, entry.prefixLength()))
                if any(interface.ip in network for network in LAN):
                    yield interface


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
        self.edge.addItems(["1280", "1920", "3840"])
        port, edge = parent.settings.mobile_options()
        self.port.setValue(port)
        self.edge.setCurrentText(edge)
        form.addRow("接続先", self.address)
        form.addRow("ポート", self.port)
        form.addRow("拡大時の長辺 (px)", self.edge)
        self.tags = QCheckBox("写真のタグも表示")
        form.addRow(self.tags)
        form.addRow(QLabel("オンにすると、共有する写真に付けた人名などのタグ名と色も公開されます。"))
        self.statuses = QCheckBox("お気に入り・投稿状態の検索を許可")
        form.addRow(self.statuses)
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

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        active = self.server is not None
        if not active:
            self.address.clear()
            self.address.addItems([str(i) for i in interfaces()])
        for widget in (self.address, self.port, self.edge, self.tags, self.statuses):
            widget.setEnabled(not active)
        self.toggle.setText("共有を停止" if active else "共有を開始")
        self.toggle.setEnabled(active or self.address.count() > 0)
        self.url.setText(self.server.url if active else "")
        self.qr.clear()
        if active:
            self.qr.setPixmap(qr_pixmap(self.server.url))
        elif not self.address.count():
            self.qr.setText("利用可能なLAN接続がありません")

    def switch(self):
        if self.server:
            self.stop()
        else:
            parent = self.parent()
            port = self.port.value()
            edge = self.edge.currentText()
            database = parent.tag_store.database_path if self.tags.isChecked() else None
            status_db = parent.tag_store.database_path if self.statuses.isChecked() else None
            gallery = Gallery(parent.roots, parent.thumbnail_cache.cache_dir, int(edge),
                              tag_database=database, status_database=status_db)
            try:
                self.server = MobileServer(IPv4Interface(self.address.currentText()), port, gallery)
            except OSError as exc:
                QMessageBox.warning(self, "共有を開始できません", str(exc))
                return
            parent.settings.set_mobile_options(port, edge)
            self.sharing_changed.emit()
        self.refresh()

    def pending_requests(self):
        # Keep unfinished work from earlier sessions through stop/restart.
        self._draining = {job for job in self._draining if not job.done()}
        return tuple(self._draining)

    def stop(self):
        if self.server:
            self._draining.update(self.server.stop())
            self.pending_requests()
            self.server = None
            self.tags.setChecked(False)
            self.statuses.setChecked(False)
            self.sharing_changed.emit()
            self.qr.clear()
            self.url.clear()
