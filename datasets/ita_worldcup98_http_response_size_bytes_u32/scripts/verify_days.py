#!/usr/bin/env python3
"""Independently re-derive and check every WorldCup98 response-size sample.

Separate decode path from build_days.py: raw zlib.decompressobj(wbits=31) fed
1 MiB compressed chunks (multi-member aware), struct.unpack of big-endian
'>IIIIBBBB' records, struct.pack('<I...') of the size field. Same policy:
NO_SIZE (0xFFFFFFFF) kept, no record dropped. Checks byte equality with each
sample, the publisher's checklog numbers (hard-coded in reference_checks.tsv),
the index rows, the manifest totals, stray files, the floors and degeneracy.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

NO_SIZE = 0xFFFFFFFF
REC = struct.Struct(">IIIIBBBB")
SERIES_ID = "response_size_u32"
MIN_VALUES_TOTAL = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_PRIMARY_BYTES = 1_000_000_000


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def read_reference(path: Path) -> list[dict]:
    lines = [l for l in path.read_text().splitlines() if l and not l.startswith("#")]
    header = lines[0].split("\t")
    out = []
    for line in lines[1:]:
        row = dict(zip(header, line.split("\t")))
        for k in header:
            if k not in ("file", "last_modified"):
                row[k] = int(row[k])
        out.append(row)
    return out


def iter_records_bytes(path: Path):
    """Yield decompressed byte blocks whose length is a multiple of 20."""
    pending = b""
    dec = zlib.decompressobj(31)
    fed = False  # has the current decompressor received input?
    members = 0
    with open(path, "rb") as handle:
        while True:
            comp = handle.read(1 << 20)
            if not comp:
                break
            while comp:
                fed = True
                data = dec.decompress(comp)
                if data:
                    buf = pending + data
                    cut = len(buf) - len(buf) % 20
                    if cut:
                        yield buf[:cut]
                    pending = buf[cut:]
                if dec.eof:
                    members += 1
                    comp = dec.unused_data
                    dec = zlib.decompressobj(31)
                    fed = False
                else:
                    comp = b""
    if members == 0 or fed:
        fail(f"{path.name}: truncated gzip stream (complete members={members})")
    if pending:
        fail(f"{path.name}: {len(pending)} trailing bytes (length not a multiple of 20)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--reference", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    ds, root = args.dataset_id, args.data_root
    ref = read_reference(args.reference)
    sample_dir = root / "samples" / ds / SERIES_ID
    index_path = root / "index" / ds / "samples.jsonl"

    index_rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        fail("duplicate sample_path in index")
    expected_paths = {f"samples/{ds}/{SERIES_ID}/wc_day{r['day']}_1.u32" for r in ref}
    if set(by_path) != expected_paths:
        fail(f"index paths differ from the 46 expected days: {sorted(set(by_path) ^ expected_paths)[:5]}")
    on_disk = {f"samples/{ds}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    for p in (root / "samples" / ds).iterdir():
        if p.name != SERIES_ID:
            fail(f"stray entry in samples dir: {p}")

    total_values = 0
    total_bytes = 0
    counts = []
    all_gt16 = 0
    all_real = 0
    for r in ref:
        rel = f"samples/{ds}/{SERIES_ID}/wc_day{r['day']}_1.u32"
        row = by_path[rel]
        sample = root / rel
        src = root / "downloads" / ds / r["file"]
        if src.stat().st_size != r["gz_bytes"]:
            fail(f"{src.name}: size differs from pin")
        n = 0
        no_size = zeros = gt16 = gt24 = 0
        tbytes = 0
        smin = smax = None
        tmin = tmax = None
        last_t = -1
        tally: collections.Counter = collections.Counter()
        sha = hashlib.sha256()
        with open(sample, "rb") as sh:
            for block in iter_records_bytes(src):
                k = len(block) // 20
                sizes = []
                for (t, _c, _o, size, _m, _s, _ty, _sv) in REC.iter_unpack(block):
                    if t < last_t:
                        fail(f"{src.name}: timestamp decreases at record {n + len(sizes)}")
                    last_t = t
                    if tmin is None or t < tmin:
                        tmin = t
                    if tmax is None or t > tmax:
                        tmax = t
                    sizes.append(size)
                n += k
                packed = struct.pack(f"<{k}I", *sizes)
                got = sh.read(len(packed))
                if got != packed:
                    fail(f"{rel}: bytes differ from re-derived sizes near value {n - k}")
                sha.update(packed)
                tally.update(sizes)
            if sh.read(1):
                fail(f"{rel}: sample longer than source record count")
        no_size = tally.get(NO_SIZE, 0)
        zeros = tally.get(0, 0)
        for v, c in tally.items():
            if v == NO_SIZE:
                continue
            tbytes += v * c
            smin = v if smin is None or v < smin else smin
            smax = v if smax is None or v > smax else smax
            if v > 0xFFFF:
                gt16 += c
            if v > 0xFFFFFF:
                gt24 += c
        # publisher checklog numbers
        for key, got in (("total_requests", n), ("total_bytes", tbytes), ("min_size", smin),
                         ("max_size", smax), ("min_time", tmin), ("max_time", tmax)):
            if got != r[key]:
                fail(f"{src.name}: {key}={got}, publisher check says {r[key]}")
        # index consistency
        stored_min = min(tally)
        stored_max = max(tally)
        expect = {
            "dataset_id": ds, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * n,
            "value_count": n, "source_file": r["file"], "day": r["day"], "min": stored_min,
            "max": stored_max, "no_size_count": no_size, "zero_count": zeros, "gt_u16_count": gt16,
            "gt_u24_count": gt24, "min_size_excl_no_size": smin, "max_size_excl_no_size": smax,
            "total_bytes_excl_no_size": tbytes, "distinct_values": len(tally), "min_time": tmin,
            "max_time": tmax, "sha256": sha.hexdigest(),
        }
        for key, val in expect.items():
            if row.get(key) != val:
                fail(f"{rel}: index {key}={row.get(key)!r}, re-derived {val!r}")
        if sample.stat().st_size != 4 * n:
            fail(f"{rel}: file size mismatch")
        # degeneracy / policy
        mode_val, mode_cnt = tally.most_common(1)[0]
        if mode_cnt * 2 >= n:
            fail(f"{rel}: modal value {mode_val} covers >= 50% of values")
        if len(tally) < 100:
            fail(f"{rel}: only {len(tally)} distinct values")
        if no_size * 2 >= n:
            fail(f"{rel}: NO_SIZE share >= 50%")
        if gt16 == 0:
            fail(f"{rel}: no value above 65535")
        total_values += n
        total_bytes += 4 * n
        counts.append(n)
        all_gt16 += gt16
        all_real += n - no_size
        print(f"{rel}: ok values={n} no_size={no_size} zeros={zeros} >u16={gt16} "
              f"({gt16 / (n - no_size):.4%}) distinct={len(tally)} mode={mode_val}x{mode_cnt}")

    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if total_values < MIN_VALUES_TOTAL or median < MIN_MEDIAN_VALUES:
        fail(f"floors not met: values={total_values} median={median}")
    if total_bytes > MAX_PRIMARY_BYTES:
        fail(f"primary bytes {total_bytes} exceed cap")
    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must have exactly one response_size_u32 series")
    s = series[0]
    if s["sample_count"] != len(ref) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(ref)}/{total_bytes}")
    print(f"verify ok samples={len(ref)} values={total_values} bytes={total_bytes} median={median} "
          f"gt_u16_share_excl_no_size={all_gt16 / all_real:.4%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
