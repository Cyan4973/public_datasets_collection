#!/usr/bin/env python3
"""Independent verifier for opendata_bcn_trams_traffic_state_u8.

Re-parses every pinned monthly CSV with the csv module (text mode, separate
code path from the build's byte splitter), regroups rows per idTram, stably
sorts by the 'data' timestamp string, re-applies the five-step retention rule
(no-data >= 80%, < 1,000 values, minority share < 1%, exact duplicate of a
kept same-month section, <= 1% differing positions from a kept same-month
section; idTram ascending) and checks that exactly the same samples exist with
identical bytes, plus index fields, ingest_stats counts, manifest counts,
non-degeneracy, global sha256 uniqueness and pairwise same-month distance.
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import tomllib
from collections import defaultdict

DATASET_ID = "opendata_bcn_trams_traffic_state_u8"
SERIES_ID = "estat_actual_u8"
MIN_VALUES = 1000
MAX_ZERO_SHARE = 0.80
LOW_ACTIVITY = 0.01
NEAR_FRACTION = 0.01
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
            "endianness", "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    raise SystemExit("FATAL: " + msg)


def load_sources(recipe):
    with open(os.path.join(recipe, "sources.tsv"), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def second_and_rest(data):
    """Share of values in codes 1..6 that are not the most frequent valid code."""
    counts = [0] * 7
    for v, c in enumerate(bytes(range(7))):
        counts[v] = data.count(c)
    valid = counts[1:]
    return (sum(valid) - max(valid)) / len(data)


def positions_differing(a, b):
    n = len(a)
    xa = int.from_bytes(a, "little") ^ int.from_bytes(b, "little")
    return n - xa.to_bytes(n, "little").count(0)


def derive_month(path):
    groups = defaultdict(list)
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != ["idTram", "data", "estatActual", "estatPrevist"]:
            fail(f"{path}: header {header}")
        for rec in reader:
            if len(rec) != 4:
                fail(f"{path}:{reader.line_num}: {rec}")
            sid, ts, act, prev = rec
            if act not in ("0", "1", "2", "3", "4", "5", "6") or prev not in ("0", "1", "2", "3", "4", "5", "6"):
                fail(f"{path}:{reader.line_num}: code outside 0..6: {rec}")
            if len(ts) != 14 or not ts.isdigit():
                fail(f"{path}:{reader.line_num}: bad timestamp {ts!r}")
            groups[int(sid)].append((ts, ord(act) - 48))
    out = {}
    for sid, items in groups.items():
        items.sort(key=lambda t: t[0])  # stable: ties keep file order
        out[sid] = (items[0][0], items[-1][0], bytes(v for _, v in items))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = args.data_root

    with open(os.path.join(args.recipe, "manifest.toml"), "rb") as f:
        manifest = tomllib.load(f)
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id mismatch")
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if [s["id"] for s in primaries] != [SERIES_ID]:
        fail(f"unexpected primary series {[s['id'] for s in primaries]}")
    mseries = primaries[0]

    index = {}
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            for k in REQUIRED:
                if k not in rec:
                    fail(f"index record missing {k}: {rec}")
            if (rec["dataset_id"], rec["series_id"], rec["numeric_kind"], rec["bit_width"],
                    rec["endianness"], rec["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
                fail(f"index record type fields wrong: {rec}")
            if rec["sample_path"] in index:
                fail(f"duplicate index path {rec['sample_path']}")
            index[rec["sample_path"]] = rec

    expected = {}
    reasons = ("dropped_mostly_no_data", "dropped_short", "dropped_low_activity",
               "dropped_duplicate", "dropped_near_duplicate")
    dropped = {r: 0 for r in reasons}
    with open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json"), encoding="utf-8") as f:
        ingest = {m["month"]: m for m in json.load(f)["months"]}
    seen = 0
    global_hist = [0] * 7
    for src in load_sources(args.recipe):
        month = src["month"]
        path = os.path.join(root, "downloads", DATASET_ID, src["filename"])
        if os.path.getsize(path) != int(src["size_bytes"]):
            fail(f"size mismatch {path}")
        derived = derive_month(path)
        seen += len(derived)
        mcount = {r: 0 for r in reasons}
        dup_pairs, near_pairs = [], []
        retained = []  # (sid, data)
        for sid in sorted(derived):
            first, last, data = derived[sid]
            n = len(data)
            if data.count(0) * 5 >= n * 4:  # code-0 share >= 0.80
                mcount["dropped_mostly_no_data"] += 1
                continue
            if n < MIN_VALUES:
                mcount["dropped_short"] += 1
                continue
            if second_and_rest(data) < LOW_ACTIVITY:
                mcount["dropped_low_activity"] += 1
                continue
            same = [k for k, d in retained if d == data]
            if same:
                mcount["dropped_duplicate"] += 1
                dup_pairs.append([sid, same[0]])
                continue
            near = [k for k, d in retained
                    if len(d) == n and positions_differing(d, data) <= NEAR_FRACTION * n]
            if near:
                mcount["dropped_near_duplicate"] += 1
                near_pairs.append([sid, near[0]])
                continue
            retained.append((sid, data))
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, month, f"tram_{sid:04d}.bin")
            expected[rel] = (month, sid, first, last, data)
        ms = ingest.get(month)
        if ms is None:
            fail(f"ingest_stats has no month {month}")
        for r in reasons:
            if ms.get(r) != mcount[r]:
                fail(f"{month}: ingest_stats {r}={ms.get(r)} but re-derived {mcount[r]}")
            dropped[r] += mcount[r]
        if ms.get("duplicate_pairs") != dup_pairs or ms.get("near_duplicate_pairs") != near_pairs:
            fail(f"{month}: ingest_stats duplicate/near-duplicate pairs differ from re-derivation")
        if ms.get("retained") != len(retained) or ms.get("sections_seen") != len(derived):
            fail(f"{month}: ingest_stats retained/sections_seen mismatch")
        print(f"month={month} sections={len(derived)} expected_retained={len(retained)} "
              f"drops={json.dumps(mcount)}", flush=True)
        del derived

    if set(expected) != set(index):
        missing = sorted(set(expected) - set(index))[:5]
        extra = sorted(set(index) - set(expected))[:5]
        fail(f"sample set mismatch: missing={missing} extra={extra}")

    on_disk = set()
    sdir = os.path.join(root, "samples", DATASET_ID)
    for dp, _, fns in os.walk(sdir):
        for fn in fns:
            on_disk.add(os.path.relpath(os.path.join(dp, fn), root))
    if on_disk != set(expected):
        fail(f"stray or missing files under samples/: {sorted(on_disk ^ set(expected))[:5]}")

    total_bytes = 0
    lengths = []
    for rel, (month, sid, first, last, data) in sorted(expected.items()):
        rec = index[rel]
        with open(os.path.join(root, rel), "rb") as f:
            disk = f.read()
        if disk != data:
            fail(f"bytes differ from independent derivation: {rel}")
        n = len(data)
        zshare = data.count(0) / n
        checks = {
            "value_count": n, "sample_size_bytes": n, "month": month, "id_tram": sid,
            "first_data": first, "last_data": last, "min": min(data), "max": max(data),
            "sha256": hashlib.sha256(data).hexdigest(), "zero_share": round(zshare, 6),
        }
        for k, v in checks.items():
            if rec.get(k) != v:
                fail(f"index field {k} for {rel}: {rec.get(k)!r} != {v!r}")
        if (max(data) > 6 or len(set(data)) < 2 or zshare >= MAX_ZERO_SHARE
                or second_and_rest(data) < LOW_ACTIVITY):
            fail(f"degenerate, low-activity or out-of-codebook sample {rel}")
        for v in range(7):
            global_hist[v] += data.count(v)
        total_bytes += n
        lengths.append(n)

    # Global distinctness: no two emitted samples share a sha256, and no two
    # same-month emitted samples differ in <= 1% of positions.
    sha_seen = {}
    by_month = defaultdict(list)
    for rel, (month, sid, first, last, data) in sorted(expected.items()):
        h = hashlib.sha256(data).hexdigest()
        if h in sha_seen:
            fail(f"identical emitted samples {sha_seen[h]} and {rel}")
        sha_seen[h] = rel
        by_month[month].append((rel, data))
    pairs_checked = 0
    for month, items in by_month.items():
        for i in range(len(items)):
            ri, di = items[i]
            for j in range(i + 1, len(items)):
                rj, dj = items[j]
                if len(di) == len(dj):
                    pairs_checked += 1
                    if positions_differing(di, dj) <= NEAR_FRACTION * len(di):
                        fail(f"near-duplicate emitted samples {ri} and {rj}")

    count = len(expected)
    if count != mseries["sample_count"] or total_bytes != mseries["total_size_bytes"]:
        fail(f"manifest counts sample_count={mseries['sample_count']} total_size_bytes="
             f"{mseries['total_size_bytes']} but realized {count} / {total_bytes}")
    if total_bytes < 100_000:
        fail("below repository floor")
    lengths.sort()
    median = lengths[len(lengths) // 2]
    if median < 1000:
        fail(f"median sample length {median} < 1000")
    nonzero_codes = sum(1 for v in range(1, 7) if global_hist[v] > 0)
    if nonzero_codes < 5:
        fail(f"only {nonzero_codes} distinct traffic-state codes 1..6 present")
    mode_share = max(global_hist) / total_bytes
    print(f"verified samples={count} bytes={total_bytes} median_len={median} "
          f"section_months_seen={seen} dropped={json.dumps(dropped)} "
          f"same_month_pairs_checked={pairs_checked} "
          f"code_hist={global_hist} mode_share={mode_share:.3f}")


if __name__ == "__main__":
    sys.exit(main())
