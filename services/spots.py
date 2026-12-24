"""
Spot data fetching and processing for the HamSCI Dashboard.

Handles SQLite queries for WSPR/FT8/FT4 spots and transforms
raw database rows into structured data for the API responses.

The spots database belongs to frc-spot-store (sigmond/frc-spot-store), which
is its only writer.  The dashboard opens it read-only, one connection per
query, so gunicorn workers and threads never share a connection.
"""

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from time import gmtime, strftime
from urllib.parse import quote

import maidenhead
from flask import current_app

from services.geo import get_cq_zone
from utils.bands import frequency_to_band


MAX_WINDOW_MINUTES = 1440
WINDOW_ERROR = 'lastInterval must be an integer from 1 to 1440'

# The columns of the compact /spots answer: only what browser code reads
# (map_ft.js, states.js, bands.js), plus id and ts for incremental fetches.
MAP_FIELDS = ('id', 'ts', 'time', 'band', 'mode', 'frequency', 'snr', 'drift', 'power',
              'tx_sign', 'tx_lat', 'tx_lon')
_MAP_COLUMNS = ('id', 'ts', 'frequency', 'mode', 'snr', 'drift', 'power', 'callsign', 'grid')
# Rows per chunk written to the socket: one write per row would cost a
# system call per spot.
_CHUNK_ROWS = 500
_encode = json.JSONEncoder(separators=(',', ':')).encode


def parse_window(last_interval):
    """
    Validate a lastInterval value and return it as minutes.

    Raises ValueError unless it is a plain integer from 1 to 1440.
    """
    if not isinstance(last_interval, str) or not re.fullmatch(r'[0-9]{1,6}', last_interval):
        raise ValueError(WINDOW_ERROR)
    minutes = int(last_interval)
    if not 1 <= minutes <= MAX_WINDOW_MINUTES:
        raise ValueError(WINDOW_ERROR)
    return minutes


def _window_start(last_interval):
    """
    The start of the last N minutes, as epoch seconds.

    The start is floored to the minute, so the window matches the one the
    YYMMDD date / HHMM time strings give (a spot at 12:34:50 counts as 1234).

    Raises:
        ValueError: the window is not an integer from 1 to 1440.
    """
    minutes = parse_window(str(last_interval))
    threshold = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return int(threshold.replace(second=0, microsecond=0).timestamp())


def _connect(path):
    """A read-only connection, or None while the database does not exist yet."""
    if not os.path.exists(path):
        return None
    return sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=5)


def _execute(con, sql, params):
    """
    A cursor over the query, or an empty iterator while the spots table does
    not exist yet (frc-spot-store creates it on its first start).  Other
    database errors propagate.
    """
    try:
        return con.execute(sql, params)
    except sqlite3.OperationalError as e:
        if 'no such table' in str(e):
            return iter(())
        raise


def _minute_label(cache, ts):
    """
    The "YYMMDD HHMM" UTC label of epoch second ts, as the old date and time
    columns gave it.  cache maps minute → label: a window holds many spots
    per minute, so each label is formatted once.
    """
    minute = ts // 60
    label = cache.get(minute)
    if label is None:
        label = cache[minute] = strftime('%y%m%d %H%M', gmtime(minute * 60))
    return label


def _window_sql(columns):
    """The window query over the named columns, oldest first; one parameter, the window start."""
    return f"SELECT {', '.join(columns)} FROM spots WHERE ts >= ? ORDER BY ts, id"


def _dict_row(cursor, row):
    return {d[0]: v for d, v in zip(cursor.description, row)}


def query_spots(last_interval, columns, as_dicts=False):
    """
    Spots within the last N minutes, oldest first (ts, then id).

    Returns an iterator over the columns (a sequence of names), as tuples,
    or as dicts when as_dicts is set.  It reads the cursor row by row and
    never holds the whole window; the connection stays open until the
    iterator ends or is closed.  The iterator yields nothing while the database or its table does
    not exist yet, as an empty MongoDB collection did.

    query_spots reads the window and the database path at once, from the
    request, so the iterator may run after the request context ends.

    Raises:
        ValueError: the window is not an integer from 1 to 1440.
    """
    return _iter_rows(current_app.config['SPOTS_DB'], _window_sql(columns),
                      (_window_start(last_interval),), as_dicts)


def _iter_rows(path, sql, params, as_dicts):
    con = _connect(path)
    if con is None:
        return
    try:
        if as_dicts:
            con.row_factory = _dict_row
        yield from _execute(con, sql, params)
    finally:
        con.close()


def fetch_spots_for_table(last_interval=15):
    """
    Fetch WSPR/FT8/FT4 spots for table display with regional aggregation.

    Retrieves recent spots from the spots database and returns simplified data optimized
    for the table view, which groups spots by geographic region and band.
    Includes CQ zone information for regional classification.

    Args:
        last_interval (int): Number of minutes to look back from current time (default: 15)

    Returns:
        list[dict]: List of spot dictionaries containing:
            - id: Row ID, prefixed with "$"
            - band: Amateur radio band (e.g., "20m")
            - grid: Maidenhead grid square (6-character)
            - time: Timestamp in "YYMMDD HHMM" format
            - cq_zone: CQ zone number (1-40)
            - mode: Digital mode ("wspr", "ft8", or "ft4")
    """
    cq_zones = current_app.config['CQ_ZONES']

    # Spots in chronological order
    docs = query_spots(last_interval, ('id', 'ts', 'grid', 'frequency', 'mode'), as_dicts=True)

    labels = {}
    results = []
    for doc in docs:
        # Convert transmitter grid square to coordinates
        txlat, txlon = maidenhead.to_location(doc.get("grid"))
        # Lookup CQ zone for regional classification
        zone = get_cq_zone(txlat, txlon, cq_zones)
        # Convert frequency to band name
        band = frequency_to_band(doc.get('frequency'))

        results.append({
            "id": f"${doc.get('id')}",
            "band": band,
            "grid": f"{doc.get('grid')}",
            "time": _minute_label(labels, doc['ts']),
            "cq_zone": zone,
            "mode": f"{doc.get('mode')}",
        })

    return results


def spots_for_indicators(minutes):
    """
    Spots of the last `minutes` for services/psws.py spot_indicators(): an
    iterator of dicts with grid, frequency, and the old YYMMDD date and HHMM
    time strings, derived from ts.
    """
    labels = {}
    for grid, freq, ts in query_spots(minutes, ('grid', 'frequency', 'ts')):
        date, hhmm = _minute_label(labels, ts).split(' ')
        yield {'grid': grid, 'frequency': freq, 'date': date, 'time': hhmm}


def fetch_spots_for_map(last_interval=15):
    """
    The /spots answer for the map, States and Bands pages, as an iterator of
    JSON text chunks to stream:

        {"v": 1, "rx": {"sign", "lat", "lon"}, "fields": MAP_FIELDS,
         "rows": [[...], ...], "last_id": <int>, "window_start": <epoch s>}

    One row per spot, oldest first, values in MAP_FIELDS order:
        - id, ts: row id and epoch seconds
        - time: "YYMMDD HHMM"
        - band, mode, frequency (MHz), snr (dB), drift (Hz/min), power (dBm;
          WSPR only, None otherwise)
        - tx_sign, tx_lat, tx_lon: transmitter call and grid centre; a
          malformed grid gives 0, 0, as before

    rx carries the receiver once for the whole answer: the configured
    callsign (RECEIVER_CALLSIGN) and the centre of the configured grid square.
    The spots database no longer stores a receiver callsign per spot.
    last_id is the largest row id sent (0 when none).  static/js/spotfeed.js
    decodeSpots() turns this back into the objects the pages read.

    The old answer's dt and sync went unread by every page, so the compact
    answer leaves them out.

    Raises:
        ValueError: the window is not an integer from 1 to 1440.
    """
    start = _window_start(last_interval)
    rxlat, rxlon = maidenhead.to_location(current_app.config['RECEIVER_GRIDSQUARE'])
    return _map_chunks(current_app.config['SPOTS_DB'], start,
                       current_app.config.get('RECEIVER_CALLSIGN'), rxlat, rxlon)


def _map_chunks(path, start, rx_sign, rxlat, rxlon):
    con = _connect(path)
    try:
        yield ('{"v":1,"rx":' + _encode({'sign': rx_sign, 'lat': rxlat, 'lon': rxlon})
               + ',"fields":' + _encode(MAP_FIELDS) + ',"rows":[')
        last_id = 0
        if con is not None:
            rows = _execute(con, _window_sql(_MAP_COLUMNS), (start,))
            # A window holds few distinct grids and frequencies: convert each once.
            where, band_of, labels = {}, {}, {}
            buf, sep = [], ''
            for id_, ts, freq, mode, snr, drift, power, call, grid in rows:
                loc = where.get(grid)
                if loc is None:
                    try:
                        loc = maidenhead.to_location(grid)
                    except Exception:
                        loc = (0, 0)        # invalid grid square: null island, as before
                    where[grid] = loc
                band = band_of.get(freq)
                if band is None:
                    band = band_of[freq] = frequency_to_band(freq)
                if id_ > last_id:
                    last_id = id_
                buf.append(_encode((id_, ts, _minute_label(labels, ts), band, mode, freq, snr, drift, power,
                                    call, loc[0], loc[1])))
                if len(buf) >= _CHUNK_ROWS:
                    yield sep + ','.join(buf)
                    buf, sep = [], ','
            if buf:
                yield sep + ','.join(buf)
        yield f'],"last_id":{last_id},"window_start":{start}}}'
    finally:
        if con is not None:
            con.close()
