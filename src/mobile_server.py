"""Read-only, session-scoped photo sharing on one LAN interface."""
from __future__ import annotations

import base64
from bisect import bisect_right
import hmac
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

from src.app_paths import internal_directories, is_internal, resource_path
from src.models import IMAGE_EXTENSIONS
from src.settings import AppSettings, THUMBNAIL_SIZES
from src.thumbnail_cache import mobile_thumbnail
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
        self.internal = internal_directories(cache, AppSettings().thumbnail_cache_history())
        self.edge = edge
        self.secret = secrets.token_bytes(32)
        self.last_directory = None
        self.decode = threading.Semaphore(2)

    def item(self, root, path, folder):
        # Stateless IDs contain only the root index and relative components.
        # They remain usable after another client replaces last_directory.
        index = self.roots.index(root)
        payload = json.dumps([index, folder, *path.relative_to(root).parts],
                             ensure_ascii=False).encode("utf8", "surrogatepass")
        signature = hmac.digest(self.secret, payload, "sha256")
        key = base64.urlsafe_b64encode(signature + payload).decode("ascii")
        return dict(id=key, name=path.name or f"Root {index+1}", folder=folder)

    def _decode(self, key):
        raw = base64.b64decode(key, altchars=b"-_", validate=True)
        signature, payload = raw[:32], raw[32:]
        if not secrets.compare_digest(signature, hmac.digest(self.secret, payload, "sha256")):
            raise ValueError
        index, folder, *parts = json.loads(payload)
        root = self.roots[index]
        return root, root.joinpath(*parts), folder

    def lookup(self, key):
        root, path, _ = self._decode(key)
        # Only server-enumerated paths are accepted. Recheck after renames.
        current = root
        if _is_link(root.lstat()):
            raise ValueError
        for part in path.relative_to(root).parts:
            current /= part
            if _is_link(current.lstat()):
                raise ValueError
        resolved = path.resolve(strict=True)
        if is_internal(resolved, self.internal) or not resolved.is_relative_to(root.resolve(strict=True)):
            raise ValueError
        return root, path

    def _visible(self, path):
        try:
            return not _is_link(path.lstat()) and not is_internal(
                path.resolve(strict=True), self.internal
            )
        except (OSError, RuntimeError):
            return False

    @staticmethod
    def _order(entry):
        folder, path = entry
        return not folder, path.name.casefold(), path.name

    def listing(self, key, cursor):
        if key == "roots":
            if cursor not in (0, "0"):
                raise ValueError
            items = [self.item(p, p, True) for p in self.roots if self._visible(p)]
            return dict(items=items, more=False, next=None)

        root, directory = self.lookup(key)
        # A signed last item remains a valid boundary even if it was deleted.
        after = None
        if cursor not in (0, "0"):
            owner, previous, folder = self._decode(cursor)
            if owner != root or previous.parent != directory:
                raise ValueError
            after = self._order((folder, previous))
        snapshot = self.last_directory
        stamp = directory.stat().st_mtime_ns
        if not after or not snapshot or snapshot[:2] != (key, stamp):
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
            entries.sort(key=self._order)
            self.last_directory = (key, stamp, entries)
        else:
            entries = snapshot[2]
        position = bisect_right(entries, after, key=self._order) if after else 0
        items = []
        for i in range(position, len(entries)):
            folder, path = entries[i]
            if not self._visible(path):
                continue
            if len(items) == PAGE:
                return dict(items=items, more=True, next=items[-1]["id"])
            items.append(self.item(root, path, folder))
        return dict(items=items, more=False, next=None)

    def image(self, key, thumb):
        _, path = self.lookup(key)
        if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file():
            raise ValueError
        with self.decode:
            if thumb:
                cached = mobile_thumbnail(path, self.cache)
                if cached is not None:
                    return cached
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
                case ["list", key, cursor]:
                    data = json.dumps(gallery.listing(key, cursor)).encode()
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
    # POSIX permits rebinding after TIME_WAIT. Windows SO_REUSEADDR can
    # also steal an active listener, so retain exclusive default binding there.
    allow_reuse_address = os.name == "posix"

    def __init__(self, interface: IPv4Interface, port, gallery):
        self.interface = interface
        self.gallery = gallery
        self.token = secrets.token_urlsafe(32)
        self.stopped = False
        super().__init__((str(interface.ip), port), Handler)
        self.url = f"http://{interface.ip}:{self.server_port}/{self.token}/"
        self.pool = ThreadPoolExecutor(max_workers=6)
        self.slots = threading.BoundedSemaphore(12)
        self.jobs = set()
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
        self.jobs = {job for job in self.jobs if not job.done()}
        self.jobs.add(self.pool.submit(self._handle, request, client_address))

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
        return tuple(self.jobs)
