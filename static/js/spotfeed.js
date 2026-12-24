/**
 * spotfeed.js: reads the compact /spots answer.
 *
 * The server sends the spots of a window as one envelope:
 *   {"v":1, "rx":{"sign","lat","lon"}, "fields":[...], "rows":[[...],...],
 *    "last_id":<int>, "window_start":<epoch s>}
 * with the receiver given once and each spot as one array, in "fields" order
 * (see services/spots.py fetch_spots_for_map).
 *
 * decodeSpots() turns it back into the objects the old /spots answer gave,
 * with the same keys in the same order, so map_ft.js, states.js and bands.js
 * read them as before.  rx_sign/rx_lat/rx_lon come from "rx"; a key the
 * server no longer sends (dt, sync: no page reads them) comes back null.
 */

const SPOT_KEYS = ["drift", "frequency", "band", "mode", "rx_lat", "rx_lon", "rx_sign", "snr",
                   "power", "dt", "sync", "time", "tx_lat", "tx_lon", "tx_sign"];

function decodeSpots(json) {
  const rx = json.rx || {};
  const rxVal = { rx_sign: rx.sign ?? null, rx_lat: rx.lat ?? null, rx_lon: rx.lon ?? null };
  const fields = json.fields || [];
  // The table answer (/tbspots) adds the transmitter's CQ zone.
  const keys = fields.includes("cq_zone") ? SPOT_KEYS.concat("cq_zone") : SPOT_KEYS;
  const col = keys.map(k => fields.indexOf(k));
  return (json.rows || []).map(row => {
    const o = {};
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      o[k] = k in rxVal ? rxVal[k] : (col[i] >= 0 ? row[col[i]] : null);
    }
    return o;
  });
}

/**
 * SpotFeed: one page's spots for a window, kept current by asking the server
 * only for spots it lacks.
 *
 *   const feed = new SpotFeed("spots", 15);
 *   feed.setMinutes(15); await feed.refresh(); render(feed.spots);
 *
 * The first refresh fetches the whole window.  Each later one adds
 * &after_id=<last_id of the previous answer>, so the server sends only spots
 * written since; the feed merges them in and drops spots older than the
 * answer's window_start.  feed.spots then equals what one full fetch would
 * decode to, in the server's order: ascending ts, then id.  (The table
 * answer carries no ts; there the feed uses the minute of the "time" label,
 * so within one minute it orders by id.  The table only counts spots.)
 *
 * It fetches the whole window again after a change of minutes, after any
 * failed fetch or decode, and when the server's last_id falls below the one
 * it holds (the store was re-created).
 *
 * feed.spots is a new array after each refresh that changes it; an array
 * handed out earlier never changes, so a page may keep one.  Refreshes run
 * one at a time: one asked while another runs waits for it.
 */
class SpotFeed {
  constructor(endpoint, minutes, fetchFn) {
    this.endpoint = endpoint;
    this.minutes = Number(minutes);
    this._fetch = fetchFn || (url => fetch(url));
    this._spots = [];
    this._keys = [];          // [ts, id] per spot, parallel to _spots
    this._lastId = null;      // null: the next refresh fetches in full
    this._queue = Promise.resolve();
  }

  get spots() { return this._spots; }

  setMinutes(m) {
    m = Number(m);
    if (m !== this.minutes) {
      this.minutes = m;
      this._lastId = null;
    }
  }

  refresh() {
    const run = this._queue.then(() => this._refresh());
    this._queue = run.catch(() => {});
    return run;
  }

  async _refresh() {
    const minutes = this.minutes;
    const after = this._lastId;
    let url = `${this.endpoint}?lastInterval=${minutes}`;
    if (after !== null) url += `&after_id=${after}`;
    try {
      const res = await this._fetch(url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      if (this.minutes !== minutes) return;          // the window changed meanwhile
      if (after !== null && !(json.last_id >= after)) {
        this._lastId = null;                         // the store was re-created
        return this._refresh();
      }
      const spots = decodeSpots(json);
      const keys = spotKeys(json);
      if (after === null) this._set(spots, keys);
      else this._merge(spots, keys);
      this._expire(json.window_start);
      this._lastId = json.last_id;
    } catch (e) {
      this._lastId = null;
      throw e;
    }
  }

  _set(spots, keys) {
    this._spots = spots;
    this._keys = keys;
  }

  _merge(spots, keys) {
    if (!spots.length) return;
    const a = this._keys, b = keys;
    if (!a.length || cmpKey(a[a.length - 1], b[0]) <= 0) {
      this._set(this._spots.concat(spots), a.concat(b));
      return;
    }
    // Late spots (WSPR uploads after its two-minute slot) land among older ones.
    const outS = [], outK = [];
    let i = 0, j = 0;
    while (i < a.length && j < b.length) {
      if (cmpKey(a[i], b[j]) <= 0) { outS.push(this._spots[i]); outK.push(a[i]); i++; }
      else { outS.push(spots[j]); outK.push(b[j]); j++; }
    }
    for (; i < a.length; i++) { outS.push(this._spots[i]); outK.push(a[i]); }
    for (; j < b.length; j++) { outS.push(spots[j]); outK.push(b[j]); }
    this._set(outS, outK);
  }

  _expire(windowStart) {
    if (!Number.isFinite(windowStart)) return;
    let n = 0;
    while (n < this._keys.length && this._keys[n][0] < windowStart) n++;
    if (n) this._set(this._spots.slice(n), this._keys.slice(n));
  }
}

function cmpKey(x, y) { return x[0] - y[0] || x[1] - y[1]; }

// [ts, id] for each row: ts from the "ts" field, else the start of the
// "YYMMDD HHMM" minute (UTC) the table answer gives.  window_start falls on a
// minute, so the minute decides window membership exactly.
function spotKeys(json) {
  const fields = json.fields || [];
  const id = fields.indexOf("id"), ts = fields.indexOf("ts"), time = fields.indexOf("time");
  if (id < 0 || (ts < 0 && time < 0)) throw new Error("answer lacks id and ts");
  return json.rows.map(r => [ts >= 0 ? r[ts] : minuteOf(r[time]), r[id]]);
}

function minuteOf(label) {
  const m = /^(\d\d)(\d\d)(\d\d) (\d\d)(\d\d)$/.exec(label || "");
  if (!m) return NaN;
  return Date.UTC(2000 + +m[1], m[2] - 1, +m[3], +m[4], +m[5]) / 1000;
}

if (typeof module !== "undefined") module.exports = { decodeSpots, SPOT_KEYS, SpotFeed };
