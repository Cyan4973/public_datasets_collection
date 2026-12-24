#!/usr/bin/env python3
"""Independently re-derive and check the NDBC DPD centisecond samples.

Independent of dpd_build.py: the allowed lattice is computed with integer
arithmetic from the band centres in units of 1e-4 Hz (round half up of
10^6 / f4 centiseconds), DPD tokens are parsed with a regex into
int_part * 100 + hundredths, the DPD column is located by a regex over the
header, and every inclusion / exclusion decision is re-made and compared to
the index, ingest stats, sample bytes and manifest totals.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_ndbc_stdmet_dominant_wave_period_centisec_u16"
SERIES = "dpd_dominant_wave_period_centisec_u16"
MIN_VALID = 1000
MIN_DISTINCT = 8
TOKEN_RE = re.compile(r"^(\d{1,2})\.(\d{2})$")
TIME_RE = re.compile(r"^\d{4} \d{2} \d{2} \d{2} \d{2}$")
NAME_RE = re.compile(r"^(\d{5})h(201[0-8])\.txt\.gz$")

# Band centres in units of 1e-4 Hz: 0.0200, 0.0325..0.0925 step 0.005,
# 0.10..0.35 step 0.01, 0.365..0.485 step 0.02.
F4 = [200] + list(range(325, 926, 50)) + list(range(1000, 3501, 100)) + list(range(3650, 4851, 200))
assert len(F4) == 47
LATTICE = {(2 * 10**6 + f) // (2 * f) for f in F4}  # round-half-up of 1e6/f4 centiseconds
assert len(LATTICE) == 47 and 5000 in LATTICE and 3077 in LATTICE and 313 in LATTICE and 206 in LATTICE


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def derive(path: Path) -> tuple[str, list[int] | str]:
    raw = gzip.decompress(path.read_bytes()).decode("ascii")
    lines = [ln for ln in raw.split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln.rstrip("\r") for ln in lines]
    if len(lines) < 3:
        return "header", "short"
    hdr = re.split(r"\s+", lines[0].strip())
    if hdr[0] != "#YY" or hdr[1:5] != ["MM", "DD", "hh", "mm"] or hdr.count("DPD") != 1:
        return "header", "bad header"
    col = hdr.index("DPD")
    if not re.match(r"^#yr\s", lines[1]):
        return "header", "bad units"
    out: list[int] = []
    for ln in lines[2:]:
        if ln.strip() == "":
            continue
        if ln.lstrip().startswith("#"):
            return "row_shape", "comment"
        tok = ln.split()
        if len(tok) != len(hdr) or not TIME_RE.match(" ".join(tok[:5])):
            return "row_shape", "tokens"
        t = tok[col]
        if t == "99.00":
            continue
        m = TOKEN_RE.match(t)
        if not m:
            return "off_lattice", t
        v = int(m.group(1)) * 100 + int(m.group(2))
        if v not in LATTICE:
            return "off_lattice", t
        out.append(v)
    if len(out) < MIN_VALID:
        return "short_record", str(len(out))
    if len(set(out)) < MIN_DISTINCT:
        return "degenerate", str(len(set(out)))
    return "ok", out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--pinned", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    root: Path = a.data_root

    names = [ln.split("\t")[0] for ln in a.pinned.read_text().splitlines()[1:] if ln.strip()]
    for n in names:
        if not NAME_RE.match(n):
            fail(f"pinned name outside the 2010-2018 window or format: {n}")
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    by_src = {r["source_file"]: r for r in rows}
    if len(by_src) != len(rows):
        fail("duplicate source_file in index")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    stat_excl = {e["file"]: e["reason"] for e in stats["excluded_files"]}

    n_ok = 0
    tot_vals = 0
    reasons: dict[str, int] = {}
    for name in sorted(names):
        status, res = derive(a.downloads / name)
        if status != "ok":
            reasons[status] = reasons.get(status, 0) + 1
            if name in by_src:
                fail(f"{name} emitted but verify excludes it ({status}: {res})")
            if stat_excl.get(name) != status:
                fail(f"{name} exclusion reason mismatch build={stat_excl.get(name)} verify={status}")
            continue
        vals = res
        r = by_src.get(name)
        if r is None:
            fail(f"{name} passes verify but was not emitted")
        payload = struct.pack("<%dH" % len(vals), *vals)
        sp = root / r["sample_path"]
        data = sp.read_bytes()
        if data != payload:
            fail(f"{name}: sample bytes differ from re-derived values")
        st, yr = NAME_RE.match(name).groups()
        exp = {
            "dataset_id": DATASET_ID, "series_id": SERIES, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(payload),
            "value_count": len(vals), "sha256": hashlib.sha256(payload).hexdigest(),
            "station_id": st, "year": int(yr), "min": min(vals), "max": max(vals),
            "distinct_values": len(set(vals)),
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/{st}h{yr}.bin",
        }
        for k, v in exp.items():
            if r.get(k) != v:
                fail(f"{name}: index {k}={r.get(k)!r} expected {v!r}")
        if min(vals) == max(vals):
            fail(f"{name}: constant sample")
        n_ok += 1
        tot_vals += len(vals)

    if n_ok != len(rows):
        fail(f"index has {len(rows)} rows, verify derived {n_ok}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES).glob("*"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory holds files not in the index")
    if stats["excluded_count_by_reason"] != dict(sorted(reasons.items())):
        fail(f"stats reasons {stats['excluded_count_by_reason']} != {reasons}")
    if stats["total_values"] != tot_vals or stats["emitted_samples"] != n_ok:
        fail("stats totals mismatch")

    man = tomllib.loads(a.manifest.read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES:
        fail("manifest must declare exactly the one primary DPD series")
    if prim[0]["sample_count"] != n_ok or prim[0]["total_size_bytes"] != 2 * tot_vals:
        fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != {n_ok}/{2 * tot_vals}")
    allv = set()
    for r in rows:
        allv.add(r["min"]); allv.add(r["max"])
    print(f"verify ok samples={n_ok} values={tot_vals} bytes={2 * tot_vals} excluded={reasons} "
          f"lattice_levels={len(LATTICE)} global_min={min(allv)} global_max={max(allv)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
