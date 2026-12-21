#!/usr/bin/env python3
"""Independent verifier for bsebench_tri_attia_oed_arbin_cell_current_f32.

Re-derives every sample from the local CSVs with its own parser (plain line
splitting, no csv module, Decimal-based float32 print check) and the same
missing-value policy as the builder (empty Current cells skipped; anything
non-finite, out of range, ragged or needing more than 8 significant digits is
fatal) and the same prior-round trim (an oed_2 file may start with a verbatim
copy of the tail of the same channel's oed_1 file, which is dropped; every
other Cycle_Index decrease is fatal). Checks that no kept row's DateTime occurs
in another sample on the same channel. Compares bytes, re-derives each index row, rejects constant,
degenerate or duplicate samples, and checks the manifest's realized totals.
"""
import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from array import array
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP

DATASET_ID = "bsebench_tri_attia_oed_arbin_cell_current_f32"
SERIES_ID = "cell_current_f32"
EXPECTED_SAMPLES = 188
INDEX_KEYS = {
    "dataset_id", "series_id", "sample_id", "sample_path", "numeric_kind", "bit_width", "float_format",
    "endianness", "element_size_bytes", "sample_size_bytes", "value_count", "batch", "channel",
    "source_file", "source_sha256", "row_count", "dropped_prior_round_rows", "skipped_empty_current", "max_cycle_index", "zero_count",
    "distinct_values", "min", "max", "sample_sha256",
}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def f32_round(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def printed_ok(text: str, f: float) -> bool:
    body = text.lstrip("+-")
    mant = body.split("e")[0].split("E")[0].replace(".", "").strip("0")
    if len(mant) > 8:
        return False
    if not mant:
        return f == 0.0
    exact = Decimal(f)
    target = Decimal(text)
    for p in range(len(mant), 9):
        quantum = Decimal(1).scaleb(exact.adjusted() - (p - 1))
        for mode in (ROUND_HALF_EVEN, ROUND_HALF_UP):
            if exact.quantize(quantum, rounding=mode) == target:
                return True
    return False


def load_table(path: str):
    """Return (header, rows as (cycle_index:int, datetime:str, current:str), sha256, size)."""
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("ascii")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    header = lines[0].split(",")
    for col in ("Current", "Cycle_Index", "DateTime"):
        if header.count(col) != 1:
            fail(f"{path}: header lacks a unique {col} column")
    ic = header.index("Current")
    iy = header.index("Cycle_Index")
    it = header.index("DateTime")
    n = len(header)
    rows = []
    for k, line in enumerate(lines[1:], 1):
        parts = line.split(",")
        if len(parts) != n:
            fail(f"{path}: line {k} has {len(parts)} fields (header {n})")
        rows.append((int(parts[iy]), parts[it], parts[ic].strip()))
    if not rows:
        fail(f"{path}: no data rows")
    return header, rows, hashlib.sha256(raw).hexdigest(), len(raw)


def prefix_to_drop(batch: str, rows, prior_path, label: str) -> int:
    resets = [k for k in range(1, len(rows)) if rows[k][0] < rows[k - 1][0]]
    if batch != "oed_2":
        if resets:
            fail(f"{label}: Cycle_Index decreases at row {resets[0]} outside oed_2")
        return 0
    if not resets:
        if rows[0][0] != 0:
            fail(f"{label}: oed_2 file without reset does not start at Cycle_Index 0")
        return 0
    if len(resets) != 1 or rows[resets[0]][0] != 0:
        fail(f"{label}: expected exactly one Cycle_Index reset to 0, got resets at {resets[:5]}")
    n = resets[0]
    if prior_path is None:
        fail(f"{label}: reset but no oed_1 file on the same channel")
    prior = load_table(prior_path)[1]
    if len(prior) < n:
        fail(f"{label}: prefix ({n} rows) longer than the oed_1 file ({len(prior)} rows)")
    tail = prior[-n:]
    for k in range(n):
        if rows[k][1:] != tail[k][1:]:
            fail(f"{label}: prefix row {k} {rows[k][1:]} != oed_1 tail row {tail[k][1:]}")
    return n


def derive(rows, start: int, label: str):
    vals = []
    skipped = 0
    max_cycle = 0
    cache = {}
    for k in range(start, len(rows)):
        cyc, _dt, s = rows[k]
        max_cycle = max(max_cycle, cyc)
        if s == "":
            skipped += 1
            continue
        f = cache.get(s)
        if f is None:
            v = float(s)
            if not math.isfinite(v) or abs(v) > 12.0:
                fail(f"{label}: line {k + 1} Current {s!r} non-finite or out of range")
            f = f32_round(v)
            if not printed_ok(s, f):
                fail(f"{label}: line {k + 1} Current {s!r} is not a <=8-digit float32 print")
            cache[s] = f
        vals.append(f)
    return vals, skipped, max_cycle


def main() -> int:
    ap = argparse.ArgumentParser()
    for name in ("--selection", "--excluded", "--downloads", "--samples-dir", "--index", "--data-root", "--manifest"):
        ap.add_argument(name, required=True)
    a = ap.parse_args()

    with open(a.selection, encoding="utf-8") as fh:
        head = fh.readline()
        sel = [ln.rstrip("\n").split("\t") for ln in fh if ln.strip()]
    if len(sel) != EXPECTED_SAMPLES:
        fail(f"selection has {len(sel)} rows, expected {EXPECTED_SAMPLES}")
    with open(a.excluded, encoding="utf-8") as fh:
        fh.readline()
        excluded = {ln.split("\t")[0] for ln in fh if ln.strip()}
    if excluded & {r[4] for r in sel}:
        fail("a file is both selected and excluded")

    index = []
    with open(a.index, encoding="utf-8") as fh:
        for line in fh:
            index.append(json.loads(line))
    if len(index) != len(sel):
        fail(f"index has {len(index)} rows, selection {len(sel)}")

    series_dir = os.path.join(a.samples_dir, SERIES_ID)
    on_disk = sorted(os.listdir(series_dir))
    expected_names = sorted(f"{r[0]}.bin" for r in sel)
    if on_disk != expected_names:
        fail(f"sample directory content differs from selection (extra/missing files)")
    if sorted(os.listdir(a.samples_dir)) != [SERIES_ID]:
        fail("unexpected entries in samples root")

    oed1_path = {int(r[2]): os.path.join(a.downloads, "files", r[1], os.path.basename(r[4]))
                 for r in sel if r[1] == "oed_1"}
    kept_dt = {}  # channel -> list of (sample_id, sorted array of DateTime hashes)
    seen_sha = set()
    total_dropped = 0
    total_values = 0
    total_bytes = 0
    counts = []
    for row, idx in zip(sel, index):
        sample_id, batch, channel, _date, repo_path, size, sha = row
        src = os.path.join(a.downloads, "files", batch, os.path.basename(repo_path))
        _hdr, rows, src_sha, src_size = load_table(src)
        if src_size != int(size) or src_sha != sha:
            fail(f"{src}: size/sha256 differ from selection.tsv")
        nrows = len(rows)
        dropped = prefix_to_drop(batch, rows, oed1_path.get(int(channel)), sample_id)
        vals, skipped, max_cycle = derive(rows, dropped, sample_id)
        dts = array("q", sorted(hash(rows[k][1]) for k in range(dropped, nrows)))
        kept_dt.setdefault(int(channel), []).append((sample_id, dts))
        del rows
        total_dropped += dropped
        if max_cycle < 1:
            fail(f"{sample_id}: no completed cycle")
        if len(vals) < 1000:
            fail(f"{sample_id}: only {len(vals)} values")
        blob = struct.pack("<%df" % len(vals), *vals)
        sample_path = os.path.join(series_dir, f"{sample_id}.bin")
        with open(sample_path, "rb") as fh:
            stored = fh.read()
        if stored != blob:
            fail(f"{sample_id}: stored bytes differ from independent re-derivation")
        lo, hi = min(vals), max(vals)
        distinct = len(set(vals))
        if lo == hi or distinct < 100:
            fail(f"{sample_id}: constant or degenerate ({distinct} distinct values)")
        if not (lo < 0.0 < hi):
            fail(f"{sample_id}: lacks both charge and discharge current (min {lo}, max {hi})")
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen_sha:
            fail(f"{sample_id}: duplicate sample content")
        seen_sha.add(digest)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_id": sample_id,
            "sample_path": os.path.relpath(sample_path, a.data_root),
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(blob), "value_count": len(vals),
            "batch": batch, "channel": int(channel), "source_file": repo_path, "source_sha256": sha,
            "row_count": nrows, "dropped_prior_round_rows": dropped, "skipped_empty_current": skipped, "max_cycle_index": max_cycle,
            "zero_count": sum(1 for v in vals if v == 0.0), "distinct_values": distinct,
            "min": lo, "max": hi, "sample_sha256": digest,
        }
        if set(idx) != INDEX_KEYS:
            fail(f"{sample_id}: index keys {sorted(idx)}")
        for key, value in want.items():
            if idx[key] != value:
                fail(f"{sample_id}: index field {key} = {idx[key]!r}, re-derived {value!r}")
        total_values += len(vals)
        total_bytes += len(blob)
        counts.append(len(vals))
        print(f"ok {sample_id} values={len(vals)} dropped={dropped} distinct={distinct} cycles={max_cycle} "
              f"empty={skipped}", flush=True)

    # Cross-sample: no kept DateTime may appear in another sample on the same channel.
    pairs = 0
    for channel, items in sorted(kept_dt.items()):
        for i in range(len(items)):
            seen = set(items[i][1])
            for j in range(i + 1, len(items)):
                common = seen.intersection(items[j][1])
                if common:
                    fail(f"channel {channel}: {len(common)} kept DateTime values shared by "
                         f"{items[i][0]} and {items[j][0]}")
                pairs += 1
    print(f"cross-sample DateTime check ok: {len(kept_dt)} channels, {pairs} same-channel sample pairs disjoint")

    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000 or not (total_values >= 10000 or total_bytes >= 100_000):
        fail("acceptance floor not met")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")

    with open(a.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series")
    s = series[0]
    if s.get("sample_count") != len(sel) or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
             f"!= realized {len(sel)}/{total_bytes}")
    if (s.get("role"), s.get("numeric_kind"), s.get("bit_width"), s.get("endianness")) != ("primary", "float", 32, "little"):
        fail("manifest series type fields wrong")
    print(json.dumps({"samples": len(sel), "total_values": total_values, "total_size_bytes": total_bytes,
                      "dropped_prior_round_rows": total_dropped,
                      "median_values": median, "min_values": counts[0], "max_values": counts[-1]}))
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
