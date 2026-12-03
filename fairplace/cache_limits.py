"""Bound JSON caches by bytes, evicting files by last successful use.

File modification times track recency; freshness remains in the JSON payload.
Only direct JSON files in the specified cache directory are managed.
"""
import os
import random
from pathlib import Path
import threading
import uuid

ROAD_CACHE_BYTES = 1_000_000_000
PREPARED_CACHE_BYTES = 256_000_000
TTL_JITTER_SECONDS = 3600
_lock = threading.RLock()


def expiry_for(created_at, ttl):
    """Choose once at write time: a 24-hour TTL becomes 23-24 hours."""
    return created_at + ttl - random.uniform(0, min(TTL_JITTER_SECONDS, ttl))


def entry_is_fresh(stored, created_key, ttl, now):
    created = stored[created_key]
    # Older cache files retain their original fixed TTL until replaced.
    expiry = stored.get('expires_at', created + ttl)
    return (created <= now < expiry
            and created + max(0, ttl-TTL_JITTER_SECONDS) <= expiry <= created + ttl)


def mark_used(path):
    with _lock:
        try:
            os.utime(path, None)
        except FileNotFoundError:
            pass  # Another request can have evicted it after it was read.


def trim_cache(directory, max_bytes, patterns=('*.json',)):
    """Remove least recently used entries until direct JSON files fit the cap."""
    if max_bytes < 0:
        raise ValueError('Cache size limit cannot be negative.')
    with _lock:
        entries = []
        paths = {path for pattern in patterns for path in Path(directory).glob(pattern)}
        for path in paths:
            if path.is_symlink() or not path.is_file():
                continue
            try:
                info = path.stat()
                entries.append((info.st_mtime_ns, path.name, path, info.st_size))
            except FileNotFoundError:
                continue
        total = sum(entry[3] for entry in entries)
        for _, _, path, size in sorted(entries):
            if total <= max_bytes:
                break
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            total -= size
        return total


def write_entry(path, text, max_bytes):
    """Atomically save an entry and apply the cap; oversized entries aren't saved."""
    path = Path(path)
    encoded = text.encode('utf-8')
    with _lock:
        if len(encoded) > max_bytes:
            path.unlink(missing_ok=True)
            trim_cache(path.parent, max_bytes)
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            temporary.write_bytes(encoded)
            temporary.replace(path)
            trim_cache(path.parent, max_bytes)
        finally:
            temporary.unlink(missing_ok=True)
        return True
