"""Read-only, session-scoped photo sharing on one LAN interface."""
from __future__ import annotations

import json
import os
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QImageReader

from src.app_paths import resource_path
from src.models import IMAGE_EXTENSIONS
from src.settings import THUMBNAIL_SIZES
from src.thumbnail_cache import make_thumbnail_path
from src.thumbnail_storage import _is_link

LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
PAGE = 60


def jpeg(path: Path, bounds: QSize) -> bytes:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isValid():
        raise ValueError
    if size.width() > bounds.width() or size.height() > bounds.height():
        reader.setScaledSize(size.scaled(bounds, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    data = QByteArray()
    output = QBuffer(data)
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    if image.isNull() or not image.save(output, "JPEG", 85):
        raise ValueError
    return bytes(data)


class Gallery:
    def __init__(self, roots, cache, edge):
        self.roots = tuple(roots)
        self.cache = cache
        self.edge = edge
        self.paths = {}
        self.ids = {}
        self.last_directory = None
        self.lock = threading.Lock()
        self.decode = threading.Semaphore(2)

    def item(self, root, path, folder):
        with self.lock:
            key = self.ids.get((root, path))
            if key is None:
                key = secrets.token_hex(12)
                self.ids[root, path] = key
                self.paths[key] = (root, path)
        return dict(id=key, name=path.name or path.anchor, folder=folder)

    def lookup(self, key):
        with self.lock:
            root, path = self.paths[key]
        # Only server-enumerated paths are accepted. Recheck after renames.
        current = root
        if _is_link(root.lstat()):
            raise ValueError
        for part in path.relative_to(root).parts:
            current /= part
            if _is_link(current.lstat()):
                raise ValueError
        if not path.resolve(strict=True).is_relative_to(root.resolve(strict=True)):
            raise ValueError
        return root, path

    def listing(self, key, offset):
        if key == "roots":
            items = [self.item(p, p, True) for p in self.roots]
            return dict(items=items, more=False)

        root, directory = self.lookup(key)
        # Keep one sorted snapshot so paging a large NAS folder is inexpensive.
        snapshot = self.last_directory
        if not offset or not snapshot or snapshot[0] != key:
            entries = []
            with os.scandir(directory) as children:
                for entry in children:
                    try:
                        if entry.is_symlink():
                            continue
                        folder = entry.is_dir(follow_symlinks=False)
                        path = Path(entry.path)
                        if not folder and (
                            path.suffix.lower() not in IMAGE_EXTENSIONS
                            or not entry.is_file(follow_symlinks=False)
                        ):
                            continue
                        if os.name == "nt" and _is_link(entry.stat(follow_symlinks=False)):
                            continue
                        entries.append((folder, path))
                    except OSError:
                        continue
            entries.sort(key=lambda pair: (not pair[0], pair[1].name.casefold()))
            self.last_directory = (key, entries)
        else:
            entries = snapshot[1]
        items = [self.item(root, p, d) for d, p in entries[offset:offset + PAGE]]
        return dict(items=items, more=offset + PAGE < len(entries))

    def image(self, key, thumb):
        _, path = self.lookup(key)
        if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file():
            raise ValueError
        with self.decode:
            if thumb:
                info = path.stat()
                for size in reversed(THUMBNAIL_SIZES.values()):
                    cached = make_thumbnail_path(self.cache, path, info, *size)
                    if cached.is_file() and cached.resolve().is_relative_to(self.cache.resolve()):
                        try:
                            return jpeg(cached, QSize(*size))
                        except ValueError:
                            continue
                return jpeg(path, QSize(320, 240))
            return jpeg(path, QSize(self.edge, self.edge))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log the session URL.

    def do_GET(self):
        server = self.server
        parts = self.path.split("/")
        if len(parts) < 3 or not secrets.compare_digest(parts[1].encode(), server.token.encode()):
            self.send_error(404)
            return
        gallery = server.gallery
        try:
            match parts[2:]:
                case [""]:
                    data = resource_path("mobile.html").read_bytes()
                    mime = "text/html; charset=utf-8"
                case ["list", key, offset] if offset.isdecimal():
                    data = json.dumps(gallery.listing(key, int(offset))).encode()
                    mime = "application/json"
                case ["thumb" | "preview" as kind, key]:
                    data = gallery.image(key, kind == "thumb")
                    mime = "image/jpeg"
                case _:
                    raise ValueError
        except (OSError, KeyError, ValueError, RuntimeError):
            self.send_error(404)
            return
        if gallery is not server.gallery or server.stopped:
            self.send_error(410)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=120" if mime == "image/jpeg" else "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)


class MobileServer(HTTPServer):
    allow_reuse_address = False

    def __init__(self, interface: IPv4Interface, port, gallery):
        self.interface = interface
        self.gallery = gallery
        self.token = secrets.token_urlsafe(32)
        self.stopped = False
        super().__init__((str(interface.ip), port), Handler)
        self.url = f"http://{interface.ip}:{self.server_port}/{self.token}/"
        self.pool = ThreadPoolExecutor(max_workers=6)
        self.slots = threading.BoundedSemaphore(12)
        threading.Thread(target=self.serve_forever, args=(0.1,), daemon=True).start()

    def verify_request(self, request, client_address):
        peer = IPv4Address(client_address[0])
        return peer in self.interface.network and (
            peer.is_loopback or any(peer in network for network in LAN)
        )

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(10)
        self.pool.submit(self._handle, request, client_address)

    def _handle(self, request, address):
        try:
            if not self.stopped:
                self.finish_request(request, address)
        finally:
            self.shutdown_request(request)
            self.slots.release()

    def stop(self):
        self.stopped = True
        self.shutdown()
        self.server_close()
        self.pool.shutdown(wait=False)
