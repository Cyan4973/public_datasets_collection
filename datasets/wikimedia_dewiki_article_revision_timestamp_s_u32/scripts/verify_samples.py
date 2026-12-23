#!/usr/bin/env python3
"""Independently re-derive and check the revision-timestamp uint32 samples.

Usage: verify_samples.py <DATA_ROOT> <RECIPE_DIR>

Re-parses every raw API response with datetime.fromisoformat (a different
conversion path from build's calendar.timegm), applies the same policy
(keep every revision with a timestamp, skip and count hidden ones), and
checks each sample byte-for-byte, plus: continuation-chain integrity,
non-decreasing order, range [2001-01-01, cutoff], >= 1,000 values per
sample, non-degeneracy (>= 90% distinct values, <= 5% equal-consecutive,
span >= 30 days), index fields, stored min/max, sha256, uniqueness, and
manifest sample_count/total_size_bytes. Both sample-level exclusion rules
(repeated_import, copied_history) are recomputed independently in rank
order; the kept set must equal the index exactly and every pinned page must
be either kept or dropped exactly as build_stats.json records.
"""
import array
import datetime
import hashlib
import json
import os
import struct
import sys
import tomllib

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

D = common.DATASET_ID
UTC = datetime.timezone.utc
FIELDS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
          "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def seconds(ts):
    dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.utcoffset() != datetime.timedelta(0) or dt.microsecond:
        fail(f"unexpected timestamp {ts!r}")
    return int((dt - datetime.datetime(1970, 1, 1, tzinfo=UTC)).total_seconds())


def rederive(path, pageid):
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.endswith(b"\n"):
        fail(f"{path}: truncated")
    lines = raw.decode("utf-8").splitlines()
    vals, hidden = [], 0
    for i, line in enumerate(lines):
        d = json.loads(line)
        if "error" in d or "warnings" in d:
            fail(f"{path}: error/warnings in line {i}")
        pages = d["query"]["pages"]
        if len(pages) != 1 or pages[0].get("pageid") != pageid or pages[0].get("ns") != 0:
            fail(f"{path}: bad page block in line {i}")
        last = i == len(lines) - 1
        if last != ("continue" not in d):
            fail(f"{path}: continuation chain inconsistent at line {i}")
        if last and d.get("batchcomplete") is not True:
            fail(f"{path}: last line not batchcomplete")
        for r in pages[0]["revisions"]:
            if "timestamp" in r:
                vals.append(seconds(r["timestamp"]))
            else:
                hidden += 1
    return vals, hidden


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        manifest = tomllib.load(f)
    pages = common.read_pages(os.path.join(recipe_dir, "scripts", "pages.tsv"))
    by_pageid = {p[1]: p for p in pages}
    if len(by_pageid) != len(pages):
        fail("duplicate page ids in pages.tsv")
    idx_path = os.path.join(data_root, "index", D, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        rows = [json.loads(l) for l in f]
    # Independently re-derive every pinned page and recompute both
    # sample-level exclusion rules in ascending rank order.
    derived = {}
    expected_drop = {}
    expected_keep = []
    union = set()
    for rank, pageid, _value, _title in sorted(pages):
        vals, hidden = rederive(os.path.join(data_root, "downloads", D, "histories", f"{pageid}.jsonl"), pageid)
        derived[pageid] = (array.array("I", vals), hidden)
        n = len(vals)
        if n < common.MIN_VALUES_PER_PAGE:
            fail(f"page {pageid}: {n} values")
        eq = sum(1 for a, b in zip(vals, vals[1:]) if a == b)
        if eq / n > 0.05:
            expected_drop[pageid] = ("repeated_import", eq / n)
            continue
        distinct = frozenset(vals)
        ov = sum(1 for t in distinct if t in union) / len(distinct)
        if ov >= 0.20:
            expected_drop[pageid] = ("copied_history", ov)
            continue
        union.update(distinct)
        expected_keep.append(pageid)
    del union
    with open(os.path.join(data_root, "filtered", D, "build_stats.json"), encoding="utf-8") as f:
        build_stats = json.load(f)
    recorded = {}
    for d in build_stats["dropped"]:
        if d["pageid"] in recorded:
            fail(f"page {d['pageid']} recorded as dropped twice")
        recorded[d["pageid"]] = d
    if set(recorded) != set(expected_drop):
        fail(f"dropped set mismatch: build-only {sorted(set(recorded) - set(expected_drop))[:5]}, "
             f"verify-only {sorted(set(expected_drop) - set(recorded))[:5]}")
    keep_set = set(expected_keep)
    for pageid, (rule, frac) in expected_drop.items():
        d = recorded[pageid]
        if d["rule"] != rule or d["rank"] != by_pageid[pageid][0]:
            fail(f"page {pageid}: recorded rule/rank {d['rule']}/{d['rank']} != {rule}")
        key = "eq_fraction" if rule == "repeated_import" else "overlap_fraction"
        if abs(d[key] - frac) > 1e-6:
            fail(f"page {pageid}: recorded {key} {d[key]} != {frac}")
        if rule == "copied_history":
            ref = d["max_overlap_kept_pageid"]
            if ref not in keep_set or by_pageid[ref][0] != d["max_overlap_kept_rank"] \
                    or by_pageid[ref][0] >= by_pageid[pageid][0]:
                fail(f"page {pageid}: bad max-overlap reference {ref}")
            shared = len(set(derived[pageid][0]) & set(derived[ref][0]))
            if shared != d["max_overlap_kept_shared_values"]:
                fail(f"page {pageid}: recorded shared count with {ref} differs")
    if keep_set | set(expected_drop) != set(by_pageid) or keep_set & set(expected_drop):
        fail("pinned pages are not partitioned into kept and dropped")
    index_ids = [r["source_pageid"] for r in rows]
    if len(index_ids) != len(set(index_ids)) or set(index_ids) != keep_set:
        fail(f"index page ids ({len(index_ids)}) != independently kept set ({len(keep_set)})")
    if index_ids != expected_keep:
        fail("index is not in ascending rank order of kept pages")
    n_rep = sum(1 for r, _ in expected_drop.values() if r == "repeated_import")
    print(f"rules: pinned={len(pages)} kept={len(keep_set)} dropped_repeated_import={n_rep} "
          f"dropped_copied_history={len(expected_drop) - n_rep}")
    sample_dir = os.path.join(data_root, "samples", D, common.SERIES_ID)
    on_disk = set(os.listdir(sample_dir))
    seen_pages, seen_sha = set(), set()
    total_bytes = total_values = 0
    counts = []
    min_distinct_frac = 1.0
    for row in rows:
        for k in FIELDS:
            if k not in row:
                fail(f"index row missing {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (D, common.SERIES_ID, "uint", 32, "little", 4):
            fail(f"bad index fields {row['sample_path']}")
        pageid = row["source_pageid"]
        if pageid not in by_pageid or pageid in seen_pages:
            fail(f"unexpected or duplicate page {pageid}")
        seen_pages.add(pageid)
        rank = by_pageid[pageid][0]
        name = f"r{rank:04d}_p{pageid}.bin"
        if row["sample_path"] != f"samples/{D}/{common.SERIES_ID}/{name}":
            fail(f"bad sample_path {row['sample_path']}")
        on_disk.discard(name)
        with open(os.path.join(data_root, row["sample_path"]), "rb") as f:
            blob = f.read()
        vals, hidden = derived[pageid]
        n = len(vals)
        if any(vals[i] < vals[i - 1] for i in range(1, n)):
            fail(f"page {pageid}: not non-decreasing")
        if vals[0] < common.MIN_S or vals[-1] > common.CUTOFF_S:
            fail(f"page {pageid}: out of range")
        expect = vals.tobytes() if sys.byteorder == "little" else struct.pack(f"<{n}I", *vals)
        if blob != expect:
            fail(f"page {pageid}: sample bytes differ from independent re-derivation")
        stored = struct.unpack(f"<{n}I", blob)
        if row["value_count"] != n or row["sample_size_bytes"] != len(blob) or len(blob) != 4 * n:
            fail(f"page {pageid}: size fields")
        if row["min"] != min(stored) or row["max"] != max(stored):
            fail(f"page {pageid}: min/max")
        if row["revisions_without_timestamp"] != hidden:
            fail(f"page {pageid}: hidden count")
        sha = hashlib.sha256(blob).hexdigest()
        if row["sha256"] != sha or sha in seen_sha:
            fail(f"page {pageid}: sha256 mismatch or duplicate sample")
        seen_sha.add(sha)
        distinct = len(set(stored))
        eqc = sum(1 for a, b in zip(stored, stored[1:]) if a == b)
        if distinct < 0.9 * n or eqc > 0.05 * n or stored[-1] - stored[0] < 30 * 86400:
            fail(f"page {pageid}: degenerate ({distinct} distinct, {eqc} equal-consecutive of {n}, "
                 f"span {stored[-1] - stored[0]} s)")
        min_distinct_frac = min(min_distinct_frac, distinct / n)
        total_bytes += len(blob)
        total_values += n
        counts.append(n)
    if on_disk:
        fail(f"stray sample files: {sorted(on_disk)[:5]}")
    (series,) = [s for s in manifest["series"] if s["id"] == common.SERIES_ID]
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median} "
          f"min_distinct_frac={min_distinct_frac:.4f}")


if __name__ == "__main__":
    main()
