"""Opt-in JSONL diagnostics. One record per analysis or in-memory filter pass."""
from __future__ import annotations

from collections import Counter
from contextvars import ContextVar
from datetime import datetime
from functools import wraps
import json
import logging
import os
from pathlib import Path
from time import perf_counter

from src.app_paths import data_dir


class Profile:
    def __init__(self, total: int, memory: int):
        self.start = perf_counter()
        self.counts = Counter(total=total, memory_hits=memory, persistent_hits=0,
                              thumbnail_hits=0, original_decodes=0, failures=0)
        self.seconds = Counter(dict.fromkeys((
            "executor_wait", "stat", "cache_lookup", "cache_write", "thumbnail_lookup",
            "thumbnail_read", "original_decode", "thumbnail_generation", "resize",
            "brightness", "similarity", "list_rebuild", "preview", "raw_search",
        ), 0.0))

    def write(self):
        self.seconds["total"] = perf_counter() - self.start
        event = {
            "timestamp": datetime.now().isoformat(timespec="milliseconds"),
            "counts": dict(self.counts),
            "ms": {k: round(v * 1000, 3) for k, v in self.seconds.items()},
        }
        try:
            filename = os.environ.get("EPM_ANALYSIS_PROFILE_LOG")
            path = Path(filename) if filename else data_dir() / "analysis_profile.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as out:
                print(json.dumps(event), file=out)
        except OSError:
            logging.warning("Could not write analysis profile", exc_info=True)


current: ContextVar[Profile | None] = ContextVar("analysis_profile", default=None)


def start_profile(total, memory):
    if os.environ.get("EPM_ANALYSIS_PROFILE", "").lower() in ("1", "true", "yes", "on"):
        return Profile(total, memory)
    return None


def timed(name):
    def decorate(fn):
        @wraps(fn)
        def measured(*args, **kwargs):
            profile = current.get()
            if profile is None:
                return fn(*args, **kwargs)
            start = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                profile.seconds[name] += perf_counter() - start
        return measured
    return decorate


@timed("original_decode")
def read_original(reader):
    profile = current.get()
    if profile:
        profile.counts["original_decodes"] += 1
    return reader.read()


def profile_filter(fn):
    @wraps(fn)
    def apply(window, *args, **kwargs):
        profile = getattr(window, "analysis_profile", None)
        if profile is None and (window.similar_checkbox.isChecked() or window.bright_checkbox.isChecked()):
            profile = start_profile(len(window.images), len(window.samples))
        if profile is None:
            return fn(window, *args, **kwargs)
        token = current.set(profile)
        try:
            return fn(window, *args, **kwargs)
        finally:
            current.reset(token)
            if window.analysis_future is None:
                window.analysis_profile = None
                profile.write()
    return apply
