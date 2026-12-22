#!/usr/bin/env python3
"""Independent verification for faostat_qcl_country_livestock_stocks_head_u32.

Re-derives every sample from the local zip WITHOUT the csv module (bytes
lines + anchored regex), applies the same row policy constants, and checks
sample bytes, index fields, degeneracy, manifest totals and repository floors.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import statistics
import struct
import sys
import tomllib
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import policy as P  # noqa: E402

LINE_RX = re.compile(
    rb'^"(\d+)","\'?(\d*)","([^"]*)","(\d+)","\'?([^"]*)","([^"]*)","(\d+)","([^"]*)",'
    rb'"(\d+)","(\d+)","([^"]*)",(?:"([^"]*)")?,"([^"]*)",(.*?)\r?\n?$')
VALUE_RX = re.compile(rb"^(\d+)(?:\.0+)?$")
MARK = b',"5111","'


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def rederive(zip_path):
    recs = []
    seen = set()
    with zipfile.ZipFile(zip_path) as zf:
        with zf.open(P.CSV_MEMBER) as fh:
            first = fh.readline()
            if first.rstrip(b"\r\n").decode(P.CSV_ENCODING) != ",".join(P.HEADER):
                fail("header mismatch")
            for ln, line in enumerate(fh, 2):
                if MARK not in line:
                    continue
                m = LINE_RX.match(line)
                if not m:
                    fail(f"line {ln}: unparsable 5111 line {line[:200]!r}")
                g = m.groups()
                if g[6] != b"5111":
                    continue  # marker matched another field
                if g[7] != b"Stocks" or g[10] != b"An" or g[8] != g[9]:
                    fail(f"line {ln}: 5111 element/unit/year mismatch")
                raw = g[11]
                if raw is None or raw == b"":
                    v = None
                else:
                    vm = VALUE_RX.match(raw)
                    if not vm:
                        fail(f"line {ln}: non-integer value {raw!r}")
                    v = int(vm.group(1))
                    if v > P.U32_MAX:
                        fail(f"line {ln}: value >= 2^32")
                key = (g[0], g[3], g[9])
                if key in seen:
                    fail(f"line {ln}: duplicate (area,item,year) {key}")
                seen.add(key)
                recs.append({"area": g[0].decode(), "item": g[3].decode(),
                             "year": g[9].decode(), "value": v,
                             "flag": g[12].decode(P.CSV_ENCODING)})
    return recs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()

    recs = rederive(a.zip)
    kept, stats = P.select(recs)
    print(f"rows_5111={stats['rows_5111']} kept={stats['kept']} aggregate_items={stats['dropped_aggregate_item']} "
          f"regions={stats['dropped_region_area']} missing={stats['dropped_missing']} "
          f"parent_dropped={stats['dropped_parent_area']} parent_kept={stats['kept_parent_area']}")

    # Composite check: dropped China (351) rows should equal the sum of parts.
    vals = {(r["area"], r["item"], r["year"]): r["value"] for r in recs if r["value"] is not None}
    tot = ok = 0
    for (ar, it, yr), v in vals.items():
        if ar != "351":
            continue
        parts = [vals.get((p, it, yr)) for p in P.PARENT_AREAS["351"]]
        if all(x is None for x in parts):
            continue
        tot += 1
        s = sum(x for x in parts if x is not None)
        ok += abs(s - v) <= max(1, v // 200)
    print(f"china_composite_check equal_within_0.5pct={ok}/{tot}")
    if tot and ok < 0.5 * tot:
        fail("China (351) does not behave as the sum of its parts; review PARENT_AREAS")

    by_year = collections.OrderedDict((str(y), []) for y in range(P.FIRST_YEAR, P.LAST_YEAR + 1))
    for r in kept:
        by_year[r["year"]].append(r)

    out_dir = os.path.join(a.data_root, "samples", P.DATASET_ID, P.SERIES_ID)
    idx_path = os.path.join(a.data_root, "index", P.DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(x) for x in fh if x.strip()]
    if len(index) != len(by_year):
        fail(f"index has {len(index)} rows, expected {len(by_year)}")
    on_disk = sorted(f for f in os.listdir(out_dir))
    want_names = sorted(P.sample_name(y) for y in by_year)
    if on_disk != want_names:
        fail(f"sample files differ: extra={set(on_disk) - set(want_names)} missing={set(want_names) - set(on_disk)}")

    counts = []
    shas = set()
    total_bytes = 0
    for row, (year, rs) in zip(index, by_year.items()):
        name = P.sample_name(year)
        v = [r["value"] for r in rs]
        blob = struct.pack(f"<{len(v)}I", *v)
        path = os.path.join(out_dir, name)
        with open(path, "rb") as fh:
            disk = fh.read()
        if disk != blob:
            fail(f"{name}: bytes differ from re-derivation")
        sha = hashlib.sha256(blob).hexdigest()
        if sha in shas:
            fail(f"{name}: duplicate sample")
        shas.add(sha)
        exp = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID,
            "sample_path": f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(blob),
            "value_count": len(v), "year": int(year), "min": min(v), "max": max(v),
            "zeros": v.count(0), "gt_65535": sum(1 for x in v if x > 0xFFFF),
            "distinct": len(set(v)), "sha256": sha,
            "flags": dict(sorted(collections.Counter(r["flag"] for r in rs).items())),
        }
        for k, e in exp.items():
            if row.get(k) != e:
                fail(f"{name}: index field {k}={row.get(k)!r}, expected {e!r}")
        # Degeneracy.
        if len(v) < P.MIN_SAMPLE_VALUES:
            fail(f"{name}: only {len(v)} values")
        if len(set(v)) < P.MIN_DISTINCT:
            fail(f"{name}: only {len(set(v))} distinct values")
        top = collections.Counter(v).most_common(1)[0][1]
        if top >= 0.5 * len(v):
            fail(f"{name}: one value fills {top}/{len(v)}")
        if exp["gt_65535"] < 0.01 * len(v):
            fail(f"{name}: fewer than 1% of values above 65535")
        counts.append(len(v))
        total_bytes += len(blob)
        print(f"{name} values={len(v)} distinct={len(set(v))} max={max(v)} zeros={exp['zeros']} gt65535={exp['gt_65535']} flags={exp['flags']}")

    med = statistics.median(counts)
    print(f"samples={len(counts)} values={sum(counts)} bytes={total_bytes} median={med} min={min(counts)} max={max(counts)}")
    if med < P.MEDIAN_SAMPLE_VALUES:
        fail(f"median sample size {med} < {P.MEDIAN_SAMPLE_VALUES}")
    if sum(counts) < 10000 and total_bytes < 100000:
        fail("below aggregate floor")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != P.SERIES_ID:
        fail("manifest must declare exactly one primary series")
    if prim[0]["sample_count"] != len(counts) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {len(counts)}/{total_bytes}")
    print("verify_ok")


if __name__ == "__main__":
    main()
