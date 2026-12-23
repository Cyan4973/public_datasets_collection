#!/usr/bin/env python3
"""Independent verification of the Evofinder land-1 height samples.

Re-reads every pinned .x3p with its own minimal parser (zipfile + regex on
main.xml, not x3p.py), and requires that each sample is byte-identical to
bindata/data.bin, that the index row matches recomputed statistics (NaN
count from the stored bits, finite min/max as stored float32), that the
missing-value policy holds (only canonical NaN 0x7FC00000 is non-finite,
NaN fraction <= 0.6), that no sample is constant or degenerate, and that the
manifest sample_count / total_size_bytes equal the realized output.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import re
import sys
import tomllib
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32"
SERIES_ID = "evofinder_lea_land1_height_m_f32"
CANON = 0x7FC00000


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def tag(xml: str, name: str) -> str:
    m = re.findall(rf"<{name}>([^<]*)</{name}>", xml)
    if not m:
        die(f"main.xml lacks <{name}>")
    return m[0].strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--x3p-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        die("little-endian host required")

    root = Path(a.data_root)
    lines = Path(a.selection).read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    sel = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    rows = [json.loads(ln) for ln in Path(a.index).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != len(sel):
        die(f"index has {len(rows)} rows, selection {len(sel)}")
    by_bullet = {r.get("bullet"): r for r in rows}
    if set(by_bullet) != {s["bullet"] for s in sel}:
        die("index bullets differ from the pinned selection")

    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*.bin"))
    if on_disk != sorted(f"{s['bullet']}_Evo1.bin" for s in sel):
        die("sample directory content differs from the pinned selection")

    hashes, total_bytes, total_vals, total_nan = set(), 0, 0, 0
    serials = set()
    for s in sel:
        r = by_bullet[s["bullet"]]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 32), ("float_format", "ieee754"), ("endianness", "little"),
                     ("element_size_bytes", 4), ("source_member", s["member"]), ("group", s["group"])):
            if r.get(k) != v:
                die(f"{s['bullet']}: index {k}={r.get(k)!r}, expected {v!r}")
        z = zipfile.ZipFile(io.BytesIO((Path(a.x3p_dir) / f"{s['bullet']}_Evo1.x3p").read_bytes()))
        xml = z.read("main.xml").decode("utf-8")
        for name, want in (("Model", "Evofinder"), ("Version", "6.7.1.148"), ("SizeZ", "1")):
            if tag(xml, name) != want:
                die(f"{s['bullet']}: main.xml {name}={tag(xml, name)!r}")
        if re.findall(r"<DataType>([^<]*)</DataType>", xml) != ["F", "F", "F"]:
            die(f"{s['bullet']}: DataType is not F on all three axes")
        incs = re.findall(r"<Increment>([^<]*)</Increment>", xml)
        if incs[:2] != ["3.57142857142857e-006"] * 2:
            die(f"{s['bullet']}: lateral increments {incs[:2]}")
        sx, sy = int(tag(xml, "SizeX")), int(tag(xml, "SizeY"))
        src = z.read("bindata/data.bin")
        if hashlib.md5(src).hexdigest().upper() != tag(xml, "MD5ChecksumPointData").upper():
            die(f"{s['bullet']}: source data.bin MD5 mismatch")
        sample_path = root / r["sample_path"]
        data = sample_path.read_bytes()
        if data != src:
            die(f"{s['bullet']}: sample bytes differ from bindata/data.bin")
        n = sx * sy
        if len(data) != 4 * n or r["value_count"] != n or r["sample_size_bytes"] != 4 * n \
                or (r["size_x"], r["size_y"]) != (sx, sy) or r["shape"] != [sy, sx]:
            die(f"{s['bullet']}: size/shape mismatch")
        sha = hashlib.sha256(data).hexdigest()
        if sha != r["sha256"] or sha in hashes:
            die(f"{s['bullet']}: sha256 mismatch or duplicate sample")
        hashes.add(sha)
        u = array("I")
        u.frombytes(data)
        f = array("f")
        f.frombytes(data)
        nan = 0
        lo, hi = math.inf, -math.inf
        for bits, val in zip(u, f):
            if val != val or val in (math.inf, -math.inf):
                if bits != CANON:
                    die(f"{s['bullet']}: non-canonical non-finite bit pattern {bits:#010x}")
                nan += 1
            else:
                if val < lo:
                    lo = val
                if val > hi:
                    hi = val
        if nan != r["nan_count"] or lo != r["finite_min"] or hi != r["finite_max"]:
            die(f"{s['bullet']}: recomputed nan={nan} min={lo!r} max={hi!r} differ from index "
                f"({r['nan_count']}, {r['finite_min']!r}, {r['finite_max']!r})")
        if nan / n > 0.60:
            die(f"{s['bullet']}: NaN fraction {nan / n:.3f} > 0.6")
        if not hi > lo:
            die(f"{s['bullet']}: constant finite surface")
        distinct = len(set(u) - {CANON})
        if distinct != r["distinct_finite"] or distinct < 10000:
            die(f"{s['bullet']}: distinct finite values {distinct} (index {r['distinct_finite']})")
        serials.add(tag(xml, "Serial"))
        total_bytes += len(data)
        total_vals += n
        total_nan += nan

    man = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    ser = [x for x in man["series"] if x["id"] == SERIES_ID]
    if len(ser) != 1 or [x["id"] for x in man["series"] if x.get("role") == "primary"] != [SERIES_ID]:
        die("manifest must declare exactly one primary series with the expected id")
    ser = ser[0]
    if ser["sample_count"] != len(sel) or ser["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
            f"!= realized {len(sel)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        die("primary output exceeds 1 GB")
    vals = sorted(r["value_count"] for r in rows)
    print(f"verify ok samples={len(sel)} bytes={total_bytes} values={total_vals} "
          f"nan_fraction={total_nan / total_vals:.4f} median_values={vals[len(vals) // 2]} "
          f"serials={sorted(serials)}")


if __name__ == "__main__":
    main()
