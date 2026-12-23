#!/usr/bin/env python3
"""Independent re-derivation of the GS_10 uint16 samples.

Usage: verify_gs10.py <DATA_ROOT> <manifest.toml>

Implementation differs from gs10.py on purpose: rows are read with the csv
module, the period is checked on parsed integers, and values are converted
by digit arithmetic (int(whole) * 10 + int(frac)) rather than
round(float * 10). Same policy: rows inside the file-name period only,
'-999' dropped, any negative or off-lattice value rejects the file, keep when
valid share >= 0.90, >= 10,000 values, >= 50 distinct values, top value
< 80%. Checks: identical kept-file set, byte equality, index fields (sizes,
sha256, stored min/max, zero fraction), per-sample non-degeneracy, at least
50 samples, both windows present, and manifest sample_count /
total_size_bytes equal to the realized output.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import struct
import sys
import tomllib
import zipfile
from collections import Counter
from pathlib import Path

DATASET_ID = "dwd_cdc_10min_solar_global_radiation_gs10_decijcm2_u16"
SERIES_ID = "gs10_decijcm2_u16"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(zpath: Path, sid: int, begin: int, end: int) -> list[int] | None:
    with zipfile.ZipFile(zpath) as z:
        members = [m for m in z.namelist() if m.startswith("produkt_zehn_min_sd_") and m.endswith(".txt")]
        if len(members) != 1:
            return None
        raw = z.read(members[0]).decode("latin-1")
    rd = csv.reader(io.StringIO(raw), delimiter=";")
    head = [h.strip() for h in next(rd)]
    if head != ["STATIONS_ID", "MESS_DATUM", "QN", "DS_10", "GS_10", "SD_10", "LS_10", "eor"]:
        return None
    lo, hi = begin * 10000, end * 10000 + 2350
    out: list[int] = []
    in_period = 0
    last = -1
    for row in rd:
        if not row or all(not c.strip() for c in row):
            continue
        if len(row) != 8 or row[7].strip() != "eor" or int(row[0]) != sid:
            return None
        t = int(row[1])
        if t <= last or len(row[1].strip()) != 12:
            return None
        last = t
        if t < lo or t > hi:
            continue
        in_period += 1
        g = row[4].strip()
        if g == "-999":
            continue
        whole, dot, frac = g.partition(".")
        if not dot or len(frac) != 1 or not whole.isdigit() or not frac.isdigit():
            return None  # negative or off-lattice: whole file rejected
        out.append(int(whole) * 10 + int(frac))
    if not in_period or len(out) / in_period < 0.90 or len(out) < 10_000:
        return None
    c = Counter(out)
    if len(c) < 50 or c.most_common(1)[0][1] / len(out) >= 0.80 or max(out) > 65535:
        return None
    return out


def main() -> int:
    root, manifest_path = Path(sys.argv[1]), Path(sys.argv[2])
    dl = root / "downloads" / DATASET_ID
    plan_lines = (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()
    head = plan_lines[0].split("\t")
    plan = [dict(zip(head, l.split("\t"))) for l in plan_lines[1:] if l.strip()]
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.glob("*.bin")}
    if on_disk != set(by_path):
        fail(f"sample files vs index differ: {sorted(on_disk ^ set(by_path))[:5]}")
    expected = set()
    windows = Counter()
    total_bytes = 0
    for r in plan:
        sid, begin, end = r["station_id"], r["name_begin"], r["name_end"]
        vals = derive(dl / "historical" / r["file_name"], int(sid), int(begin), int(end))
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid}_{begin}_{end}.bin"
        if vals is None:
            if rel in by_path:
                fail(f"{rel} was emitted but the independent check rejects {r['file_name']}")
            continue
        expected.add(rel)
        if rel not in by_path:
            fail(f"{r['file_name']} passes the independent check but has no sample")
        rec = by_path[rel]
        data = struct.pack(f"<{len(vals)}H", *vals)
        got = (root / rel).read_bytes()
        if got != data:
            fail(f"{rel}: bytes differ from independent derivation")
        for k in REQUIRED:
            if k not in rec:
                fail(f"{rel}: index lacks {k}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(data),
            "value_count": len(vals), "sha256": hashlib.sha256(data).hexdigest(),
            "min": min(vals), "max": max(vals), "source_file": r["file_name"],
        }
        for k, v in checks.items():
            if rec.get(k) != v:
                fail(f"{rel}: index {k}={rec.get(k)!r} expected {v!r}")
        zf = vals.count(0) / len(vals)
        if abs(rec["zero_fraction"] - zf) > 1e-6:
            fail(f"{rel}: zero_fraction mismatch")
        if min(vals) == max(vals):
            fail(f"{rel}: constant series")
        windows[r["window"]] += 1
        total_bytes += len(data)
    if expected != set(by_path):
        fail("kept-file sets differ")
    if len(index) < 50:
        fail(f"only {len(index)} samples")
    if set(windows) != {"2010-2019", "2020-2025"}:
        fail(f"windows present: {dict(windows)}")
    m = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    prim = [s for s in m["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    if prim[0]["sample_count"] != len(index) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    print(f"verify ok: samples={len(index)} bytes={total_bytes} windows={dict(windows)}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
