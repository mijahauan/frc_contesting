// decodeSpots: the compact /spots answer back to the objects the old /spots gave.
// Run: node tests/spotfeed.test.js
const assert = require("assert");
const { decodeSpots } = require("../static/js/spotfeed.js");

const answer = {
  v: 1,
  rx: { sign: "W3USR/06", lat: 41.1875, lon: -75.625 },
  fields: ["id", "ts", "time", "band", "mode", "frequency", "snr", "drift", "power", "tx_sign", "tx_lat", "tx_lon"],
  rows: [
    [7, 1798156200, "261224 2350", "40m", "ft8", 7.074, -5, null, null, "K1AAA", 41.729166666666664, -73.375],
    [9, 1798156800, "261225 0000", "10m", "wspr", 28.0746, -12, 1, 23, "K1CCC", 32.5, -97.0],
  ],
  last_id: 9,
  window_start: 1798156200,
};

const out = decodeSpots(answer);
assert.deepStrictEqual(out, [
  { drift: null, frequency: 7.074, band: "40m", mode: "ft8", rx_lat: 41.1875, rx_lon: -75.625,
    rx_sign: "W3USR/06", snr: -5, power: null, dt: null, sync: null, time: "261224 2350",
    tx_lat: 41.729166666666664, tx_lon: -73.375, tx_sign: "K1AAA" },
  { drift: 1, frequency: 28.0746, band: "10m", mode: "wspr", rx_lat: 41.1875, rx_lon: -75.625,
    rx_sign: "W3USR/06", snr: -12, power: 23, dt: null, sync: null, time: "261225 0000",
    tx_lat: 32.5, tx_lon: -97.0, tx_sign: "K1CCC" },
]);
// Same key order as the old objects.
assert.deepStrictEqual(Object.keys(out[0]),
  ["drift", "frequency", "band", "mode", "rx_lat", "rx_lon", "rx_sign", "snr", "power", "dt", "sync",
   "time", "tx_lat", "tx_lon", "tx_sign"]);

// Fields come by name, not position; a field the server leaves out comes back null.
const reordered = decodeSpots({ v: 1, rx: { sign: "X", lat: 1, lon: 2 }, fields: ["tx_sign", "snr"],
                                rows: [["G4BBB", 3]], last_id: 1, window_start: 0 });
assert.strictEqual(reordered[0].tx_sign, "G4BBB");
assert.strictEqual(reordered[0].snr, 3);
assert.strictEqual(reordered[0].frequency, null);
assert.strictEqual(reordered[0].rx_lon, 2);

// No spots: an empty list.
assert.deepStrictEqual(decodeSpots({ v: 1, rx: { sign: "X", lat: 0, lon: 0 }, fields: [], rows: [],
                                     last_id: 0, window_start: 0 }), []);
// The table answer: the CQ zone comes back as cq_zone; the map answer has no such key.
const table = decodeSpots({ v: 1, fields: ["id", "time", "band", "mode", "cq_zone"],
                            rows: [[7, "261224 2350", "40m", "ft8", 5]], last_id: 7, window_start: 0 });
assert.strictEqual(table[0].cq_zone, 5);
assert.strictEqual(table[0].time, "261224 2350");
assert.strictEqual(table[0].band, "40m");
assert.strictEqual(table[0].rx_sign, null);
assert.ok(!("cq_zone" in reordered[0]));
console.log("spotfeed: decodeSpots OK");
