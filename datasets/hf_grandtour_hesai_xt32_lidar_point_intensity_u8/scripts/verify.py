#!/usr/bin/env python3
"""Independent verification of the built Hesai XT32 intensity samples.

Usage: verify.py <data_root> <recipe_dir>

Re-decodes every fetched member and re-derives every sweep through a path
separate from build.py:
- the sweep length is taken from hesai_points/time (index of the first zero
  timestamp in the row, everything after it zero) and must equal the
  hesai_points/valid count;
- the intensity row beyond that length must be zero bytes;
- the stored uint8 values, widened back to float32 with array('f', ...), must
  equal the source float32 values exactly (proves integral 0..255, lossless);
- the same exclusion rules as build.py are re-applied, the index must cover
  exactly the passing sweeps (no silent drops), sample files must be
  byte-identical, non-constant and pairwise distinct;
- index schema, min/max, and manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import array
import hashlib
import json
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hz_zarr as hz  # noqa: E402
from derive import load_targets, member_payload  # noqa: E402

DATASET_ID = "hf_grandtour_hesai_xt32_lidar_point_intensity_u8"
SERIES_ID = "hesai_xt32_point_intensity_u8"
MIN_VALUES = 1000
MAX_MODAL_FRACTION = 0.80
MIN_DISTINCT = 16
W = 69000
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def time_length(tb: bytes) -> int:
    q = array.array("Q")
    q.frombytes(tb)
    try:
        n = q.index(0)
    except ValueError:
        return len(q)
    tail = tb[n * 8:]
    if tail.count(0) != len(tail):
        fail("time row has non-zero values after its first zero (padding rule broken)")
    return n


def main() -> None:
    data_root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    ddir = data_root / "downloads" / DATASET_ID
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    by_path = {}
    for r in rows:
        missing = REQUIRED - r.keys()
        if missing:
            fail(f"index row lacks {sorted(missing)}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"bad index schema in {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate sample {r['sample_path']}")
        by_path[r["sample_path"]] = r
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(data_root)) for p in sample_dir.glob("*.bin")}
    if on_disk != set(by_path):
        fail(f"sample files and index differ: {sorted(on_disk ^ set(by_path))[:5]}")

    _missions, targets, _skipped = load_targets(recipe / "missions.tsv", ddir)
    expected, digests = set(), set()
    excluded = 0
    zero_total = value_total = 0
    for t in targets:
        za = t["zarrays"]
        ci, ct, cv = (hz.check_zarray(a, za[a]) for a in ("intensity", "time", "valid"))
        lo, hi = t["rows"]
        members = {m["member"]: m for m in t["members"]}
        inten = hz.decode_chunk(member_payload(ddir, t, members[f"hesai_points/intensity/{t['intensity_chunk']}.0"]), ci)
        valid = array.array("I")
        valid.frombytes(hz.decode_valid(member_payload(ddir, t, members["hesai_points/valid/0.0"]), cv))
        tchunks = {}
        for g in range(lo, hi):
            tc = g // ct["chunk_rows"]
            if tc not in tchunks:
                tchunks.clear()
                tchunks[tc] = hz.decode_chunk(member_payload(ddir, t, members[f"hesai_points/time/{tc}.0"]), ct)
            tr = g - tc * ct["chunk_rows"]
            n = time_length(tchunks[tc][tr * W * 8:(tr + 1) * W * 8])
            if n != valid[g]:
                fail(f"{t['mission']} sweep {g}: time length {n} != valid count {valid[g]}")
            ib = inten[(g - lo) * W * 4:(g - lo + 1) * W * 4]
            if ib[n * 4:].count(0) != (W - n) * 4:
                fail(f"{t['mission']} sweep {g}: non-zero intensity padding")
            src = array.array("f")
            src.frombytes(ib[:n * 4])
            p = f"samples/{DATASET_ID}/{SERIES_ID}/{t['mission']}_sweep{g:05d}.bin"
            why = None
            data = (data_root / p).read_bytes() if p in by_path else None
            if n < MIN_VALUES:
                why = "below_min_values"
            else:
                # value histogram straight from the source floats (independent of the sample file)
                cnt = Counter(src)
                if cnt.most_common(1)[0][1] / n >= MAX_MODAL_FRACTION:
                    why = "fill_like_modal_fraction"
                elif len(cnt) < MIN_DISTINCT:
                    why = "degenerate_low_cardinality"
            if why:
                excluded += 1
                if p in by_path:
                    fail(f"{p} should have been excluded ({why})")
                continue
            if p not in by_path:
                fail(f"{t['mission']} sweep {g} passes the rules but has no sample")
            expected.add(p)
            r = by_path[p]
            if len(data) != n or r["value_count"] != n or r["sample_size_bytes"] != n:
                fail(f"{p}: length {len(data)} / index {r['value_count']} != sweep length {n}")
            if array.array("f", array.array("B", data)) != src:
                fail(f"{p}: uint8 values do not reproduce the source float32 intensities exactly")
            if hashlib.sha256(data).hexdigest() != r["sha256"]:
                fail(f"{p}: sha256 mismatch with index")
            lo_v, hi_v = min(cnt), max(cnt)
            if lo_v == hi_v:
                fail(f"{p} is constant")
            if (lo_v, hi_v) != (r["min"], r["max"]):
                fail(f"{p}: min/max mismatch with index")
            d = hashlib.sha256(data).digest()
            if d in digests:
                fail(f"{p} duplicates another sample byte-for-byte")
            digests.add(d)
            zero_total += cnt.get(0, 0)
            value_total += n
    if expected != set(by_path):
        fail("index lists samples that do not correspond to a passing sweep")

    man = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    total = sum(r["sample_size_bytes"] for r in rows)
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    values = sorted(r["value_count"] for r in rows)
    median = values[len(values) // 2]
    if sum(values) < 10_000 or median < 1_000:
        fail("acceptance floor not met")
    print(f"verify_ok samples={len(rows)} excluded={excluded} missions={len({r['mission'] for r in rows})} "
          f"total_values={sum(values)} total_size_bytes={total} median_values={median} "
          f"zero_fraction={zero_total / max(1, value_total):.4f}")


if __name__ == "__main__":
    main()
