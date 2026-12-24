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

if (typeof module !== "undefined") module.exports = { decodeSpots, SPOT_KEYS };
