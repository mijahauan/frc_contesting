"""SQLite writer for the dashboard's spots table (default /var/lib/frc/spots.db).

frc-spot-store is the only writer.  The dashboard opens the same file
read-only (``mode=ro``); WAL lets those readers run while a batch commits.
"""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime

# Every field translate.py produces, in table order.  `ts` is stored as
# integer epoch seconds (UTC) for the time-window queries and retention;
# date/time stay the dashboard's YYMMDD / HHMM strings.
COLUMNS = (
    ('callsign',    'TEXT'),
    ('rx_callsign', 'TEXT'),
    ('grid',        'TEXT'),
    ('frequency',   'REAL'),
    ('band',        'TEXT'),
    ('mode',        'TEXT'),
    ('date',        'TEXT'),
    ('time',        'TEXT'),
    ('ts',          'INTEGER NOT NULL'),
    ('snr',         'INTEGER'),
    ('drift',       'INTEGER'),
    ('power',       'INTEGER'),
    ('dt',          'REAL'),
    ('sync',        'REAL'),
    ('jobtype',     'INTEGER'),
    ('decodetype',  'INTEGER'),
    ('score',       'INTEGER'),
    ('message',     'TEXT'),
    ('reporter_id', 'TEXT'),
    ('radiod_id',   'TEXT'),
    ('decoder',     'TEXT'),
    ('source',      'TEXT'),
    ('spot_key',    'TEXT NOT NULL'),
)
_NAMES = [c for c, _ in COLUMNS]

SCHEMA = (
    'CREATE TABLE IF NOT EXISTS spots (\n'
    '    id INTEGER PRIMARY KEY,\n'
    + ',\n'.join(f'    {c} {t}' for c, t in COLUMNS) + ')',
    # Idempotent re-ingest: one row per natural spot key.
    'CREATE UNIQUE INDEX IF NOT EXISTS spots_spot_key ON spots (spot_key)',
    # The dashboard's time-window queries and retention filter on ts.
    'CREATE INDEX IF NOT EXISTS spots_ts ON spots (ts)',
)
_INSERT = (f"INSERT OR IGNORE INTO spots ({', '.join(_NAMES)}) "
           f"VALUES ({', '.join(':' + c for c in _NAMES)})")

# Retention runs from write() at most this often, not per row or per batch.
RETENTION_EVERY_SEC = 3600


def _row(doc: dict) -> dict:
    row = {c: doc.get(c) for c in _NAMES}
    if isinstance(row['ts'], datetime):
        row['ts'] = int(row['ts'].timestamp())
    return row


class SpotStore:
    def __init__(self, path: str, retention_days: int):
        self.path = path
        self.retention_days = int(retention_days or 0)
        self._schema_ok = False
        self._last_expire = 0.0
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=10)
        self.conn.execute('PRAGMA journal_mode=WAL')
        # Under WAL, NORMAL survives a crash of this process.  A power loss
        # can drop the last commits; the cursor is saved after the commit, so
        # those rows are re-read from the sink if it still holds them.
        self.conn.execute('PRAGMA synchronous=NORMAL')

    def ping(self) -> None:
        self.conn.execute('SELECT 1').fetchone()

    def ensure_indexes(self) -> None:
        """Create the spots table and its indexes (idempotent)."""
        if self._schema_ok:
            return
        with self.conn:
            for stmt in SCHEMA:
                self.conn.execute(stmt)
        self._schema_ok = True

    def expire(self, now: float | None = None) -> int:
        """Delete spots older than retention_days (0 keeps forever).  Returns # deleted."""
        if self.retention_days <= 0:
            return 0
        cutoff = int((time.time() if now is None else now) - self.retention_days * 86400)
        with self.conn:
            return self.conn.execute('DELETE FROM spots WHERE ts < ?', (cutoff,)).rowcount

    def write(self, docs: list[dict]) -> int:
        """Insert docs by spot_key (first write wins).  Returns # inserted."""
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
