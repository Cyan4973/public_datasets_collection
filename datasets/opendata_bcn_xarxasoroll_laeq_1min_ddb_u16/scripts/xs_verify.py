#!/usr/bin/env python3
"""Independently re-derive the noise-network uint16 samples from the local
ZIPs (csv module + datetime.fromisoformat parser, set-based de-duplication,
tuple-key sort) and check bytes, index fields, ingest stats, manifest counts,
retention rules and non-degeneracy. Pure standard library."""
import argparse
import array
import csv
import datetime
import hashlib
import io
import json
import os
import re
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "opendata_bcn_xarxasoroll_laeq_1min_ddb_u16"
SERIES_ID = "laeq_1min_ddb_u16"
UTC = datetime.timezone.utc
REGISTER_FILE = "XarxaSoroll_EquipsMonitor_Soroll.csv"


def fail(msg):
    sys.exit(f"VERIFY FAIL: {msg}")


def parse_level(s):
    """Exact decimal-tenths parse without float: 'ddd' or 'ddd.d' -> int deci-dB."""
    whole, dot, frac = s.partition(".")
    if not (1 <= len(whole) <= 3 and whole.isdigit() and whole.isascii()):
        return None
    if dot:
        if not (len(frac) == 1 and frac.isdigit() and frac.isascii()):
            return None
        return int(whole) * 10 + int(frac)
    return int(whole) * 10


def window(month):
    y, m = int(month[:4]), int(month[5:7])
    start = datetime.datetime(y, m, 1, tzinfo=UTC) - datetime.timedelta(hours=2)
    end = datetime.datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=UTC)
    return int(start.timestamp()), int(end.timestamp())


def rederive(zip_path, member, month):
    lo, hi = window(month)
    per = {}
    bad = {"invalid_format": 0, "out_of_range": 0, "out_of_month": 0}
    bad_id = {}
    rows = 0
    local_mismatch = 0
    utcf = {}
    with zipfile.ZipFile(zip_path) as z:
        with z.open(member) as raw:
            r = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            if next(r) != ["Timestamp_UTC", "Timestamp_local", "Id_Instal", "Nivell_LAeq_1min"]:
                fail(f"{month}: header")
            for rec in r:
                if len(rec) != 4:
                    fail(f"{month}: record {rec!r}")
                rows += 1
                u, loc, iid, lev = rec
                tu = datetime.datetime.fromisoformat(u)
                if tu.tzinfo is None or tu.utcoffset() != datetime.timedelta(0):
                    fail(f"{month}: non-UTC Timestamp_UTC {u}")
                t = int(tu.timestamp())
                tl = datetime.datetime.fromisoformat(loc)
                if int(tl.timestamp()) != t:
                    local_mismatch += 1
                i = int(iid)
                if tl.utcoffset() == datetime.timedelta(0):
                    utcf[i] = utcf.get(i, 0) + 1
                p = per.get(i)
                if p is None:
                    p = per[i] = (array.array("q"), array.array("H"))
                v = parse_level(lev)
                if v is None:
                    bad["invalid_format"] += 1
                elif not (200 <= v <= 1300):
                    bad["out_of_range"] += 1
                elif not (lo <= t < hi):
                    bad["out_of_month"] += 1
                else:
                    p[0].append(t)
                    p[1].append(v)
                    continue
                bad_id[i] = bad_id.get(i, 0) + 1
    if local_mismatch > 0.001 * rows:
        fail(f"{month}: Timestamp_local disagrees with Timestamp_UTC in {local_mismatch} rows")
    out = {}
    for i, (ts, vs) in per.items():
        order = sorted(range(len(ts)), key=lambda k: (ts[k], k))
        seen = set()
        kept_t = []
        kept_v = array.array("H")
        same = conf = 0
        first_val = {}
        for k in order:
            t = ts[k]
            if t in seen:
                if vs[k] == first_val[t]:
                    same += 1
                else:
                    conf += 1
                continue
            seen.add(t)
            first_val[t] = vs[k]
            kept_t.append(t)
            kept_v.append(vs[k])
        out[i] = (kept_t, kept_v, same, conf, len(ts) + bad_id.get(i, 0), bad_id.get(i, 0), utcf.get(i, 0))
    return out, rows, bad, local_mismatch, sum(utcf.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    with open(os.path.join(a.recipe, "manifest.toml"), "rb") as f:
        manifest = tomllib.load(f)
    with open(os.path.join(a.recipe, "sources.tsv"), encoding="utf-8") as f:
        sources = list(csv.DictReader(f, delimiter="\t"))
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        index = [json.loads(l) for l in f if l.strip()]
    with open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json"), encoding="utf-8") as f:
        stats = json.load(f)
    rp = os.path.join(dl, REGISTER_FILE)
    if not os.path.exists(rp):
        fail("installation register missing")
    with open(rp, encoding="utf-8-sig", newline="") as f:
        register = {int(r["Id_Instal"]): r for r in csv.DictReader(f)}

    by_key = {}
    for row in index:
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                        ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(k) != want:
                fail(f"index field {k}={row.get(k)!r} in {row['sample_path']}")
        key = (row["month"], row["id_instal"])
        if key in by_key:
            fail(f"duplicate index key {key}")
        by_key[key] = row
    shas = [r["sha256"] for r in index]
    if len(set(shas)) != len(shas):
        fail("two emitted samples share a sha256")

    expected_keys = set()
    total_vals = 0
    for s in sources:
        month = s["month"]
        derived, rows, bad, lm, nutc = rederive(os.path.join(dl, s["filename"]), s["member"], month)
        ms = stats["months"][month]
        if ms["rows"] != rows or ms["invalid"] != bad or ms["installations_seen"] != len(derived):
            fail(f"{month}: stats rows/invalid/installations mismatch {ms['rows']}/{ms['invalid']} vs {rows}/{bad}")
        if ms["local_ts_utc_form_rows"] != nutc:
            fail(f"{month}: local_ts_utc_form_rows {ms['local_ts_utc_form_rows']} vs {nutc}")
        if sum(bad.values()) > 0.005 * rows:
            fail(f"{month}: invalid share too high")
        short, const, stuck, coloc, ident = [], [], [], [], []
        same_m = conf_m = 0
        sha_seen = {}
        passing = {}
        for i in sorted(derived):
            kt, kv, same, conf, nsrc, nbad, nutc_i = derived[i]
            same_m += same
            conf_m += conf
            n = len(kv)
            if n < 1000:
                short.append([i, n])
                continue
            hist = {}
            for v in kv:
                hist[v] = hist.get(v, 0) + 1
            if len(hist) < 2:
                const.append([i, n])
                continue
            top = max(hist.values())
            if top >= 0.5 * n:
                stuck.append([i, n, round(top / n, 4)])
                continue
            passing[i] = (hist, top)
        # co-location rule, re-implemented: longest-first greedy over
        # installations sharing register coordinates
        by_point = {}
        for i in passing:
            reg = register.get(i)
            if reg is not None:
                by_point.setdefault((reg["Latitud"], reg["Longitud"]), []).append(i)
        dropped_coloc = set()
        for pt, ids in by_point.items():
            ids.sort(key=lambda i: (-len(derived[i][1]), i))
            winners = []
            for i in ids:
                t0, t1 = derived[i][0][0], derived[i][0][-1]
                span = max(1, t1 - t0)
                for w in winners:
                    w0, w1 = derived[w][0][0], derived[w][0][-1]
                    ov = min(t1, w1) - max(t0, w0)
                    if ov >= 0.5 * span:
                        coloc.append([i, w, round(ov / span, 4)])
                        dropped_coloc.add(i)
                        break
                else:
                    winners.append(i)
        coloc.sort()
        for i in sorted(passing):
            if i in dropped_coloc:
                continue
            kt, kv, same, conf, nsrc, nbad, nutc_i = derived[i]
            n = len(kv)
            hist, top = passing[i]
            payload = struct.pack(f"<{n}H", *kv)
            sha = hashlib.sha256(payload).hexdigest()
            if sha in sha_seen:
                ident.append([i, sha_seen[sha]])
                continue
            sha_seen[sha] = i
            key = (month, i)
            expected_keys.add(key)
            row = by_key.get(key)
            if row is None:
                fail(f"missing sample for {key}")
            with open(os.path.join(root, row["sample_path"]), "rb") as f:
                disk = f.read()
            if disk != payload:
                fail(f"byte mismatch {row['sample_path']}")
            checks = {
                "value_count": n, "sample_size_bytes": 2 * n, "sha256": sha,
                "first_utc": kt[0], "last_utc": kt[-1], "min": min(kv), "max": max(kv),
                "distinct_values": len(hist), "dup_timestamps_same_value": same,
                "dup_timestamps_conflicting_value": conf, "rows_in_source": nsrc,
                "rows_dropped_invalid": nbad, "local_ts_utc_form_rows": nutc_i,
            }
            for k, want in checks.items():
                if row[k] != want:
                    fail(f"{key}: index {k}={row[k]!r} expected {want!r}")
            gaps = sum(1 for k in range(1, n) if kt[k] - kt[k - 1] > 90)
            if row["gaps_over_90s"] != gaps:
                fail(f"{key}: gaps {row['gaps_over_90s']} vs {gaps}")
            if not (200 <= row["min"] < row["max"] <= 1300):
                fail(f"{key}: degenerate or out-of-range values")
            reg = register.get(i)
            if (reg["Font"] if reg else None) != row["register_font"]:
                fail(f"{key}: register annotation mismatch")
            total_vals += n
        for name, got in (("dropped_short", short), ("dropped_constant", const),
                          ("dropped_stuck", stuck), ("dropped_colocated", coloc),
                          ("dropped_identical", ident)):
            if ms[name] != got:
                fail(f"{month}: {name} mismatch {ms[name]} vs {got}")
        if ms["dup_timestamps_same_value"] != same_m or ms["dup_timestamps_conflicting_value"] != conf_m:
            fail(f"{month}: duplicate-timestamp counts mismatch")
        print(f"{month}: ok rows={rows} retained={len(sha_seen)} short={len(short)} stuck={len(stuck)} "
              f"colocated={len(coloc)} identical={len(ident)} invalid={bad} dup_same={same_m} dup_conflict={conf_m} "
              f"local_mismatch={lm}", flush=True)

    if set(by_key) != expected_keys:
        fail(f"index has extra samples: {sorted(set(by_key) - expected_keys)[:5]}")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in index):
        fail("sample directory contents differ from index")
    total_bytes = 2 * total_vals
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest must declare exactly one laeq series")
    if ser[0]["sample_count"] != len(index) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest counts {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} vs realized {len(index)}/{total_bytes}")
    vc = sorted(r["value_count"] for r in index)
    median = vc[len(vc) // 2]
    if len(index) < 50 or median < 1000 or total_vals < 10000:
        fail(f"floor: samples={len(index)} median={median} values={total_vals}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"VERIFY OK samples={len(index)} values={total_vals} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
