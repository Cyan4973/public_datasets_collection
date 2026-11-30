#!/usr/bin/env python3
"""Independent verifier for nasa_pds_msl_chemcam_libs_edr_spectra_u16.

Does not import ccam.py. Re-parses each product's attached ODL label with a
line-oriented OBJECT/GROUP tree parser, locates the spectra container from the
tree, decodes with array('H') + byteswap, re-applies the same quality policy,
and byte-compares the result with the emitted samples. Also checks index
fields and the manifest totals.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import re
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemcam_libs_edr_spectra_u16"
SERIES_ID = "chemcam_libs_cl5_shot_spectra_u16"
PIXELS = 6444
PLASMA_MIN_EXCESS = 500
MIN_DISTINCT = 64


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


KEY_RE = re.compile(r"^\s*([A-Z^][A-Z0-9_:^]*)\s*=\s*(.*?)\s*$")


def parse_odl(raw: bytes):
    """Return (keywords outside OBJECTs incl. GROUP members, [(path, keywords)] per OBJECT)."""
    end = raw.find(b"\r\nEND\r\n")
    if not raw.startswith(b"ODL_VERSION_ID") or end < 0:
        fail("not an attached ODL label")
    top, objects, stack, last = {}, [], [], None
    for line in raw[:end].decode("latin-1").split("\r\n"):
        if not line.strip() or line.strip().startswith("/*"):
            continue
        m = KEY_RE.match(line)
        if not m:  # continuation of a multi-line value
            if last is None:
                fail(f"orphan label line {line!r}")
            last[0][last[1]] += " " + line.strip()
            continue
        k, v = m.groups()
        if k in ("OBJECT", "GROUP"):
            stack.append((k, v, {}))
            last = None
        elif k in ("END_OBJECT", "END_GROUP"):
            kind, name, kws = stack.pop()
            if kind != k[4:] or name != v:
                fail(f"mismatched {k} = {v}")
            if kind == "OBJECT":
                objects.append(([n for _, n, _ in stack] + [name], kws))
            last = None
        else:
            in_object = any(kind == "OBJECT" for kind, _, _ in stack)
            target = stack[-1][2] if in_object else top
            if not in_object and k in target:
                target = {}  # repeated group keyword (e.g. COORDINATE_SYSTEM_NAME): keep the first
            target[k] = v
            last = (target, k)
    if stack:
        fail("unbalanced OBJECT/GROUP in label")
    return top, objects


def derive(raw: bytes):
    top, objects = parse_odl(raw)
    want = {"RECORD_BYTES": "2056", "APPLICATION_PROCESS_NAME": '"CcamSpectra"', "LASER_MODE": '"YES"',
            "DARK_SPECTRA_MODE": '"NONE"', "N_SHOTS_2_AVG": "0", "INSTRUMENT_ID": '"CHEMCAM_LIBS"'}
    flat = top
    for k, v in want.items():
        if flat.get(k) != v:
            fail(f"label {k}={flat.get(k)!r}")
    spec = [kw for path, kw in objects if path[-1] == "COLUMN" and kw.get("NAME") == '"CCAM_LIBS_SPECTRUM"']
    cont = [kw for path, kw in objects if path[-1] == "CONTAINER" and kw.get("NAME") == '"CCAM_LIBS_DATA_CONTAINER"']
    if len(spec) != 1 or len(cont) != 1:
        fail("expected one CCAM_LIBS_DATA_CONTAINER with one CCAM_LIBS_SPECTRUM")
    s, c = spec[0], cont[0]
    if (s["DATA_TYPE"], s["ITEMS"], s["ITEM_BYTES"]) != ("MSB_UNSIGNED_INTEGER", str(PIXELS), "2"):
        fail("spectrum column is not 6444 x MSB uint16")
    reps = int(c["REPETITIONS"])
    if reps != int(flat["N_SHOTS"]) or int(c["BYTES"]) != reps * PIXELS * 2:
        fail("container repetitions/bytes inconsistent")
    offset = (int(top["^CCAM_LIBS_TABLE"]) - 1) * int(top["RECORD_BYTES"]) + int(c["START_BYTE"]) - 1
    a = array.array("H")
    a.frombytes(raw[offset:offset + reps * PIXELS * 2])
    if len(a) != reps * PIXELS:
        fail("truncated container")
    if sys.byteorder == "little":
        a.byteswap()  # MSB -> host order
    return reps, a


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--data-root", required=True)
    a = p.parse_args()
    recipe, root = Path(a.recipe_dir), Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if manifest["dataset_id"] != DATASET_ID or len(series) != 1:
        fail("manifest identity")
    series = series[0]
    rows = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    ddir = root / "downloads" / DATASET_ID
    index = [json.loads(x) for x in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    by_product = {r["product_id"]: r for r in index}
    if len(by_product) != len(index):
        fail("duplicate product in index")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*.bin"))
    expect_files, dropped = [], []
    total_bytes = total_vals = sat = 0
    for r in rows:
        raw = (ddir / r["dat_filename"]).read_bytes()
        if len(raw) != int(r["file_bytes"]) or hashlib.md5(raw).hexdigest() != r["md5"]:
            fail(f"{r['dat_filename']}: size/MD5")
        reps, vals = derive(raw)
        counts = Counter(vals)
        mode = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))[0]
        vmax = max(vals)
        bad = len(counts) < MIN_DISTINCT or vmax - mode < PLASMA_MIN_EXCESS or vmax > 16383
        if bad:
            dropped.append(r["product"])
            if r["product"] in by_product:
                fail(f"{r['product']} should have been dropped by the quality policy")
            continue
        rec = by_product.get(r["product"])
        if rec is None:
            fail(f"{r['product']} missing from index")
        name = f"{int(r['ordinal']):04d}_sol{int(r['sol']):05d}_{r['product']}.bin"
        expect_files.append(name)
        le = array.array("H", vals)
        if sys.byteorder != "little":
            le.byteswap()
        payload = le.tobytes()
        got = (sdir / name).read_bytes()
        if got != payload:
            fail(f"{name}: sample bytes differ from independent decode")
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                  "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(payload),
                  "value_count": len(vals), "shape": [reps, PIXELS], "min": min(vals), "max": vmax, "mode": mode,
                  "distinct_values": len(counts), "saturated_values": counts.get(16383, 0),
                  "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                  "sha256": hashlib.sha256(payload).hexdigest()}
        for k, v in checks.items():
            if rec.get(k) != v:
                fail(f"{name}: index {k}={rec.get(k)!r} expected {v!r}")
        if len(counts) < 2:
            fail(f"{name}: constant sample")
        total_bytes += len(payload)
        total_vals += len(vals)
        sat += counts.get(16383, 0)
    if on_disk != sorted(expect_files) or len(index) != len(expect_files):
        fail(f"sample set mismatch: disk={len(on_disk)} expected={len(expect_files)} index={len(index)}")
    if series["sample_count"] != len(expect_files) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized "
             f"{len(expect_files)}/{total_bytes}")
    summary = json.loads((root / "filtered" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))
    if sorted(d["product"] for d in summary["dropped"]) != sorted(dropped):
        fail("dropped set differs from build_summary.json")
    print(f"verify ok samples={len(expect_files)} values={total_vals} bytes={total_bytes} "
          f"dropped={len(dropped)} saturated_fraction={sat / max(total_vals, 1):.6f}")


if __name__ == "__main__":
    main()
