"""SQLite writer for the dashboard's spots table (default /var/lib/frc/spots.db).

frc-spot-store is the only writer.  The dashboard opens the same file
read-only (``mode=ro``); WAL lets those readers run while a batch commits.

The table keeps only what the dashboard reads.  The dashboard derives the
YYMMDD / HHMM strings from ``ts``, and the receiver callsign from its own
configuration.
"""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime, timezone

# Schema version, kept in PRAGMA user_version.  Version 1 (no user_version)
# had 24 columns and a separate spot_key and ts index.
SCHEMA_VERSION = 2

# The stored fields, in table order.  `ts` is the spot time in integer epoch
# seconds (UTC); the time windows and retention filter on it.
COLUMNS = (
    ('ts',        'INTEGER NOT NULL'),
    ('callsign',  'TEXT'),
    ('grid',      'TEXT'),
    ('frequency', 'REAL'),
    ('band',      'TEXT'),
    ('mode',      'TEXT'),
    ('snr',       'INTEGER'),
    ('drift',     'INTEGER'),
    ('power',     'INTEGER'),
)
_NAMES = [c for c, _ in COLUMNS]

# One index only: the unique key.  It makes a re-ingested spot a no-op, and
# because it leads with ts it also serves the dashboard's time windows and
# the retention sweep.  (ts, callsign, mode, band) keeps exactly the spots the
# old spot_key "mode|YYYYMMDDTHHMMSS|callsign|band" kept.
SCHEMA = (
    'CREATE TABLE IF NOT EXISTS spots (\n'
    '    id INTEGER PRIMARY KEY,\n'
    + ',\n'.join(f'    {c} {t}' for c, t in COLUMNS)
    + ',\n    UNIQUE (ts, callsign, mode, band))',
    f'PRAGMA user_version = {SCHEMA_VERSION}',
)
_INSERT = (f"INSERT OR IGNORE INTO spots ({', '.join(_NAMES)}) "
           f"VALUES ({', '.join(':' + c for c in _NAMES)})")

# Retention runs from write() at most this often, not per row or per batch.
RETENTION_EVERY_SEC = 3600

# SQLite truncates the WAL back to this size after a checkpoint resets it.
JOURNAL_SIZE_LIMIT = 16 * 1024 * 1024


def _row(doc: dict) -> dict:
    row = {c: doc.get(c) for c in _NAMES}
    if isinstance(row['ts'], datetime):
        row['ts'] = int(row['ts'].timestamp())
    return row


def _old_schema(path: str) -> bool:
    """True when path holds a spots table older than SCHEMA_VERSION."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    con = sqlite3.connect(path, timeout=10)
    try:
        version = con.execute('PRAGMA user_version').fetchone()[0]
        has_spots = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                                "AND name = 'spots'").fetchone() is not None
        if version >= SCHEMA_VERSION or not has_spots:
            return False
        # Fold the WAL into the main file, so the renamed copy stands alone
        # whenever no reader holds the WAL open.
        con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        return True
    finally:
        con.close()


def _set_aside(path: str) -> str:
    """Rename path (and any -wal / -shm) to path.v1-YYYYMMDD; return the new name."""
    base = f"{path}.v1-{datetime.now(timezone.utc):%Y%m%d}"
    dest, n = base, 1
    while os.path.exists(dest):
        n += 1
        dest = f'{base}.{n}'
    # The main file first: from then on the dashboard finds no file and
    # shows no spots until the new one exists.  All three move before the new
    # file is created, so no stale -wal is ever replayed into it.
    for ext in ('', '-wal', '-shm'):
        if os.path.exists(path + ext):
            os.replace(path + ext, dest + ext)
    return dest


class SpotStore:
    def __init__(self, path: str, retention_days: int):
        self.path = path
        self.retention_days = int(retention_days or 0)
        self._schema_ok = False
        self._last_expire = 0.0
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        # An old-schema file is set aside, not converted: the new file starts
        # empty and the daemon refills it from the sink.
        self.migrated_from = _set_aside(path) if _old_schema(path) else None
        self.conn = sqlite3.connect(path, timeout=10)
        # Takes effect only on a new, empty file (before the first table).
        self.conn.execute('PRAGMA auto_vacuum = INCREMENTAL')
        self.conn.execute('PRAGMA journal_mode=WAL')
        self.conn.execute(f'PRAGMA journal_size_limit = {JOURNAL_SIZE_LIMIT}')
        # Under WAL, NORMAL survives a crash of this process.  A power loss
        # can drop the last commits; the cursor is saved after the commit, so
        # those rows are re-read from the sink if it still holds them.
        self.conn.execute('PRAGMA synchronous=NORMAL')

    def ping(self) -> None:
        self.conn.execute('SELECT 1').fetchone()

    def ensure_indexes(self) -> None:
        """Create the spots table and its unique index (idempotent)."""
        if self._schema_ok:
            return
        with self.conn:
            for stmt in SCHEMA:
                self.conn.execute(stmt)
        self._schema_ok = True

    def expire(self, now: float | None = None) -> int:
        """Delete spots older than retention_days (0 keeps forever).  Returns # deleted.

        Then hand the freed pages back to the file system: incremental_vacuum
        moves them to the end of the file, and the checkpoint truncates it.
        """
        if self.retention_days <= 0:
            return 0
        cutoff = int((time.time() if now is None else now) - self.retention_days * 86400)
        with self.conn:
            n = self.conn.execute('DELETE FROM spots WHERE ts < ?', (cutoff,)).rowcount
        if n:
            self.conn.execute('PRAGMA incremental_vacuum').fetchall()
            self.conn.commit()
            # PASSIVE: never waits on dashboard readers; a checkpoint they
            # block finishes on a later sweep or SQLite's auto-checkpoint.
            self.conn.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchall()
        return n

    def write(self, docs: list[dict]) -> int:
        """Insert docs by (ts, callsign, mode, band) (first write wins).  Returns # inserted."""
        now = time.time()
        if now - self._last_expire >= RETENTION_EVERY_SEC:
            self.expire(now)
            self._last_expire = now
        if not docs:
            return 0
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(_INSERT, [_row(d) for d in docs])
        return self.conn.total_changes - before

    def count(self) -> int:
        return self.conn.execute('SELECT count(*) FROM spots').fetchone()[0]

    def close(self) -> None:
        self.conn.close()
