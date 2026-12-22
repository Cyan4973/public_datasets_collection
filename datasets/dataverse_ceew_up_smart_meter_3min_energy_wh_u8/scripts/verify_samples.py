#!/usr/bin/env python3
"""Independent verifier for dataverse_ceew_up_smart_meter_3min_energy_wh_u8.

Usage: verify_samples.py <recipe_dir> <data_root>

Re-reads every downloaded district-year CSV with a separate byte-level line
parser and integer-only t_kWh conversion (no csv module, no Decimal),
re-derives the meter-year blocks and the whole-sample exclusion rules, and
checks every sample byte, the index, the filtered meter-year table and the
manifest counts. Rejects constant, byte-identical, out-of-range or dominated
samples.
"""
import hashlib
import json
import os
import sys
import tomllib
from collections import Counter

DATASET_ID = "dataverse_ceew_up_smart_meter_3min_energy_wh_u8"
SERIES_ID = "ceew_meter_interval_energy_wh_u8"
HEADER = b"x_Timestamp,t_kWh,z_Avg Voltage (Volt),z_Avg Current (Amp),y_Freq (Hz),meter"
MISSING = {b"", b"NA", b"N/A", b"NaN", b"nan", b"null", b"NULL", b"None"}
PREFIX = {"bareilly": b"BR", "mathura": b"MH"}


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def wh(tok):
    """Integer-only exact conversion of a kWh decimal token to Wh."""
    tok = tok.strip()
    if tok in MISSING:
        return None
    neg = tok.startswith(b"-")
    if neg or tok.startswith(b"+"):
        tok = tok[1:]
    ip, _, fp = tok.partition(b".")
    if not ip:
        ip = b"0"
    if not ip.isdigit() or (fp and not fp.isdigit()):
        fail(f"non-decimal t_kWh token {tok!r}")
    fp = fp.rstrip(b"0")
    if len(fp) > 3:
        fail(f"t_kWh token {tok!r} off the 0.001 kWh lattice")
    v = int(ip) * 1000 + (int(fp.ljust(3, b"0")) if fp else 0)
    return -v if neg else v


def ts_ok(ts):
    return (len(ts) == 19 and ts[4:5] == b"-" and ts[7:8] == b"-" and ts[10:11] == b" "
            and ts[13:14] == b":" and ts[16:17] == b":"
            and (ts[0:4] + ts[5:7] + ts[8:10] + ts[11:13] + ts[14:16] + ts[17:19]).isdigit())


def blocks(path, district):
    with open(path, "rb") as fh:
        first = fh.readline().rstrip(b"\r\n")
        if first != HEADER:
            fail(f"{path}: header {first!r}")
        order, data = [], {}
        cur = None
        prev = None
        for raw in fh:
            line = raw.rstrip(b"\r\n")
            if not line:
                continue
            parts = line.split(b",")
            if len(parts) != 6:
                fail(f"{path}: {len(parts)} fields in {line[:80]!r}")
            ts, meter = parts[0], parts[5]
            if meter != cur:
                if meter in data:
                    fail(f"{path}: meter {meter!r} not contiguous")
                if not (meter.startswith(PREFIX[district]) and len(meter) == 4 and meter[2:].isdigit()):
                    fail(f"{path}: meter code {meter!r}")
                cur = meter
                order.append(meter)
                data[meter] = {"vals": bytearray(), "big": [], "rows": 0, "missing": 0, "dup": 0,
                               "first": ts, "last": ts}
                prev = None
            d = data[meter]
            if not ts_ok(ts):
                fail(f"{path}: timestamp {ts!r}")
            if prev is not None:
                if ts < prev:
                    fail(f"{path}: {meter!r} timestamp decreases {prev!r} -> {ts!r}")
                if ts == prev:
                    d["dup"] += 1
            prev = ts
            d["rows"] += 1
            d["last"] = ts
            v = wh(parts[1])
            if v is None:
                d["missing"] += 1
                continue
            if 0 <= v <= 255:
                d["vals"].append(v)
            else:
                d["big"].append(v)
                d["vals"].append(0)  # placeholder; sample is excluded anyway
    return [(m.decode(), data[m]) for m in order]


def expected_status(d):
    vals, n = d["vals"], len(d["vals"])
    if n == 0:
        return "empty"
    if any(b < 0 for b in d["big"]):
        return "negative_value"
    if d["big"]:
        return "value_above_255"
    if n < 1000:
        return "fewer_than_1000_values"
    v, c = Counter(vals).most_common(1)[0]
    if c / n >= 0.80:
        return "dominant_value"
    return ""


def main(recipe_dir, data_root):
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ser = series[0]
    for k in ("role", "representation_class", "natural_record_kind", "source_format", "source_field"):
        if not ser.get(k):
            fail(f"manifest series missing {k}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 8, "little"):
        fail("manifest dtype")

    sources = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            sources.append(dict(zip(cols, line.rstrip("\n").split("\t"))))
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)

    index = {}
    with open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) as fh:
        for line in fh:
            r = json.loads(line)
            if r["sample_path"] in index:
                fail(f"duplicate index row {r['sample_path']}")
            index[r["sample_path"]] = r

    table = {}
    with open(os.path.join(data_root, "filtered", DATASET_ID, "meter_years.tsv")) as fh:
        tcols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            r = dict(zip(tcols, line.rstrip("\n").split("\t")))
            table[(r["district"], r["year"], r["meter"])] = r

    expected_paths = set()
    hashes = {}
    total_bytes = 0
    n_meter_years = 0
    reasons = Counter()
    for s in sources:
        path = os.path.join(dl, s["local_name"])
        if os.path.getsize(path) != int(s["size_bytes"]):
            fail(f"{path} size")
        for meter, d in blocks(path, s["district"]):
            n_meter_years += 1
            key = (s["district"], s["year"], meter)
            t = table.get(key)
            if t is None:
                fail(f"meter-year {key} missing from meter_years.tsv")
            reason = expected_status(d)
            if int(t["rows"]) != d["rows"] or int(t["missing"]) != d["missing"] or int(t["dup_ts"]) != d["dup"]:
                fail(f"{key}: row/missing/dup counts differ from build table")
            want_status = "kept" if reason == "" else "excluded"
            if t["status"] != want_status or not t["reason"].startswith(reason):
                fail(f"{key}: build said {t['status']} {t['reason']!r}, verify expects {want_status} {reason!r}")
            name = f"{s['district']}_{s['year']}_{meter}.bin"
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            if reason:
                reasons[reason] += 1
                if os.path.exists(os.path.join(sample_dir, name)) or rel in index:
                    fail(f"excluded meter-year {key} has a sample")
                continue
            expected_paths.add(rel)
            payload = bytes(d["vals"])
            with open(os.path.join(data_root, rel), "rb") as fh:
                got = fh.read()
            if got != payload:
                fail(f"{rel}: bytes differ from independent re-derivation")
            r = index.get(rel)
            if r is None:
                fail(f"{rel} missing from index")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                    "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                    "sample_size_bytes": len(payload), "value_count": len(payload),
                    "min": min(payload), "max": max(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "source_rows": d["rows"], "missing_rows_skipped": d["missing"],
                    "duplicate_timestamps": d["dup"],
                    "first_timestamp": d["first"].decode(), "last_timestamp": d["last"].decode()}
            for k, v in want.items():
                if r.get(k) != v:
                    fail(f"{rel}: index {k}={r.get(k)!r} expected {v!r}")
            if min(payload) == max(payload):
                fail(f"{rel}: constant sample")
            top = Counter(payload).most_common(1)[0][1] / len(payload)
            if top >= 0.80:
                fail(f"{rel}: one value holds {top:.3f}")
            h = r["sha256"]
            if h in hashes:
                fail(f"{rel}: byte-identical to {hashes[h]}")
            hashes[h] = rel
            total_bytes += len(payload)
    if len(table) != n_meter_years:
        fail(f"meter_years.tsv has {len(table)} rows, verify found {n_meter_years}")
    if set(index) != expected_paths:
        fail(f"index/sample set mismatch: {sorted(set(index) ^ expected_paths)[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{n}" for n in os.listdir(sample_dir)}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    n = len(expected_paths)
    if ser["sample_count"] != n or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {n}/{total_bytes}")
    counts = sorted(r["value_count"] for r in index.values())
    median = counts[len(counts) // 2]
    if total_bytes < 100_000 or median < 1000:
        fail(f"below floor: total={total_bytes} median={median}")
    districts = Counter(r["district"] for r in index.values())
    print(f"verify ok: meter_years={n_meter_years} samples={n} total_bytes={total_bytes} "
          f"median_values={median} per_district={dict(districts)} excluded={dict(reasons)}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
