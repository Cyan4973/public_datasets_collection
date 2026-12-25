#!/usr/bin/env python3
"""Independent verification for nlm_vhp_male_fullcolor_cryosection_red_plane_u8.

Re-derives every sample with a different LZW implementation (`gzip -dc`, which reads
Unix .Z natively) instead of the build's pure-Python decoder, and checks the index,
pinned/recorded checksums, degeneracy rule, scope and manifest totals.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nlm_vhp_male_fullcolor_cryosection_red_plane_u8"
SERIES_ID = "cryosection_red_plane_u8"
W, H = 2048, 1216
N = W * H
BLANK = set(range(2424, 2436))  # upstream all-zero 5,454-byte placeholder files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", required=True)
    ap.add_argument("--dl", required=True)
    ap.add_argument("--sha-record", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root, dl = Path(a.data_root), Path(a.dl)

    table = []
    lines = Path(a.table).read_text(encoding="utf-8").splitlines()
    assert lines[0] == "file\tsize_bytes\tsha256"
    for line in lines[1:]:
        name, size, sha = line.split("\t")
        table.append((name, int(size), sha))
    expected_names = [f"a_vm{n:04d}.raw.Z" for n in range(1001, 2879, 15)]
    if [t[0] for t in table] != expected_names:
        raise SystemExit("FATAL: pinned table is not a_vm1001..a_vm2878 every 15th")
    record = {}
    for line in Path(a.sha_record).read_text(encoding="utf-8").splitlines()[1:]:
        name, sha = line.split("\t")
        record[name] = sha
    # independently confirm every selected blank-range file is an all-zero placeholder, then drop it
    kept = []
    for name, size, pinned in table:
        if int(name[4:8]) not in BLANK:
            kept.append((name, size, pinned))
            continue
        raw = (dl / name).read_bytes()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != record.get(name):
            raise SystemExit(f"FATAL: {name} size/sha256 mismatch")
        dec = subprocess.run(["gzip", "-dc"], input=raw, capture_output=True, check=True).stdout
        if len(dec) != 3 * N or dec.count(0) != 3 * N:
            raise SystemExit(f"FATAL: {name} is in the blank range but is not an all-zero placeholder")
        print(f"skip {name}: all-zero upstream placeholder (gzip -dc)")
    if len(kept) != 125:
        raise SystemExit(f"FATAL: expected 125 non-placeholder slices, got {len(kept)}")
    table = kept

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("FATAL: expected exactly one primary series " + SERIES_ID)
    series = prim[0]

    rows = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if x.strip()]
    if len(rows) != len(table):
        raise SystemExit(f"FATAL: index has {len(rows)} rows, expected {len(table)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(n[:-6] + ".bin" for n, _, _ in table):
        raise SystemExit("FATAL: sample directory contents differ from the pinned selection")

    want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N}
    hashes, total = set(), 0
    for (name, size, pinned), row in zip(table, rows):
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"FATAL: {name} index field {k}={row.get(k)!r}, want {v!r}")
        if row["source_file"] != name or row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name[:-6]}.bin":
            raise SystemExit(f"FATAL: {name} index path/source mismatch")
        src = dl / name
        raw = src.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if len(raw) != size or sha != record.get(name) or (pinned and sha != pinned) or row["source_sha256"] != sha:
            raise SystemExit(f"FATAL: {name} size/sha256 mismatch against pin, download record or index")
        if raw[:3] != b"\x1f\x9d\x90":
            raise SystemExit(f"FATAL: {name} bad compress header")
        dec = subprocess.run(["gzip", "-dc"], input=raw, capture_output=True, check=True).stdout
        if len(dec) != 3 * N:
            raise SystemExit(f"FATAL: gzip -dc of {name} gave {len(dec)} B, want {3 * N}")
        red = dec[:N]
        sample = (root / row["sample_path"]).read_bytes()
        if sample != red:
            raise SystemExit(f"FATAL: {row['sample_path']} differs from gzip-decoded red plane of {name}")
        # planar layout sanity: red plane differs from green plane, rows are spatially coherent
        if red == dec[N:2 * N]:
            raise SystemExit(f"FATAL: {name} red plane equals green plane")
        hdiff = sum(abs(red[i] - red[i + 1]) for i in range(0, N - 1, 1009)) / len(range(0, N - 1, 1009))
        vdiff = sum(abs(red[i] - red[i + W]) for i in range(0, N - W, 1009)) / len(range(0, N - W, 1009))
        shuffled = sum(abs(red[i] - red[(i * 7919 + 12345) % N]) for i in range(0, N, 1009)) / len(range(0, N, 1009))
        if not (vdiff < 0.5 * shuffled and hdiff < 0.5 * shuffled):
            raise SystemExit(f"FATAL: {name} red plane lacks 2048-px row structure (h {hdiff:.2f} v {vdiff:.2f} rand {shuffled:.2f})")
        counts = [0] * 256
        for v in red:
            counts[v] += 1
        present = [v for v in range(256) if counts[v]]
        top = max(counts)
        if top / N >= 0.80 or len(present) < 64:
            raise SystemExit(f"FATAL: degenerate red plane {name}")
        if row["min"] != present[0] or row["max"] != present[-1] or row["distinct"] != len(present):
            raise SystemExit(f"FATAL: {name} index min/max/distinct mismatch")
        if abs(row["mode_share"] - round(top / N, 6)) > 1e-9:
            raise SystemExit(f"FATAL: {name} index mode_share mismatch")
        h = hashlib.sha256(sample).hexdigest()
        if row["sha256"] != h:
            raise SystemExit(f"FATAL: {name} sample sha256 mismatch")
        hashes.add(h)
        total += len(sample)
        print(f"ok {name} min={present[0]} max={present[-1]} distinct={len(present)} mode={top / N:.3f} "
              f"h={hdiff:.2f} v={vdiff:.2f} rand={shuffled:.2f}", flush=True)
    if len(hashes) != len(rows):
        raise SystemExit("FATAL: duplicate samples")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        raise SystemExit(f"FATAL: manifest totals {series['sample_count']}/{series['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total}")
    print(f"verify_ok samples={len(rows)} bytes={total} decoder=gzip-dc")
    return 0


if __name__ == "__main__":
    sys.exit(main())
