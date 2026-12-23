#!/usr/bin/env python3
"""Independent verification of the Portland I-205 loop detector-day samples.

Usage: verify.py <DATA_ROOT> <RECIPE_DIR> [--quick]

Re-derives every sample from the local gzip CSV exports with a different code
path from build.py (csv module, datetime + zoneinfo America/Los_Angeles for
the local-day split, independently written QC) and requires the same kept set
with byte-identical content. Also checks the index schema, stored-uint8
min/max, sha256, non-degeneracy, absence of stray files and manifest totals.
--quick skips the source re-derivation.
"""
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import sys
import tomllib
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402

REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/Los_Angeles")
    except Exception as e:  # tzdata missing
        fail("zoneinfo America/Los_Angeles unavailable: %s" % e)


def derive(data_root, la):
    """Return {sample_path: bytes} expected from the sources."""
    did = pins.DATASET_ID
    expected = {}
    for det in pins.SPEED_TRAP_DETECTORS:
        if det in pins.EXCLUDED_DETECTORS:
            continue
        path = os.path.join(data_root, "downloads", did, pins.local_file(det))
        per_day = {}
        with gzip.open(path, "rt", encoding="ascii", newline="") as f:
            rd = csv.DictReader(f)
            if rd.fieldnames != pins.SELECT:
                fail("%s columns %r" % (path, rd.fieldnames))
            nrows = 0
            for row in rd:
                nrows += 1
                if int(row["detectorid"]) != det:
                    fail("%s detectorid %r" % (path, row["detectorid"]))
                t = dt.datetime.strptime(row["starttime"], "%Y-%m-%dT%H:%M:%S.000Z").replace(tzinfo=dt.timezone.utc)
                day = t.astimezone(la).date()
                d = per_day.setdefault(day, {"n": 0, "bad": 0, "v": [], "s": []})
                d["n"] += 1
                status = int(row["status"])
                if status not in (0, 2):
                    d["bad"] += 1
                if status == 2:
                    if row["volume"].strip():
                        d["v"].append(int(row["volume"]))
                    if row["speed"].strip() and int(row["speed"]) > 0:
                        d["s"].append(int(row["speed"]))
            if nrows != pins.ROWS_PER_DETECTOR:
                fail("%s rows %d != %d" % (path, nrows, pins.ROWS_PER_DETECTOR))
        first, last = dt.date(2011, 9, 15), dt.date(2011, 11, 14)
        for day, d in sorted(per_day.items()):
            if not first <= day <= last:
                fail("det %d local day %s outside period" % (det, day))
            if 10 * d["bad"] > d["n"]:          # > 10 % rows with status 1/3/4/5
                continue
            v, s = d["v"], d["s"]

            def good(vals, min_distinct):
                if len(vals) < 1000:
                    return False
                if 5 * Counter(vals).most_common(1)[0][1] >= 4 * len(vals):   # mode share >= 80 %
                    return False
                return len(set(vals)) >= min_distinct

            if not good(v, 6):
                continue
            label = day.strftime("%Y%m%d")
            if max(v) > 255:
                fail("volume > 255")
            expected["samples/%s/%s/%s_det%d.bin" % (did, pins.VOLUME_SERIES, label, det)] = bytes(v)
            if good(s, 20):
                if max(s) > 255:
                    fail("speed > 255")
                expected["samples/%s/%s/%s_det%d.bin" % (did, pins.SPEED_SERIES, label, det)] = bytes(s)
    return expected


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    quick = "--quick" in sys.argv[3:]
    did = pins.DATASET_ID
    idx_path = os.path.join(data_root, "index", did, "samples.jsonl")
    with open(idx_path) as f:
        index = [json.loads(line) for line in f if line.strip()]
    if not index:
        fail("empty index")
    seen = set()
    per_series = {}
    for r in index:
        miss = REQUIRED - set(r)
        if miss:
            fail("index row missing %s" % sorted(miss))
        if r["dataset_id"] != did or r["numeric_kind"] != "uint" or r["bit_width"] != 8 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 1:
            fail("bad index row %r" % r)
        if r["series_id"] not in (pins.VOLUME_SERIES, pins.SPEED_SERIES):
            fail("unknown series %r" % r["series_id"])
        if r["sample_path"] in seen:
            fail("duplicate %s" % r["sample_path"])
        seen.add(r["sample_path"])
        with open(os.path.join(data_root, r["sample_path"]), "rb") as f:
            data = f.read()
        if len(data) != r["sample_size_bytes"] or len(data) != r["value_count"]:
            fail("size mismatch %s" % r["sample_path"])
        if hashlib.sha256(data).hexdigest() != r.get("sha256"):
            fail("sha256 mismatch %s" % r["sample_path"])
        if min(data) != r.get("min") or max(data) != r.get("max"):
            fail("min/max mismatch %s" % r["sample_path"])
        if min(data) == max(data):
            fail("constant sample %s" % r["sample_path"])
        if len(data) < pins.MIN_KEPT_VALUES:
            fail("short sample %s" % r["sample_path"])
        ps = per_series.setdefault(r["series_id"], {"n": 0, "bytes": 0, "hist": Counter(), "sizes": []})
        ps["n"] += 1
        ps["bytes"] += len(data)
        ps["hist"].update(data)
        ps["sizes"].append(len(data))
    # stray files
    on_disk = set()
    for sid in (pins.VOLUME_SERIES, pins.SPEED_SERIES):
        d = os.path.join(data_root, "samples", did, sid)
        for name in os.listdir(d):
            on_disk.add("samples/%s/%s/%s" % (did, sid, name))
    if on_disk != seen:
        fail("stray or missing sample files: %d on disk vs %d indexed" % (len(on_disk), len(seen)))
    # series-level degeneracy
    for sid, ps in per_series.items():
        tot = sum(ps["hist"].values())
        top = ps["hist"].most_common(1)[0][1]
        if len(ps["hist"]) < 10 or top * 5 >= tot * 4:
            fail("degenerate series %s (distinct=%d, mode share=%.3f)" % (sid, len(ps["hist"]), top / tot))
        ps["sizes"].sort()
        print("%s samples=%d bytes=%d median=%d distinct=%d mode_share=%.3f" % (
            sid, ps["n"], ps["bytes"], ps["sizes"][len(ps["sizes"]) // 2], len(ps["hist"]), top / tot))
    # manifest totals
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    mseries = {s["id"]: s for s in man.get("series", [])}
    for sid in (pins.VOLUME_SERIES, pins.SPEED_SERIES):
        if sid not in mseries:
            fail("manifest lacks series %s" % sid)
        ps = per_series.get(sid, {"n": 0, "bytes": 0})
        if mseries[sid]["sample_count"] != ps["n"] or mseries[sid]["total_size_bytes"] != ps["bytes"]:
            fail("manifest %s sample_count/total_size_bytes %d/%d != realized %d/%d" % (
                sid, mseries[sid]["sample_count"], mseries[sid]["total_size_bytes"], ps["n"], ps["bytes"]))
    print("index/files/manifest ok samples=%d" % len(index))
    if quick:
        print("quick mode: source re-derivation skipped")
        return
    expected = derive(data_root, tz())
    if set(expected) != seen:
        a, b = sorted(set(expected) - seen), sorted(seen - set(expected))
        fail("kept set differs: %d only re-derived %s, %d only built %s" % (len(a), a[:3], len(b), b[:3]))
    for p, data in expected.items():
        with open(os.path.join(data_root, p), "rb") as f:
            if f.read() != data:
                fail("content mismatch %s" % p)
    print("re-derivation ok: %d samples byte-identical" % len(expected))


if __name__ == "__main__":
    main()
