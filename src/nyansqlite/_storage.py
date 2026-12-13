"""Read-only main-database and filesystem observations for migration planning."""

from __future__ import annotations

import os
import shutil
from typing import Optional, TypedDict

from ._connection import NyanConnection


class StorageStats(TypedDict):
    page_size: int
    page_count: int
    freelist_count: int
    logical_bytes: int
    reusable_bytes: int
    database_bytes: Optional[int]
    wal_bytes: Optional[int]
    shm_bytes: Optional[int]
    filesystem_free_bytes: Optional[int]
    journal_mode: str


def _length(path: str, *, optional: bool = False) -> Optional[int]:
    try:
        return os.stat(path).st_size
    except FileNotFoundError:
        return 0 if optional else None
    except OSError:
        return None


def storage_stats(conn: NyanConnection) -> StorageStats:
    """Read page counts together. File lengths can change between observations."""
    # Use SQLite's canonical main filename, even after chdir or ATTACH.
    filename = next(row["file"] for row in conn.execute("PRAGMA database_list") if row["name"] == "main")
    with conn.transaction():
        mode = conn.execute("PRAGMA main.journal_mode")[0]["journal_mode"]
        size = conn.execute("PRAGMA main.page_size")[0]["page_size"]
        pages = conn.execute("PRAGMA main.page_count")[0]["page_count"]
        free = conn.execute("PRAGMA main.freelist_count")[0]["freelist_count"]
    stats: StorageStats = {
        "page_size": size,
        "page_count": pages,
        "freelist_count": free,
        "logical_bytes": pages * size,
        "reusable_bytes": free * size,
        "database_bytes": None,
        "wal_bytes": None,
        "shm_bytes": None,
        "filesystem_free_bytes": None,
        "journal_mode": mode,
    }
    if filename:
        stats["database_bytes"] = _length(filename)
        stats["wal_bytes"] = _length(filename + "-wal", optional=True)
        stats["shm_bytes"] = _length(filename + "-shm", optional=True)
        try:
            stats["filesystem_free_bytes"] = shutil.disk_usage(os.path.dirname(filename)).free
        except OSError:
            # Unavailable filesystem statistics must not report zero free bytes.
            stats["filesystem_free_bytes"] = None
    return stats
