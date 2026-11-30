#!/usr/bin/env python3
"""Independent verification of the Hinode SOT/SP Stokes IQUV int16 samples.

Does not import build.py or sp_fits.py: it has its own FITS card walker, its own
regime table, a slice-based big->little byte swap, and struct-based statistics.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import multiprocessing as mp
import os
import struct
import tomllib
from collections import defaultdict
from datetime import datetime
from pathlib import Path

DATASET_ID = "nasa_heliocloud_hinode_sotsp_stokes_iquv_i16"
SERIES_ID = "sotsp_l1_stokes_iquv_i16"
N_WAVE, N_SLIT, N_STOKES = 112, 384, 4
N_VAL = N_WAVE * N_SLIT * N_STOKES
N_PLANE = N_WAVE * N_SLIT
EXPECTED_FILES, EXPECTED_MAPS, MIN_YEARS = 1496, 10, 4
REQUIRED = {
    "SIMPLE": "T", "BITPIX": "16", "NAXIS": "3", "NAXIS1": "112", "NAXIS2": "384", "NAXIS3": "4",
    "TELESCOP": "'HINODE  '", "INSTRUME": "'SOT/SP  '", "OBS_TYPE": "'Level 1: SP IQUV 4D array'",
    "WAVE": "'6302A   '", "SPBSHFT": "1", "BITCOMP1": "1", "BITCOMP2": "4", "IMGCOMP1": "7",
    "IMGCOMP2": "7", "QTABLE1": "7", "QTABLE2": "7", "SCN_STEP": "1", "SCN_SUM": "2",
    "CAMSSUM": "2", "CAMPSUM": "1", "CAMGAIN": "2", "SPNINT": "2", "NUM_SIDE": "1",
    "SPCCDIX0": "128", "SPCCDIX1": "895", "SPCCDIY0": "56", "SPCCDIY1": "167",
    "ROISTART": "56", "ROISTOP": "168", "SAA": "'OUT     '", "HLZ": "'OUT     '",
}
FLOAT_REQUIRED = {"EXPTIME": 1.6, "PERCENTD": 100.0}
ABSENT = ("BZERO", "BSCALE", "BLANK", "NAXIS4")


def cards_to_end(blob: bytes, start: int) -> tuple[dict, int]:
    out, i = {}, start
    while True:
        card = blob[i:i + 80]
        if len(card) < 80:
            raise ValueError("no END card")
        i += 80
        if card[:8] == b"END     ":
            break
        if card[8:10] == b"= ":
            body = card[10:].decode("ascii")
            if body.lstrip().startswith("'"):
                val = body.strip()
                val = val[:val.rfind("'") + 1]
            else:
                val = body.split("/")[0].strip()
            out[card[:8].decode("ascii").strip()] = val
    blocks = -(-(i - start) // 2880)
    return out, start + blocks * 2880


def plane_summary(vals: tuple) -> tuple:
    s = sorted(vals)
    return s[0], s[len(s) // 2], s[-1], len(set(s))


def check_one(task: tuple) -> tuple:
    row, pin, src, sample = task
    name = pin["filename"]
    blob = Path(src).read_bytes()
    errs = []
    if hashlib.md5(blob).hexdigest() != pin["md5_etag"]:
        errs.append("source MD5")
    if base64.b64encode(hashlib.sha1(blob).digest()).decode() != pin["sha1_b64"]:
        errs.append("source SHA-1")
    hdr, data_at = cards_to_end(blob, 0)
    for k, v in REQUIRED.items():
        if hdr.get(k) != v:
            errs.append(f"{k}={hdr.get(k)!r}")
    for k, v in FLOAT_REQUIRED.items():
        if k not in hdr or abs(float(hdr[k]) - v) > 1e-9:
            errs.append(f"{k}={hdr.get(k)!r}")
    errs += [f"{k} present" for k in ABSENT if k in hdr]
    if hdr.get("SLITINDX") != pin["slitindx"] or hdr.get("NSLITPOS") != pin["nslitpos"]:
        errs.append("SLITINDX/NSLITPOS vs pin")
    # the HDU after the data must be the DUMP extension ending exactly at EOF
    ext_at = data_at + -(-N_VAL * 2 // 2880) * 2880
    ext, ext_data = cards_to_end(blob, ext_at)
    if ext.get("XTENSION") != "'DUMP    '":
        errs.append(f"extension {ext.get('XTENSION')}")
    elif ext_data + -(-int(ext["NAXIS1"]) // 2880) * 2880 != len(blob):
        errs.append("HDU chain does not end at EOF")
    raw = blob[data_at:data_at + N_VAL * 2]
    le = bytearray(len(raw))
    le[0::2] = raw[1::2]
    le[1::2] = raw[0::2]
    out = Path(sample).read_bytes()
    if bytes(le) != out:
        errs.append("sample bytes differ from re-derived cube")
    if hashlib.sha256(out).hexdigest() != row.get("sample_sha256"):
        errs.append("sample sha256 vs index")
    vals = struct.unpack(f"<{N_VAL}h", out)
    summ = {s: plane_summary(vals[i * N_PLANE:(i + 1) * N_PLANE]) for i, s in enumerate("IQUV")}
    i_min, i_med, _, _ = summ["I"]
    if i_min <= 0:
        errs.append(f"Stokes I not positive (min {i_min})")
    if i_med < 1000:
        errs.append(f"Stokes I median {i_med} < 1000")
    for s in "QUV":
        if abs(summ[s][1]) > 20:
            errs.append(f"Stokes {s} median {summ[s][1]} not near 0")
    for s in "IQUV":
        if summ[s][3] < 64:
            errs.append(f"Stokes {s} has only {summ[s][3]} distinct values")
    if min(v[0] for v in summ.values()) != row["min_value"] or max(v[2] for v in summ.values()) != row["max_value"]:
        errs.append("index min/max mismatch")
    return name, errs, summ


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root, recipe = Path(a.data_dir), Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    pins = {r["filename"]: r for r in csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t")}
    rows = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl")]
    errors = []

    if len(rows) != EXPECTED_FILES or len(pins) != EXPECTED_FILES:
        errors.append(f"index rows {len(rows)} / pins {len(pins)} != {EXPECTED_FILES}")
    paths = [r["sample_path"] for r in rows]
    if len(set(paths)) != len(paths):
        errors.append("duplicate sample paths")
    if {r["source_filename"] for r in rows} != set(pins):
        errors.append("index does not cover exactly the pinned files")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.iterdir()}
    if on_disk != {Path(p).name for p in paths}:
        errors.append("sample directory holds files not in the index (or misses some)")
    hashes = [r["sample_sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        errors.append("duplicate sample payloads")

    for r in rows:
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": N_VAL * 2,
                "value_count": N_VAL}
        for k, v in want.items():
            if r.get(k) != v:
                errors.append(f"{r.get('source_filename')}: index {k}={r.get(k)!r}")
        p = root / r["sample_path"]
        if not p.is_file() or p.stat().st_size != N_VAL * 2:
            errors.append(f"{r['sample_path']}: missing or wrong size")

    # whole-map scope
    by_map = defaultdict(list)
    for p in pins.values():
        by_map[p["map"]].append(int(p["slitindx"]))
    if len(by_map) != EXPECTED_MAPS:
        errors.append(f"{len(by_map)} maps")
    for m, idx in by_map.items():
        ns = {int(p["nslitpos"]) for p in pins.values() if p["map"] == m}
        if sorted(idx) != list(range(len(idx))) or len(ns) != 1 or len(idx) != ns.pop() // 2:
            errors.append(f"map {m} incomplete")
    for m in by_map:
        ts = sorted((int(p["slitindx"]), p["date_obs"]) for p in pins.values() if p["map"] == m)
        secs = [datetime.fromisoformat(t).timestamp() for _, t in ts]
        if any(not (0 < b - a <= 6.0) for a, b in zip(secs, secs[1:])):
            errors.append(f"map {m}: slit-step time gap or disorder")
    years = {m[:4] for m in by_map}
    if len(years) < MIN_YEARS:
        errors.append(f"only {len(years)} years")

    total = sum(r["sample_size_bytes"] for r in rows)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        errors.append(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != {len(rows)}/{total}")

    if not errors:
        fits_dir = root / "downloads" / DATASET_ID / "fits"
        tasks = [(r, pins[r["source_filename"]], str(fits_dir / r["source_filename"]), str(root / r["sample_path"]))
                 for r in rows]
        with mp.Pool(min(8, os.cpu_count() or 1)) as pool:
            for name, errs, _ in pool.imap_unordered(check_one, tasks, chunksize=8):
                errors += [f"{name}: {e}" for e in errs]

    if errors:
        for e in errors[:50]:
            print("FAIL", e)
        raise SystemExit(f"verify failed with {len(errors)} problem(s)")
    print(f"verify ok samples={len(rows)} bytes={total} maps={len(by_map)} years={sorted(years)}")


if __name__ == "__main__":
    main()
