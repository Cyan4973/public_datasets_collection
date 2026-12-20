#!/usr/bin/env python3
"""Independent verifier for knmi_uurgeg_hourly_visibility_vv_code_u8.

Usage: verify_vv.py <data_root> <manifest.toml>

Re-derives every station-decade sample from the downloaded zips with its own
parser (csv module, integer timestamps YYYYMMDD*100+HH, a string->code lookup
table of the valid VV codes 0..50 and 56..89) and the same policy as
scripts/vv.py: blank VV dropped, off-lattice integers 51..55/90..99 dropped
(at most 3 per file), anything else fatal, keep station-decades
with >= 1000 values, >= 5 distinct codes and no code at >= 80%. Then compares
the bytes, sha256, index fields and manifest totals, and rejects constant,
degenerate or out-of-lattice output.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "knmi_uurgeg_hourly_visibility_vv_code_u8"
SERIES_ID = "visibility_vv_code_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]
CODES = {str(i): i for i in list(range(0, 51)) + list(range(56, 90))}
LATTICE = set(CODES.values())
OFF_LATTICE = {f"{i:d}" for i in list(range(51, 56)) + list(range(90, 100))}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(path: Path, stn: str) -> tuple[bytes | None, str, int, int]:
    with zipfile.ZipFile(path) as z:
        (member,) = z.namelist()
        text = z.read(member).decode("latin-1")
    reader = csv.reader(io.StringIO(text))
    header = None
    out = bytearray()
    last_t = -1
    blanks = 0
    invalid = 0
    for row in reader:
        if header is None:
            if row and row[0].startswith("# STN"):
                header = [c.strip().lstrip("#").strip() for c in row]
                vi = header.index("VV")
            continue
        if not row or not "".join(row).strip():
            continue
        if row[0].startswith("# STN"):
            fail(f"{path.name}: second column header")
        if len(row) != len(header):
            fail(f"{path.name}: row with {len(row)} fields")
        if int(row[0]) != int(stn):
            fail(f"{path.name}: station {row[0]}")
        t = int(row[1]) * 100 + int(row[2])
        if not (2011010101 <= t <= 2020123124) or not 1 <= int(row[2]) <= 24:
            fail(f"{path.name}: timestamp {row[1]} {row[2]}")
        if t <= last_t:
            fail(f"{path.name}: non-increasing timestamp {t}")
        last_t = t
        s = row[vi].strip()
        if not s:
            blanks += 1
            continue
        code = CODES.get(s)
        if code is None:
            if s in OFF_LATTICE:
                invalid += 1
                if invalid > 3:
                    fail(f"{path.name}: more than 3 off-lattice VV values")
                continue
            fail(f"{path.name}: VV {s!r} is not a code")
        out.append(code)
    if header is None:
        fail(f"{path.name}: no '# STN' header")
    n = len(out)
    if n < 1000:
        return None, f"thin ({n})", blanks, invalid
    counts = {}
    for b in out:
        counts[b] = counts.get(b, 0) + 1
    if len(counts) < 5 or max(counts.values()) * 5 >= 4 * n:
        return None, "degenerate", blanks, invalid
    return bytes(out), "ok", blanks, invalid


def main() -> int:
    root, manifest_path = Path(sys.argv[1]), Path(sys.argv[2])
    dl = root / "downloads" / DATASET_ID
    plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index metadata wrong: {r}")
        if r["sample_path"] in by_path:
            fail(f"duplicate sample_path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != set(by_path):
        fail(f"sample files and index disagree: {sorted(on_disk ^ set(by_path))[:5]}")
    expected = set()
    reasons: dict[str, int] = {}
    total_vals = 0
    total_blank = 0
    total_invalid = 0
    hist = [0] * 256
    max_top = 0.0
    for name, stn, *_ in plan:
        data, why, blanks, invalid = derive(dl / "uurgeg_2011-2020" / name, stn)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{stn}_2011-2020.bin"
        if data is None:
            key = why.split(" ")[0]
            reasons[key] = reasons.get(key, 0) + 1
            if rel in by_path:
                fail(f"{rel} present but verifier excludes it: {why}")
            continue
        expected.add(rel)
        if rel not in by_path:
            fail(f"{rel} missing (verifier keeps {len(data)} values)")
        got = (root / rel).read_bytes()
        if got != data:
            fail(f"{rel}: bytes differ from independent derivation ({len(got)} vs {len(data)})")
        r = by_path[rel]
        if r["sample_size_bytes"] != len(got) or r["value_count"] != len(got):
            fail(f"{rel}: index sizes wrong")
        if r.get("sha256") != hashlib.sha256(got).hexdigest():
            fail(f"{rel}: sha256 mismatch")
        if not set(got) <= LATTICE or len(set(got)) < 5:
            fail(f"{rel}: degenerate or off-lattice")
        if r.get("min") != min(got) or r.get("max") != max(got):
            fail(f"{rel}: index min/max wrong")
        if r.get("rows_blank_vv_dropped") != blanks:
            fail(f"{rel}: blank count {r.get('rows_blank_vv_dropped')} != {blanks}")
        if r.get("rows_invalid_vv_dropped") != invalid:
            fail(f"{rel}: invalid count {r.get('rows_invalid_vv_dropped')} != {invalid}")
        total_invalid += invalid
        c = [0] * 256
        for b in got:
            c[b] += 1
        for i in range(256):
            hist[i] += c[i]
        max_top = max(max_top, max(c) / len(got))
        total_vals += len(got)
        total_blank += blanks
    if expected != set(by_path):
        fail("index has samples the verifier did not derive")
    if len(expected) < 20:
        fail(f"only {len(expected)} samples")
    if max(hist) >= 0.8 * total_vals:
        fail("one code fills >= 80% of the whole series")
    sizes = sorted(by_path[p]["value_count"] for p in expected)
    median = sizes[len(sizes) // 2]
    if median < 1000:
        fail(f"median sample {median} < 1000 values")
    man = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(expected) or s["total_size_bytes"] != total_vals:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(expected)}/{total_vals}")
    nz = {i: hist[i] for i in range(256) if hist[i]}
    print(f"verify ok: samples={len(expected)} values={total_vals} median_values={median} "
          f"blank_dropped_in_kept={total_blank} invalid_dropped_in_kept={total_invalid} "
          f"distinct_codes={len(nz)} max_station_top_share={max_top:.4f} "
          f"excluded={reasons}")
    print(f"histogram={nz}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
