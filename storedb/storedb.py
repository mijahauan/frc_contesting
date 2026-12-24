import os
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

# Same SQLite schema as the sigmond path: reuse frc-spot-store's writer.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'sigmond', 'frc-spot-store', 'src'))
from frc_spot_store.store import SpotStore  # noqa: E402

spots_db          = os.getenv('FRC_SPOTS_DB', '/var/lib/frc/spots.db')
receiver_callsign = os.getenv('RECEIVER_CALLSIGN', 'Unknown')

# No retention: the MongoDB collection this replaces had no TTL either.
store = SpotStore(spots_db, retention_days=0)
store.ensure_indexes()


def frequency_to_band(freq_mhz):
    if 0.136  <= freq_mhz < 0.137:  return "2200m"
    if 0.472  <= freq_mhz < 0.479:  return "630m"
    if 1.8    <= freq_mhz < 2.0:    return "160m"
    if 3.5    <= freq_mhz < 4.0:    return "80m"
    if 5.2    <= freq_mhz < 5.5:    return "60m"
    if 7.0    <= freq_mhz < 7.3:    return "40m"
    if 10.1   <= freq_mhz < 10.15:  return "30m"
    if 14.0   <= freq_mhz < 14.35:  return "20m"
    if 18.068 <= freq_mhz < 18.168: return "17m"
    if 21.0   <= freq_mhz < 21.45:  return "15m"
    if 24.89  <= freq_mhz < 24.99:  return "12m"
    if 28.0   <= freq_mhz < 29.7:   return "10m"
    if 50.0   <= freq_mhz < 54.0:   return "6m"
    if 144.0  <= freq_mhz < 148.0:  return "2m"
    return "Unknown"


SPOTS_FILE = '/dev/shm/wsprdaemon/uploads/wsprnet/spots.txt'

# wsprd decode line format (space-separated):
#   date time sync snr dt freq call grid power drift jobtype
# e.g. "260803 1406  0.78  -6 -0.70  7.0400199 KC3SDJ  EN90  23  0  2"
#
# NOTE: previously this parser mislabeled columns — "sync" (index 2) was
# stored as "snr", and "dt" (index 4) was stored as "drift". The real snr
# was discarded under a meaningless "db" key, and power/drift/jobtype were
# never captured at all. Fixed here; only affects spots ingested after this
# change — already-stored documents keep their old (mislabeled) fields.
docs = []
with open(SPOTS_FILE, 'r') as f:
    for line in f:
        parts = line.strip().split()
        if len(parts) < 10:
            continue

        freq_mhz = float(parts[5])
        callsign = parts[6].strip('<>')

        document = {
            "date":        parts[0],
            "time":        parts[1],
            "sync":        float(parts[2]),
            "snr":         int(parts[3]),
            "dt":          float(parts[4]),
            "frequency":   freq_mhz,
            "callsign":    callsign,
            "grid":        parts[7],
            "power":       int(parts[8]),
            "drift":       int(parts[9]),
            "jobtype":     int(parts[10]) if len(parts) > 10 else None,
            "rx_callsign": receiver_callsign,
            "mode":        "wspr",
            "band":        frequency_to_band(freq_mhz),
        }

        # Insert-or-ignore on a natural key, so re-reading spots.txt stores
        # each spot once
        ts = datetime.strptime(parts[0] + parts[1], '%y%m%d%H%M').replace(tzinfo=timezone.utc)
        document["ts"] = ts
        document["spot_key"] = (f"wspr|{ts.strftime('%Y%m%dT%H%M%S')}|{callsign}|"
                                f"{document['frequency']}")
        docs.append(document)

store.write(docs)
store.close()
