#!/usr/bin/env python3
"""Independent verifier for noaa_ndbc_swdir_wave_direction_alpha1_u16.

Re-derives every sample from the downloaded .txt.gz files with its own parser
(byte-level decode, float-based token check) and the same policy as the build:
canonical 47-band header, 5 date/time + 47 tokens per row, tokens N or N.0 in
0..360 or 999, 999 preserved verbatim, files with >= 50% 999 or < 1000 rows
excluded.  Then checks sample bytes, index fields, manifest totals, and rejects
constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_ndbc_swdir_wave_direction_alpha1_u16"
SERIES_ID = "swdir_alpha1_deg_u16"
MIN_ROWS = 1000
MAX_MISSING_FRACTION = 0.5
FIRST_BAND, LAST_BAND = 0.02, 0.485
BAND_LABELS_EXPECTED = 47
MIN_DISTINCT_PRESENT = 90
MAX_SINGLE_VALUE_FRACTION = 0.8


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(path: Path) -> tuple[str, list[int] | None, int]:
    """Return (status, values, rows); status 'ok' or an exclusion reason."""
    text = gzip.decompress(path.read_bytes()).decode("ascii")
    lines = [ln for ln in text.split("\n") if ln.strip()]
    hdr_lines = [ln for ln in lines if ln.startswith("#")]
    data = [ln for ln in lines if not ln.startswith("#")]
    if not hdr_lines or not lines[0].startswith("#"):
        return "band_layout", None, 0
    hdr = hdr_lines[0].lstrip("#").split()
    freqs = hdr[5:]
    try:
        fvals = [float(x) for x in freqs]
    except ValueError:
        return "band_layout", None, 0
    if (hdr[:5] != ["YY", "MM", "DD", "hh", "mm"] or len(fvals) != BAND_LABELS_EXPECTED
            or abs(fvals[0] - FIRST_BAND) > 1e-9 or abs(fvals[-1] - LAST_BAND) > 1e-9
            or any(b <= a for a, b in zip(fvals, fvals[1:]))):
        return "band_layout", None, 0
    out: list[int] = []
    for ln in data:
        parts = ln.split()
        if len(parts) != 5 + len(fvals) or parts[0] != "2022":
            return "row_shape", None, 0
        for p in parts[5:]:
            try:
                f = float(p)
            except ValueError:
                return "token", None, 0
            if not p.replace(".", "", 1).isdigit() or f != int(f):
                return "token", None, 0
            if "." in p and set(p.split(".", 1)[1]) != {"0"}:
                return "token", None, 0
            v = int(f)
            if v != 999 and not (0 <= v < 361):
                return "token", None, 0
            out.append(v)
    rows = len(data)
    if rows < MIN_ROWS:
        return "short_year", None, rows
    if out.count(999) / len(out) >= MAX_MISSING_FRACTION:
        return "missing_fraction", None, rows
    return "ok", out, rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--pinned", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root: Path = args.data_root

    # Download integrity against SHA256SUMS written by download.sh and pins.
    sums = {}
    for ln in (args.downloads / "SHA256SUMS").read_text().splitlines():
        h, name = ln.split()
        sums[name] = h
    pinned = []
    for ln in args.pinned.read_text().splitlines()[1:]:
        if not ln.strip():
            continue
        name, size, _lm, sha = (ln.split("\t") + [""] * 4)[:4]
        p = args.downloads / name
        if p.stat().st_size != int(size):
            fail(f"size mismatch {name}")
        actual = hashlib.sha256(p.read_bytes()).hexdigest()
        if sums.get(name) != actual or (sha and sha != actual):
            fail(f"sha256 mismatch {name}")
        pinned.append(name)
    if len(pinned) != 102:
        fail(f"expected 102 pinned files, got {len(pinned)}")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index_path.read_text().splitlines() if ln.strip()]
    by_file = {r["source_file"]: r for r in rows}
    if len(by_file) != len(rows):
        fail("duplicate source_file in index")

    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    build_excluded = {e["file"]: e["reason"] for e in stats["excluded_files"]}

    expected_files = set()
    overall = collections.Counter()
    total_bytes = 0
    reasons = collections.Counter()
    for name in sorted(pinned):
        status, values, nrows = rederive(args.downloads / name)
        if status != "ok":
            reasons[status] += 1
            if name in by_file:
                fail(f"{name} should be excluded ({status}) but is indexed")
            if build_excluded.get(name) != status:
                fail(f"{name} exclusion reason mismatch: verify={status} build={build_excluded.get(name)}")
            continue
        expected_files.add(name)
        r = by_file.get(name)
        if r is None:
            fail(f"{name} retained by verify but missing from index")
        station = name[:5]
        exp_path = f"samples/{DATASET_ID}/{SERIES_ID}/{station}_2022.bin"
        if r["sample_path"] != exp_path:
            fail(f"{name} sample_path {r['sample_path']} != {exp_path}")
        payload = (root / r["sample_path"]).read_bytes()
        expect = struct.pack(f"<{len(values)}H", *values)
        if payload != expect:
            fail(f"{name} sample bytes differ from re-derived values")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(payload), "value_count": len(values),
            "rows": nrows, "bands": 47, "shape": [nrows, 47],
            "missing_999_count": values.count(999),
            "min": min(values), "max": max(values),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{name} index field {k}={r.get(k)!r} expected {v!r}")
        present = [v for v in values if v != 999]
        c = collections.Counter(present)
        if len(c) < MIN_DISTINCT_PRESENT:
            fail(f"{name} degenerate: only {len(c)} distinct directions")
        top = c.most_common(1)[0][1] / len(values)
        if top >= MAX_SINGLE_VALUE_FRACTION:
            fail(f"{name} degenerate: one value is {top:.2%} of sample")
        if r["min_present"] != min(present) or r["max_present"] != max(present):
            fail(f"{name} min/max_present mismatch")
        # Row-level degeneracy: consecutive rows must not all be identical.
        nb = 47
        ident = sum(1 for i in range(1, nrows) if values[i * nb:(i + 1) * nb] == values[(i - 1) * nb:i * nb])
        if ident > nrows * 0.2:
            fail(f"{name} degenerate: {ident} repeated rows")
        overall.update(values)
        total_bytes += len(payload)

    if set(by_file) != expected_files:
        fail(f"index has unexpected files {sorted(set(by_file) - expected_files)}")
    n = sum(overall.values())
    if n == 0:
        fail("no values")
    miss_frac = overall[999] / n
    top_val, top_cnt = overall.most_common(1)[0]
    if top_cnt / n >= MAX_SINGLE_VALUE_FRACTION:
        fail(f"series dominated by value {top_val}")
    if len(rows) < 20:
        fail(f"only {len(rows)} samples retained")

    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contents differ from index")

    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
             f"but realized {len(rows)} / {total_bytes}")

    vc = sorted(r["value_count"] for r in rows)
    print(f"verify ok samples={len(rows)} values={n} bytes={total_bytes} "
          f"missing999_frac={miss_frac:.5f} distinct={len(overall)} "
          f"value_count_min/median/max={vc[0]}/{vc[len(vc) // 2]}/{vc[-1]} "
          f"excluded={dict(reasons)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
