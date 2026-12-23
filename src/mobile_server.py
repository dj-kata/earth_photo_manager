"""Read-only, session-scoped photo sharing on one LAN interface."""
from __future__ import annotations

import base64
from bisect import bisect_right
import hmac
import json
import os
import re
import secrets
import select
import socket
import sqlite3
import threading
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QImageReader

from src.app_paths import internal_directories, is_internal, resource_path
from src.models import IMAGE_EXTENSIONS
from src.mobile_search import SearchExpired, SearchManager
from src.settings import AppSettings
from src.thumbnail_cache import mobile_thumbnail
from src.thumbnail_storage import _is_link

LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
PAGE = 60


_request = threading.local()


def elapsed(name, since):
    if hasattr(_request, "timings"):
        _request.timings[name] = (monotonic() - since) * 1000


def jpeg(path: Path, bounds: QSize) -> bytes:
    start = monotonic()
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isValid():
        raise ValueError
    if size.width() > bounds.width() or size.height() > bounds.height():
        reader.setScaledSize(size.scaled(bounds, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    elapsed("resize", start)
    start = monotonic()
    data = QByteArray()
    output = QBuffer(data)
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    if image.isNull() or not image.save(output, "JPEG", 85):
        raise ValueError
    elapsed("encode", start)
    return bytes(data)


class PreviewCache:
    """One session, bounded JPEG bytes, one producer per source revision."""

    def __init__(self, limit=32 * 1024 * 1024):
        self.limit = limit
        self.size = 0
        self.entries = OrderedDict()
        self.pending = {}
        self.lock = threading.Lock()
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            self.entries.clear()
            self.size = 0

    def get(self, key, render):
        with self.lock:
            if self.closed:
                raise ValueError
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
            future = self.pending.get(key)
            producer = future is None
            if producer:
                future = self.pending[key] = Future()
        if not producer:
            return future.result()
        try:
            data = render()
            with self.lock:
                if not self.closed and len(data) <= self.limit:
                    while self.size + len(data) > self.limit:
                        self.size -= len(self.entries.popitem(last=False)[1])
                    self.entries[key] = data
                    self.size += len(data)
            future.set_result(data)
            return data
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self.lock:
                del self.pending[key]


def add_tags(database, photos):
    """Query only the visible page, on the requesting worker's connection."""
    if not photos:
        return
    params = ",".join("?" for _ in photos)
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
            rows = db.execute(f"""
                SELECT i.path, t.name, t.color, t.id, t.disabled, c.id, c.name
                FROM image_tags i JOIN tags t ON t.id = i.tag_id
                LEFT JOIN categories c ON c.id=t.category_id
                WHERE i.path IN ({params}) ORDER BY i.path, i.position
            """, tuple(photos)).fetchall()
    except (sqlite3.Error, OSError, ValueError):
        return
    for path, name, color, tag_id, disabled, category, category_name in rows:
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#3b82f6"
        photos[path].setdefault("tags", []).append(dict(name=name, color=color, id=tag_id, disabled=bool(disabled),
                                                      category=category, category_name=category_name))


class Gallery:
    def __init__(self, roots, cache, edge, *, tag_database=None, status_database=None):
        self.roots = tuple(roots)
        self.cache = cache
        self.internal = internal_directories(cache, AppSettings().thumbnail_cache_history())
        self.edge = edge
        self.tag_database = tag_database
        self.status_database = status_database
        self.search = SearchManager(self)
        self.previews = PreviewCache()
        # Keep thumbnail workers independent. Prefetch can occupy only one preview slot.
        self.preview_slots = threading.Semaphore(2)
        self.prefetch_slot = threading.Semaphore(1)
        self.secret = secrets.token_bytes(32)
        self.last_directory = None
        self.decode = threading.Semaphore(2)
        self._browse_lock = threading.Lock()
        self._browsers = 0

    @contextmanager
    def browsing(self):
        with self._browse_lock:
            self._browsers += 1
        try:
            yield
        finally:
            with self._browse_lock:
                self._browsers -= 1

    def browse_busy(self):
        with self._browse_lock:
            return self._browsers > 0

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
        photos = {}
        more = False
        for i in range(position, len(entries)):
            folder, path = entries[i]
            if not self._visible(path):
                continue
            if len(items) == PAGE:
                more = True
                break
            item = self.item(root, path, folder)
            items.append(item)
            if not folder and self.tag_database is not None:
                photos[str(path)] = item
        if photos:
            add_tags(self.tag_database, photos)
        return dict(items=items, more=more, next=items[-1]["id"] if more else None)

    def image(self, key, thumb, *, prefetch=False, headers=None, connection=None):
        _, path = self.lookup(key)
        if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file():
            raise ValueError
        start = monotonic()
        if thumb:
            with self.decode:
                elapsed("slot", start)
                cached = mobile_thumbnail(path, self.cache)
                return cached or jpeg(path, QSize(320, 240))

        edge = self.edge
        info = path.stat()
        revision = (path, edge, info.st_dev, info.st_ino, info.st_size,
                    info.st_mtime_ns, info.st_ctime_ns)

        if headers is not None:
            digest = hmac.digest(self.secret, repr(revision).encode(), "sha256").hex()
            _request.etag = f'"{digest}"'
            if headers.get("If-None-Match") == _request.etag:
                return None

        def render():
            with self.preview_slots:
                elapsed("slot", start)
                return jpeg(path, QSize(edge, edge))

        # A queued request may have been aborted during a fast swipe.
        if connection and select.select([connection], [], [], 0)[0]:
            if not connection.recv(1, socket.MSG_PEEK):
                raise ValueError
        if prefetch:
            with self.prefetch_slot:
                return self.previews.get(revision, render)
        return self.previews.get(revision, render)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log the session URL.

    def do_POST(self):
        server = self.server
        parts = self.path.split("/")
        if len(parts) < 3 or not secrets.compare_digest(parts[1].encode(), server.token.encode()):
            self.send_error(404)
            return
        gallery = server.gallery
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 16384:
                raise ValueError
            match parts[2:]:
                case ["search", "start"]:
                    if self.headers.get_content_type() != "application/json":
                        raise ValueError
                    data = gallery.search.start(json.loads(self.rfile.read(size)))
                case ["search", key, "cancel"]:
                    if size:
                        raise ValueError
                    data = gallery.search.cancel(key)
                case _:
                    raise ValueError
        except (OSError, KeyError, ValueError, RuntimeError, TypeError):
            self.send_error(400)
            return
        if server.stopped:
            self.send_error(410)
            return
        payload = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        server = self.server
        elapsed("http", _request.accepted)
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
                    with gallery.browsing():
                        data = json.dumps(gallery.listing(key, cursor)).encode()
                    mime = "application/json"
                case ["search", "capabilities"]:
                    data = json.dumps(gallery.search.capabilities()).encode()
                    mime = "application/json"
                case ["search", key, "status"]:
                    data = json.dumps(gallery.search.poll(key)).encode()
                    mime = "application/json"
                case ["search", key, "touch"]:
                    data = json.dumps(gallery.search.touch(key)).encode()
                    mime = "application/json"
                case ["search", key, "page", cursor]:
                    data = json.dumps(gallery.search.page(key, cursor)).encode()
                    mime = "application/json"
                case ["search", key, "locate", anchor]:
                    data = json.dumps(gallery.search.locate(key, anchor)).encode()
                    mime = "application/json"
                case ["thumb" | "preview" as kind, key]:
                    with gallery.browsing():
                        data = gallery.image(
                            key, kind == "thumb", headers=self.headers, connection=self.connection,
                            prefetch=self.headers.get("X-Prefetch") == "1",
                        )
                    mime = "image/jpeg"
                case _:
                    raise ValueError
        except SearchExpired:
            # The ordinary stopped-share 410 and wrong-token 404 must not
            # be interpreted as an instruction to restart a search.
            if server.stopped:
                self.send_error(410)
                return
            payload = b'{"error":"search_expired"}'
            self.send_response(410)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(payload)
            return
        except (OSError, KeyError, ValueError, RuntimeError):
            self.send_error(404)
            return
        if gallery is not server.gallery or server.stopped:
            self.send_error(410)
            return
        if data is None:
            self.send_response(304)
            self.send_header("ETag", _request.etag)
            self.end_headers()
            return
        self.send_response(200)
        if parts[2] == "preview":
            self.send_header("ETag", _request.etag)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Server-Timing", ", ".join(
            f"{name};dur={ms:.2f}" for name, ms in _request.timings.items()
        ))
        self.send_header("Cache-Control", "private, max-age=120" if parts[2] == "thumb" else "no-store")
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
        self.pool = ThreadPoolExecutor(max_workers=12)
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
        self.jobs.add(self.pool.submit(self._handle, request, client_address, monotonic()))

    def _handle(self, request, address, accepted):
        _request.accepted = accepted
        _request.timings = {}
        try:
            if not self.stopped:
                self.finish_request(request, address)
        finally:
            self.shutdown_request(request)
            self.slots.release()

    def stop(self):
        self.stopped = True
        self.gallery.previews.close()
        search_jobs = self.gallery.search.close()
        self.shutdown()
        self.server_close()
        self.pool.shutdown(wait=False)
        return tuple(self.jobs) + search_jobs
