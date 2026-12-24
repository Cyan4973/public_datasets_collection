#!/usr/bin/env python3
"""Independently re-derive and check the revision-size uint32 samples.

Usage: verify_samples.py <DATA_ROOT> <RECIPE_DIR>

Re-parses every raw API response, applies the same policy (keep every
revision that has a 'size', in API order; skip and count revisions without
one; keep size 0), packs the values with struct (build uses array.tobytes)
and compares every sample byte for byte. Revision identity keys for the two
exclusion rules are built here as (Unix seconds via datetime.fromisoformat,
size) instead of build's (ISO string, size). Also checks: continuation-chain
integrity; non-decreasing timestamps inside [2001-01-01, cutoff]; size range
[0, 16 MiB]; >= 1,000 values per sample; non-degeneracy (>= 100 distinct
values, most frequent value < 50% of the sample, max >= 1,000 bytes); index
fields, stored min/max, sha256, uniqueness; manifest sample_count and
total_size_bytes. Both sample-level exclusion rules are recomputed in rank
order; the kept set must equal the index exactly and every pinned page must
be kept or dropped exactly as build_stats.json records.
"""
import collections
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
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=UTC)
FIELDS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
          "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]
MAX_MODE_SHARE = 0.50
MIN_DISTINCT = 100
MIN_MAX_VALUE = 1000


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def seconds(ts):
    dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.utcoffset() != datetime.timedelta(0) or dt.microsecond:
        fail(f"unexpected timestamp {ts!r}")
    return int((dt - EPOCH).total_seconds())


def rederive(path, pageid):
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.endswith(b"\n"):
        fail(f"{path}: truncated")
    lines = raw.decode("utf-8").splitlines()
    vals, keys, no_size = [], [], 0
    prev_t = None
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
        revs = pages[0]["revisions"]
        if not last and len(revs) != 500:
            fail(f"{path}: non-final line {i} has {len(revs)} revisions")
        for r in revs:
            t = seconds(r["timestamp"]) if "timestamp" in r else None
            if t is not None:
                if prev_t is not None and t < prev_t:
                    fail(f"{path}: timestamps decrease at line {i}")
                if not common.MIN_S <= t <= common.CUTOFF_S:
                    fail(f"{path}: timestamp {r['timestamp']} outside [2001-01-01, cutoff]")
                prev_t = t
            if "size" not in r:
                no_size += 1
                continue
            sz = r["size"]
            if not isinstance(sz, int) or isinstance(sz, bool) or sz < 0 or sz > common.MAX_SIZE_BYTES:
                fail(f"{path}: bad size {sz!r}")
            vals.append(sz)
            keys.append((t, sz))
    return vals, keys, no_size


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        manifest = tomllib.load(f)
    pages_path = os.path.join(recipe_dir, "scripts", "pages.tsv")
    with open(pages_path, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != common.PAGES_SHA256:
            fail("pinned pages.tsv sha256 changed")
    pages = common.read_pages(pages_path)
    by_pageid = {p[1]: p for p in pages}
    if len(by_pageid) != len(pages):
        fail("duplicate page ids in pages.tsv")
    with open(os.path.join(data_root, "index", D, "samples.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(l) for l in f]

    derived = {}
    expected_drop = {}
    expected_keep = []
    union = set()
    for rank, pageid, _value, _title in sorted(pages):
        vals, keys, no_size = rederive(
            os.path.join(data_root, "downloads", D, "histories", f"{pageid}.jsonl"), pageid)
        n = len(vals)
        if n < common.MIN_VALUES_PER_PAGE:
            fail(f"page {pageid}: {n} values")
        eq = sum(1 for a, b in zip(keys, keys[1:]) if a == b and a[0] is not None)
        derived[pageid] = (vals, frozenset(k for k in keys if k[0] is not None), no_size)
        if eq / n > 0.05:
            expected_drop[pageid] = ("repeated_import", eq / n)
            continue
        distinct = derived[pageid][1]
        ov = sum(1 for k in distinct if k in union) / len(distinct)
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
            shared = len(derived[pageid][1] & derived[ref][1])
            if shared != d["max_overlap_kept_shared_keys"]:
                fail(f"page {pageid}: recorded shared count with {ref} differs")
    if keep_set | set(expected_drop) != set(by_pageid) or keep_set & set(expected_drop):
        fail("pinned pages are not partitioned into kept and dropped")
    index_ids = [r["source_pageid"] for r in rows]
    if index_ids != expected_keep:
        fail(f"index page ids ({len(index_ids)}) != independently kept pages in rank order ({len(keep_set)})")
    n_rep = sum(1 for r, _ in expected_drop.values() if r == "repeated_import")
    print(f"rules: pinned={len(pages)} kept={len(keep_set)} dropped_repeated_import={n_rep} "
          f"dropped_copied_history={len(expected_drop) - n_rep}")

    sample_dir = os.path.join(data_root, "samples", D, common.SERIES_ID)
    on_disk = set(os.listdir(sample_dir))
    seen_sha = set()
    total_bytes = total_values = 0
    counts = []
    worst_mode = 0.0
    for row in rows:
        for k in FIELDS:
            if k not in row:
                fail(f"index row missing {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (D, common.SERIES_ID, "uint", 32, "little", 4):
            fail(f"bad index fields {row['sample_path']}")
        pageid = row["source_pageid"]
        rank = by_pageid[pageid][0]
        name = f"r{rank:04d}_p{pageid}.bin"
        if row["sample_path"] != f"samples/{D}/{common.SERIES_ID}/{name}":
            fail(f"bad sample_path {row['sample_path']}")
        if row["mostrevisions_rank"] != rank or row["source_title"] != by_pageid[pageid][3]:
            fail(f"page {pageid}: provenance fields")
        on_disk.discard(name)
        with open(os.path.join(data_root, row["sample_path"]), "rb") as f:
            blob = f.read()
        vals, _keys, no_size = derived[pageid]
        n = len(vals)
        if blob != struct.pack(f"<{n}I", *vals):
            fail(f"page {pageid}: sample bytes differ from independent re-derivation")
        if row["value_count"] != n or row["sample_size_bytes"] != len(blob) or len(blob) != 4 * n:
            fail(f"page {pageid}: size fields")
        stored = struct.unpack(f"<{n}I", blob)
        if row["min"] != min(stored) or row["max"] != max(stored):
            fail(f"page {pageid}: min/max")
        if row["revisions_without_size"] != no_size:
            fail(f"page {pageid}: without-size count")
        sha = hashlib.sha256(blob).hexdigest()
        if row["sha256"] != sha or sha in seen_sha:
            fail(f"page {pageid}: sha256 mismatch or duplicate sample")
        seen_sha.add(sha)
        c = collections.Counter(stored)
        mode_share = c.most_common(1)[0][1] / n
        if len(c) < MIN_DISTINCT or mode_share >= MAX_MODE_SHARE or max(stored) < MIN_MAX_VALUE:
            fail(f"page {pageid}: degenerate ({len(c)} distinct, mode share {mode_share:.3f}, max {max(stored)})")
        worst_mode = max(worst_mode, mode_share)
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
          f"max_mode_share={worst_mode:.4f}")


if __name__ == "__main__":
    main()
