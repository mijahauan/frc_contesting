"""SpotStore on a temp SQLite file: insert-or-ignore, retention, count, schema."""

import copy
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from frc_spot_store.store import COLUMNS, SpotStore
from frc_spot_store.translate import translate

from test_translate import FT8, WSPR


def doc(payload=WSPR, target='wspr', **over):
    d, reason = translate(target, {**copy.deepcopy(payload), **over},
                          rx_callsign='W3USR/06', modes={'wspr', 'ft8', 'ft4'})
    assert reason == 'ok'
    return d


def make_store(tmp_path, retention_days=0):
    st = SpotStore(str(tmp_path / 'frc' / 'spots.db'), retention_days)
    st.ensure_indexes()
    return st


def test_schema_holds_every_translated_field(tmp_path):
    names = {c for c, _ in COLUMNS}
    assert set(doc()) <= names
    assert set(doc(FT8, 'psk')) <= names


def test_insert_or_ignore_first_write_wins(tmp_path):
    st = make_store(tmp_path)
    a = doc(snr_db=-20)
    assert st.write([a, doc(FT8, 'psk')]) == 2
    assert st.write([doc(snr_db=-5)]) == 0            # same spot_key: kept as first stored
    assert st.write([]) == 0
    assert st.count() == 2
    snr, ts, date, tm = st.conn.execute(
        'SELECT snr, ts, date, time FROM spots WHERE spot_key = ?', (a['spot_key'],)).fetchone()
    assert snr == -20
    assert ts == int(a['ts'].timestamp()) and (date, tm) == (a['date'], a['time'])


def test_ensure_indexes_is_idempotent_and_wal(tmp_path):
    st = make_store(tmp_path)
    st._schema_ok = False
    st.ensure_indexes()
    idx = {r[1] for r in st.conn.execute("PRAGMA index_list('spots')")}
    assert {'spots_spot_key', 'spots_ts'} <= idx
    assert st.conn.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    st.ping()


def test_retention_deletes_only_old_rows(tmp_path):
    st = make_store(tmp_path, retention_days=30)
    now = datetime.now(timezone.utc)
    old = doc(time=(now - timedelta(days=31)).isoformat())
    new = doc(time=(now - timedelta(days=1)).isoformat(), callsign='K1ABC')
    st._last_expire = time.time()                      # hold off the write-time sweep
    assert st.write([old, new]) == 2
    assert st.expire() == 1
    assert [r[0] for r in st.conn.execute('SELECT callsign FROM spots')] == ['K1ABC']


def test_retention_runs_from_write_at_most_hourly(tmp_path):
    st = make_store(tmp_path, retention_days=30)
    old = doc(time=(datetime.now(timezone.utc) - timedelta(days=40)).isoformat())
    st.write([old])                                    # first write sweeps first, then inserts
    assert st.count() == 1
    st.write([])                                       # within the hour: no sweep
    assert st.count() == 1
    st._last_expire -= 3600
    st.write([])
    assert st.count() == 0


def test_zero_retention_keeps_forever(tmp_path):
    st = make_store(tmp_path, retention_days=0)
    st.write([doc(time='2001-01-01T00:00:00Z')])
    assert st.expire() == 0 and st.count() == 1


def test_readers_see_commits_read_only(tmp_path):
    st = make_store(tmp_path)
    st.write([doc()])
    ro = sqlite3.connect(f'file:{st.path}?mode=ro', uri=True)
    assert ro.execute('SELECT count(*) FROM spots').fetchone()[0] == 1
    st.write([doc(callsign='K1ABC')])
    assert ro.execute('SELECT count(*) FROM spots').fetchone()[0] == 2
    ro.close()
