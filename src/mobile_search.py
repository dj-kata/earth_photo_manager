"""Bounded, session-local search. No image decoding or GUI connections."""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
from time import monotonic

from src.app_paths import is_internal
from src.models import IMAGE_EXTENSIONS
from src.thumbnail_storage import _is_link

# One scan/metadata worker, bounded snapshots and result generations.
MAX_FILES = 200_000
MAX_DIRS = 50_000
MAX_SNAPSHOTS = 3
MAX_JOBS = 8
MAX_JOB_ENTRIES = 400_000
MAX_TAG_ASSOCIATIONS = 2_000_000
MAX_CATALOG = 10_000
IDLE_SECONDS = 600
MAX_EXPIRED_IDS = 256
PAGE = 60
BATCH = 500
BROWSE_WORK_INTERVAL = .005
BROWSE_PAUSE = .01


class SearchCancelled(Exception):
    pass


class SearchExpired(ValueError):
    """A known result generation expired, not a bad token or stopped share."""


@dataclass(frozen=True)
class Conditions:
    include: frozenset = frozenset()
    exclude: frozenset = frozenset()
    logic: str = "and"
    untagged: bool = False
    favorite: str = "all"
    posted: str = "all"
    name: str = ""

    @classmethod
    def parse(cls, raw, tags, statuses):
        if not isinstance(raw, dict) or set(raw) - {"include", "exclude", "logic", "untagged", "favorite", "posted", "name"}:
            raise ValueError
        def ids(key):
            val = raw.get(key, [])
            if not isinstance(val, list) or len(val) > 100 or any(not isinstance(x, str) or not x or len(x) > 128 for x in val):
                raise ValueError
            return frozenset(val)
        inc, exc = ids("include"), ids("exclude")
        logic, untagged = raw.get("logic", "and"), raw.get("untagged", False)
        fav, posted = raw.get("favorite", "all"), raw.get("posted", "all")
        name = raw.get("name", "")
        if (logic not in ("and", "or") or type(untagged) is not bool
                or not isinstance(name, str) or len(name) > 512
                or fav not in ("all", "yes", "no") or posted not in ("all", "yes", "no")
                or inc & exc or untagged and inc
                or not tags and (inc or exc or untagged)
                or not statuses and (fav != "all" or posted != "all")):
            raise ValueError
        return cls(inc, exc, logic, untagged, fav, posted, name.casefold())

    def matches(self, name, tags, favorite=False, posted=False):
        return ((not self.name or self.name in name.casefold())
                and (not self.untagged or not tags)
                and (not self.include or (self.include <= tags if self.logic == "and" else bool(self.include & tags)))
                and not self.exclude & tags
                and (self.favorite == "all" or favorite == (self.favorite == "yes"))
                and (self.posted == "all" or posted == (self.posted == "yes")))


@dataclass
class Snapshot:
    entries: tuple
    incomplete: int
    folders: int


@dataclass
class Job:
    scope: tuple
    conditions: Conditions
    rescan: bool
    catalog_only: bool
    stop: threading.Event = field(default_factory=threading.Event)
    permissions: tuple = ()
    expired: bool = False
    status: str = "queued"
    stage: str = "scan"
    folders: int = 0
    photos: int = 0
    incomplete: int = 0
    matches: tuple = ()
    tags: tuple = ()
    touched: float = field(default_factory=monotonic)
    future: object = None
    browse_yield_at: float = 0.0


def color(value):
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else "#3b82f6"


class SearchManager:
    def __init__(self, gallery):
        self.gallery = gallery
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gallery-search")
        self.lock = threading.RLock()
        self.jobs = {}
        self.expired_ids = OrderedDict()
        self.snapshots = OrderedDict()
        self.closed = False
        # Counters for synthetic I/O benchmarks; never expose paths.
        self.scans = self.sql_reads = 0

    def capabilities(self):
        return dict(tags=self.gallery.tag_database is not None,
                    statuses=self.gallery.status_database is not None)

    def _scope(self, key, folder):
        if key == "all":
            return ("all",)
        if key not in ("current", "descendants") or not isinstance(folder, str):
            raise ValueError
        # The signed folder ID is validated without touching the HDD on an
        # HTTP worker. Live containment/link checks run on the search worker.
        root, directory, is_folder = self.gallery._decode(folder)
        if not is_folder or not directory.is_relative_to(root) or is_internal(directory, self.gallery.internal):
            raise ValueError
        return key, root, directory

    def start(self, raw):
        if not isinstance(raw, dict) or set(raw) - {"scope", "folder", "conditions", "rescan", "catalog"}:
            raise ValueError
        scope = self._scope(raw.get("scope"), raw.get("folder"))
        capabilities = self.capabilities()
        conditions = Conditions.parse(raw.get("conditions", {}), **capabilities)
        rescan, catalog = raw.get("rescan", False), raw.get("catalog", False)
        if type(rescan) is not bool or type(catalog) is not bool:
            raise ValueError
        job = Job(scope, conditions, rescan, catalog, permissions=tuple(capabilities.values()))
        with self.lock:
            if self.closed:
                raise ValueError
            self._prune()
            # Other clients' active or completed result generations are
            # independent. A full queue rejects the new request, not a peer.
            for key, prior in list(self.jobs.items()):
                if prior.stop.is_set() and prior.future.done():
                    del self.jobs[key]
            if len(self.jobs) >= MAX_JOBS:
                raise ValueError
            key = secrets.token_urlsafe(24)
            self.jobs[key] = job
            job.future = self.pool.submit(self._run, job)
        return {"job": key}

    def _prune(self):
        now = monotonic()
        for key, job in list(self.jobs.items()):
            if now - job.touched > IDLE_SECONDS:
                if not job.stop.is_set():
                    job.expired = True
                    self.expired_ids[key] = job.permissions
                    while len(self.expired_ids) > MAX_EXPIRED_IDS:
                        self.expired_ids.popitem(last=False)
                job.stop.set()
                job.matches = job.tags = ()
                if job.future.cancel() or job.future.done():
                    del self.jobs[key]

    def _get(self, key):
        with self.lock:
            if self.closed:
                raise ValueError
            self._prune()
            permissions = tuple(self.capabilities().values())
            job = self.jobs.get(key)
            if (key in self.expired_ids and self.expired_ids[key] == permissions
                    or job is not None and job.expired and job.permissions == permissions):
                raise SearchExpired
            if job is None or job.permissions != permissions:
                raise ValueError
            job.touched = monotonic()
            return job

    def poll(self, key):
        job = self._get(key)
        with self.lock:
            return dict(status=job.status, stage=job.stage, folders=job.folders, photos=job.photos,
                        incomplete=job.incomplete, count=len(job.matches) if job.status == "complete" else None,
                        tags=list(job.tags) if job.status == "complete" else [])

    def touch(self, key):
        job = self._get(key)
        with self.lock:
            if job.status != "complete" or job.catalog_only or job.stop.is_set():
                raise ValueError
        return {"ok": True}

    def cancel(self, key):
        job = self._get(key)
        with self.lock:
            job.stop.set()
            job.status = "cancelled"
            job.matches = job.tags = ()
            if job.future.cancel():
                return {"status": "cancelled"}
        return {"status": "cancelled"}

    def close(self):
        with self.lock:
            self.closed = True
            jobs = list(self.jobs.values())
            for job in jobs:
                job.stop.set()
            self.jobs.clear()
            self.expired_ids.clear()
            self.snapshots.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)
        return tuple(job.future for job in jobs)

    def page(self, key, cursor):
        job = self._get(key)
        with self.lock:
            if job.status != "complete" or job.catalog_only:
                raise ValueError
            entries = job.matches
        # Cursor is opaque and belongs to this exact generation.
        if cursor == "0":
            offset = 0
        else:
            prefix, sep, value = cursor.partition(".")
            if not sep or not secrets.compare_digest(prefix, key) or not value.isdecimal():
                raise ValueError
            offset = int(value)
            if offset <= 0 or offset % PAGE or offset >= len(entries):
                raise ValueError
        items = []
        photos = {}
        for root, path in entries[offset:offset + PAGE]:
            item = self.gallery.item(root, path, False)
            # Preserve the fixed index even if the file was removed; never substitute.
            try:
                self.gallery.lookup(item["id"])
                if not path.is_file():
                    raise ValueError
            except (OSError, ValueError, RuntimeError):
                item = dict(id=item["id"], name="閲覧できない写真", unavailable=True, folder=False)
            else:
                item["location"] = str(Path(root.name or f"Root {self.gallery.roots.index(root)+1}") / path.parent.relative_to(root))
                if self.gallery.tag_database is not None:
                    photos[str(path)] = item
            items.append(item)
        if photos:
            from src.mobile_server import add_tags
            add_tags(self.gallery.tag_database, photos)
        if self.closed or job.permissions != tuple(self.capabilities().values()):
            raise ValueError
        if job.expired:
            raise SearchExpired
        if job.stop.is_set():
            raise ValueError
        end = offset + len(items)
        previous = max(0, offset - PAGE)
        return dict(items=items, more=end < len(entries), next=f"{key}.{end}" if end < len(entries) else None,
                    previous=("0" if previous == 0 else f"{key}.{previous}") if offset else None,
                    count=len(entries), incomplete=job.incomplete)

    def locate(self, key, anchor):
        """Find an exact photo ID in a fresh generation without reading images."""
        job = self._get(key)
        with self.lock:
            if job.status != "complete" or job.catalog_only:
                raise ValueError
            entries = job.matches
        root, path, folder = self.gallery._decode(anchor)
        found = None
        if not folder:
            try:
                position = entries.index((root, path))
                self.gallery.lookup(anchor)
                if path.is_file():
                    found = position
            except (OSError, ValueError, RuntimeError):
                pass
        if self.closed or job.stop.is_set() or job.permissions != tuple(self.capabilities().values()):
            raise ValueError
        if found is None:
            return dict(found=False, cursor="0", index=0)
        offset = found // PAGE * PAGE
        return dict(found=True, cursor="0" if offset == 0 else f"{key}.{offset}", index=found-offset)

    def _check(self, job):
        if job.stop.is_set() or self.closed:
            raise SearchCancelled

    def _yield_to_browse(self, job):
        # Cancellation is independent of the fairness clock. One bounded
        # pause window per interval of useful work leaves browsing priority without
        # a fixed cost per directory/SQLite batch. Measure the next interval
        # from *after* the pause so scheduler delays cannot induce more waits.
        self._check(job)
        if monotonic() < job.browse_yield_at:
            return
        # Let a waiting browser complete I/O, but cap each pause window
        # at 50ms (one 10ms slice during the SQLite read transaction).
        # Check the real deadline too: if the OS descheduled us for longer
        # than planned, do not add another pause merely to reach the count.
        slices = 1 if job.stage == "filter" else 5
        deadline = monotonic() + slices * BROWSE_PAUSE
        for _ in range(slices):
            if not self.gallery.browse_busy() or monotonic() >= deadline:
                break
            if job.stop.wait(BROWSE_PAUSE):
                raise SearchCancelled
        job.browse_yield_at = monotonic() + BROWSE_WORK_INTERVAL
        self._check(job)

    def _scan(self, job):
        self.scans += 1
        entries = []
        seen = set()
        seen_dirs = set()
        roots = self.gallery.roots
        recursive = job.scope[0] != "current"
        starts = [(r, r) for r in roots] if job.scope[0] == "all" else [job.scope[1:]]
        for root, directory in starts:
            stack = [directory]
            while stack:
                self._yield_to_browse(job)
                directory = stack.pop()
                key = os.path.normcase(str(directory))
                if key in seen_dirs:
                    continue
                if len(seen_dirs) >= MAX_DIRS:
                    raise ValueError
                seen_dirs.add(key)
                try:
                    # Check containment and every ancestor once per directory,
                    # not a stat/resolve on every file on POSIX.
                    self.gallery.lookup(self.gallery.item(root, directory, True)["id"])
                    children = []
                    with os.scandir(directory) as listed:
                        for index, entry in enumerate(listed):
                            if index % 128 == 0:
                                self._yield_to_browse(job)
                            else:
                                self._check(job)
                            path = Path(entry.path)
                            if is_internal(path, self.gallery.internal):
                                continue
                            try:
                                if entry.is_symlink() or os.name == "nt" and _is_link(entry.stat(follow_symlinks=False)):
                                    continue
                                if entry.is_dir(follow_symlinks=False):
                                    if recursive:
                                        children.append(path)
                                elif path.suffix.lower() in IMAGE_EXTENSIONS and entry.is_file(follow_symlinks=False):
                                    ident = os.path.normcase(str(path))
                                    if ident not in seen:
                                        if len(entries) >= MAX_FILES:
                                            raise ValueError("search scope too large")
                                        seen.add(ident)
                                        entries.append((root, path))
                                        if len(entries) % 128 == 0:
                                            job.photos = len(entries)
                            except OSError:
                                job.incomplete += 1
                    stack.extend(sorted(children, key=lambda p: (p.name.casefold(), p.name), reverse=True))
                except OSError:
                    job.incomplete += 1
                except ValueError as err:
                    if str(err) == "search scope too large":
                        raise
                    job.incomplete += 1
                job.folders += 1
                job.photos = len(entries)
        order = {r:i for i,r in enumerate(roots)}
        entries.sort(key=lambda e: (order[e[0]], str(e[1].relative_to(e[0])).casefold(), str(e[1].relative_to(e[0]))))
        return Snapshot(tuple(entries), job.incomplete, job.folders)

    @staticmethod
    def _scopes_overlap(left, right):
        """Compare represented file sets, independent of the signed root ID."""
        if left[0] == "all" or right[0] == "all":
            return True
        a, b = left[2], right[2]
        return (a == b
                or left[0] == "descendants" and b.is_relative_to(a)
                or right[0] == "descendants" and a.is_relative_to(b))

    def _snapshot(self, job):
        if job.scope[0] != "all":
            root, directory = job.scope[1:]
            self._yield_to_browse(job)
            self.gallery.lookup(self.gallery.item(root, directory, True)["id"])
            if not directory.is_dir():
                raise ValueError
        with self.lock:
            snap = self.snapshots.get(job.scope)
            if snap is not None and not job.rescan:
                return snap
        # Do not publish here: a later metadata failure, cancellation or
        # result limit must leave the prior healthy cache intact.
        return self._scan(job)

    def _publish_snapshot(self, job, snap):
        """Called under self.lock only after a successful complete result."""
        if snap.incomplete:
            # The current result reports the incomplete scan, but it is not
            # a replacement for a healthy snapshot on any overlapping scope.
            return
        if job.rescan:
            for key in list(self.snapshots):
                if self._scopes_overlap(job.scope, key):
                    del self.snapshots[key]
        self.snapshots[job.scope] = snap
        self.snapshots.move_to_end(job.scope)
        while len(self.snapshots) > MAX_SNAPSHOTS or sum(len(s.entries) for s in self.snapshots.values()) > MAX_FILES:
            self.snapshots.popitem(last=False)

    def _metadata(self, job, entries):
        gallery = self.gallery
        tags, statuses, catalog = {}, {}, {}
        associations = 0
        # Same SQLite database, one worker-owned read transaction with bounded IN batches.
        database = gallery.tag_database or gallery.status_database
        if database is None:
            return tags, statuses, catalog
        with closing(sqlite3.connect(Path(database).as_uri()+"?mode=ro", uri=True, timeout=.15)) as db:
            db.execute("BEGIN")
            db.set_progress_handler(lambda: int(job.stop.is_set() or self.closed), 1000)
            for start in range(0, len(entries), BATCH):
                self._yield_to_browse(job)
                paths = [str(p) for _,p in entries[start:start+BATCH]]
                marks = ",".join("?" for _ in paths)
                if gallery.tag_database is not None:
                    self.sql_reads += 1
                    for path, tag, name, shade, disabled, category, category_name in db.execute(f"""
                        SELECT i.path,t.id,t.name,t.color,t.disabled,c.id,c.name
                        FROM image_tags i JOIN tags t ON t.id=i.tag_id
                        LEFT JOIN categories c ON c.id=t.category_id WHERE i.path IN ({marks})
                        """, paths):
                        associations += 1
                        if associations > MAX_TAG_ASSOCIATIONS:
                            raise ValueError
                        tags.setdefault(path,set()).add(tag)
                        if not disabled:
                            if tag not in catalog and len(catalog) >= MAX_CATALOG:
                                raise ValueError
                            catalog[tag] = dict(id=tag,name=name,color=color(shade),
                                                category=category,category_name=category_name)
                if gallery.status_database is not None:
                    self.sql_reads += 1
                    for path, favorite, posted in db.execute(f"SELECT path,favorite,posted FROM image_statuses WHERE path IN ({marks})",paths):
                        statuses[path] = bool(favorite), bool(posted)
        return tags, statuses, catalog

    def _run(self, job):
        try:
            self._check(job)
            job.status = "running"
            snap = self._snapshot(job)
            job.folders, job.photos, job.incomplete = snap.folders,len(snap.entries),snap.incomplete
            job.stage = "filter"
            tags, statuses, catalog = self._metadata(job, snap.entries)
            c = job.conditions
            # A formerly selected tag can disappear from this scope after
            # PC edits. Unknown/out-of-scope IDs match nothing (exclude is a
            # no-op), without consulting unrelated DB rows. A currently
            # attached disabled tag is not selectable, even via a raw API call.
            outside = (c.include | c.exclude) - catalog.keys()
            if outside and any(outside & attached for attached in tags.values()):
                raise ValueError
            matched = []
            if not job.catalog_only:
                for item in snap.entries:
                    self._check(job)
                    path = item[1]
                    if c.matches(path.name, tags.get(str(path), frozenset()), *statuses.get(str(path),(False,False))):
                        matched.append(item)
            with self.lock:
                self._check(job)
                if len(matched) + sum(len(j.matches) for j in self.jobs.values() if j is not job) > MAX_JOB_ENTRIES:
                    raise ValueError
                job.matches = tuple(matched)
                job.tags = tuple(sorted(catalog.values(),key=lambda t: ((t["category_name"] or "").casefold(),
                    t["category"] or "", t["name"].casefold(),t["id"])))
                self._publish_snapshot(job, snap)
                job.status = "complete"
        except SearchCancelled:
            job.status = "cancelled"
        except Exception:
            # No paths or private database fields in HTTP error/log output.
            if not job.stop.is_set():
                job.status = "failed"
            else:
                job.status = "cancelled"
