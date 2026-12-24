#!/usr/bin/env python3
"""Build uint8 per-detector volume and occupancy samples from local CSV files.

Input : downloads/<id>/detectors/det_NNN.csv.gz (download.sh)
Output: samples/<id>/{volume_u8,occupancy_u8}/det_NNN.bin
        index/<id>/samples.jsonl
        filtered/<id>/build_stats.json
"""
import csv
import gzip
import hashlib
import io
import json
import os
import re
import sys
from collections import Counter

DATASET_ID = "austin_wavetronix_radar_15min_lane_volume_occupancy_u8"
HERE = os.path.dirname(os.path.abspath(__file__))
HEADER = ["row_id", "year", "month", "day", "hour", "minute", "volume", "occupancy"]
INT_RE = re.compile(r"^(\d+)(?:\.0+)?$")
SERIES = ("volume_u8", "occupancy_u8")
MODE_SHARE_DROP = 0.80   # drop a (detector, series) sample if one value covers >= 80% of rows
MIN_ROWS = 1000          # drop detectors with fewer rows (none expected; min is 13,608)
# Upstream volume is the 15-min count modulo 256; a wrap shows as an isolated
# high->low->high dip. Counted (documentation only, bytes unchanged).
WRAP_HIGH = 200
WRAP_LOW = 30


def count_wrap_dips(vol):
    return sum(1 for i in range(1, len(vol) - 1)
               if vol[i - 1] >= WRAP_HIGH and vol[i] <= WRAP_LOW and vol[i + 1] >= WRAP_HIGH)


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def load_pins():
    pins = {}
    with open(os.path.join(HERE, "pinned_detectors.tsv")) as fh:
        fh.readline()
        for line in fh:
            p = [int(x) for x in line.split("\t")]
            pins[p[0]] = tuple(p[1:])
    return pins


def to_int(s, what):
    m = INT_RE.match(s)
    if not m:
        raise ValueError("non-integer %s %r" % (what, s))
    return int(m.group(1))


def read_detector(path):
    vol = bytearray()
    occ = bytearray()
    keys = []
    with gzip.open(path, "rb") as gz:
        reader = csv.reader(io.TextIOWrapper(gz, encoding="utf-8", newline=""))
        if next(reader) != HEADER:
            raise ValueError("bad header")
        prev = None
        for row in reader:
            if len(row) != 8:
                raise ValueError("bad row %r" % (row,))
            t = tuple(to_int(x, "time") for x in row[1:6])
            k = (t, row[0])
            if prev is not None and not prev < k:
                raise ValueError("order violation at %r" % (row,))
            prev = k
            v = to_int(row[6], "volume")
            o = to_int(row[7], "occupancy")
            if v > 255 or o > 255:
                raise ValueError("value above 255 in %r" % (row,))
            vol.append(v)
            occ.append(o)
            keys.append(t)
    return vol, occ, keys


def main(data_root):
    dl = os.path.join(data_root, "downloads", DATASET_ID, "detectors")
    out_root = os.path.join(data_root, "samples", DATASET_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for s in SERIES:
        sd = os.path.join(out_root, s)
        os.makedirs(sd, exist_ok=True)
        for name in os.listdir(sd):
            if name.endswith(".bin"):
                os.remove(os.path.join(sd, name))

    pins = load_pins()
    index = []
    stats = {"dataset_id": DATASET_ID, "mode_share_drop": MODE_SHARE_DROP, "min_rows": MIN_ROWS,
             "detectors": [], "dropped": []}
    for detid in sorted(pins):
        path = os.path.join(dl, "det_%03d.csv.gz" % detid)
        if not os.path.isfile(path):
            die("missing %s (run download.sh)" % path)
        try:
            vol, occ, keys = read_detector(path)
        except (ValueError, OSError, EOFError) as exc:
            die("%s: %s" % (path, exc))
        n = len(vol)
        got = (n, sum(vol), sum(occ), max(vol), max(occ))
        if got != pins[detid]:
            die("detid %d totals %r != pinned %r" % (detid, got, pins[detid]))
        kc = Counter(keys)
        det = {
            "detid": detid, "rows": n,
            "first": "%04d-%02d-%02dT%02d:%02d" % keys[0],
            "last": "%04d-%02d-%02dT%02d:%02d" % keys[-1],
            "off_quarter_hour_rows": sum(1 for k in keys if k[4] not in (0, 15, 30, 45)),
            "duplicate_timestamp_rows": sum(c - 1 for c in kc.values() if c > 1),
            "volume_wrap_dips": count_wrap_dips(vol),
            "volume_rows_at_255": vol.count(255),
            "occupancy_rows_above_100": sum(1 for x in occ if x > 100),
            "occupancy_rows_at_255": occ.count(255),
            "series": {},
        }
        for sid, buf in (("volume_u8", vol), ("occupancy_u8", occ)):
            c = Counter(buf)
            mode_val, mode_n = c.most_common(1)[0]
            share = mode_n / n
            info = {"mode_value": mode_val, "mode_share": round(share, 6), "distinct": len(c),
                    "min": min(buf), "max": max(buf)}
            reason = None
            if n < MIN_ROWS:
                reason = "rows %d < %d" % (n, MIN_ROWS)
            elif share >= MODE_SHARE_DROP:
                reason = "mode value %d covers %.4f >= %.2f of rows" % (mode_val, share, MODE_SHARE_DROP)
            if reason:
                info["dropped"] = reason
                stats["dropped"].append({"detid": detid, "series_id": sid, "reason": reason})
            else:
                rel = os.path.join("samples", DATASET_ID, sid, "det_%03d.bin" % detid)
                with open(os.path.join(data_root, rel), "wb") as fh:
                    fh.write(bytes(buf))
                index.append({
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
                    "detid": detid, "min": min(buf), "max": max(buf),
                    "sha256": hashlib.sha256(buf).hexdigest(),
                })
            det["series"][sid] = info
        stats["detectors"].append(det)
        print("detid=%d rows=%d vol_mode=%.3f occ_mode=%.3f off_lattice=%d dup=%d" % (
            detid, n, det["series"]["volume_u8"]["mode_share"], det["series"]["occupancy_u8"]["mode_share"],
            det["off_quarter_hour_rows"], det["duplicate_timestamp_rows"]))

    index.sort(key=lambda r: r["sample_path"])
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    for sid in SERIES:
        rows = [r for r in index if r["series_id"] == sid]
        stats[sid] = {"sample_count": len(rows), "total_size_bytes": sum(r["sample_size_bytes"] for r in rows)}
        print("%s: samples=%d bytes=%d" % (sid, stats[sid]["sample_count"], stats[sid]["total_size_bytes"]))
    stats["off_quarter_hour_rows"] = sum(d["off_quarter_hour_rows"] for d in stats["detectors"])
    stats["duplicate_timestamp_rows"] = sum(d["duplicate_timestamp_rows"] for d in stats["detectors"])
    stats["volume_wrap_dip_rule"] = "vol[i-1] >= %d and vol[i] <= %d and vol[i+1] >= %d" % (WRAP_HIGH, WRAP_LOW, WRAP_HIGH)
    for key in ("volume_wrap_dips", "volume_rows_at_255", "occupancy_rows_above_100", "occupancy_rows_at_255"):
        stats[key] = sum(d[key] for d in stats["detectors"])
    kept_vol = {r["detid"] for r in index if r["series_id"] == "volume_u8"}
    stats["volume_wrap_dips_kept_samples"] = sum(d["volume_wrap_dips"] for d in stats["detectors"] if d["detid"] in kept_vol)
    print("volume_wrap_dips=%d (kept samples %d) volume_rows_at_255=%d occ>100=%d occ==255=%d" % (
        stats["volume_wrap_dips"], stats["volume_wrap_dips_kept_samples"], stats["volume_rows_at_255"],
        stats["occupancy_rows_above_100"], stats["occupancy_rows_at_255"]))
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1)
    print("dropped: %r" % [(d["detid"], d["series_id"]) for d in stats["dropped"]])


if __name__ == "__main__":
    main(sys.argv[1])
