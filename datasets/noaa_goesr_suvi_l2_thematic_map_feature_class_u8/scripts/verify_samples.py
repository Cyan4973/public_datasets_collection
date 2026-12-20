#!/usr/bin/env python3
"""Independent verifier for noaa_goesr_suvi_l2_thematic_map_feature_class_u8.

Re-decodes every pinned FITS file with its own card scanner (does not import
suvi_fits.py), recomputes the FITS DATASUMs with array-based arithmetic,
re-applies the shared skip policy (EMPTY/DEGRADED flags; one code >= 95% of
pixels or fewer than 3 distinct codes), and checks that the emitted samples,
samples.jsonl and skipped.tsv match exactly, then checks manifest totals and
degeneracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tomllib
from array import array
from collections import Counter

SIDE = 1280
NPIX = SIDE * SIDE
CARD = 80
REC = 2880
EXPECTED_TABLE = {0: "unlabeled", 1: "empty_outer_space", 3: "bright_region", 4: "filament",
                  5: "prominence", 6: "coronal_hole", 7: "quiet_sun", 8: "limb", 9: "flare"}
EXPECTED_ORDER = [0, 1, 3, 4, 5, 6, 7, 8, 9]
MODE_LIMIT = 0.95
MIN_DISTINCT = 3
SERIES_ID = "thematic_class_u8"


def fail(msg: str) -> None:
    sys.exit(f"VERIFY FAIL: {msg}")


def scan_header(buf: bytes, start: int) -> tuple[dict, int]:
    """Return (keyword -> raw value string, offset of data unit)."""
    kv: dict = {}
    i = start
    while i + CARD <= len(buf):
        card = buf[i:i + CARD].decode("ascii")
        i += CARD
        if card.startswith("END") and card[3:].strip() == "":
            return kv, ((i - 1) // REC + 1) * REC
        if card[8:10] == "= ":
            kv.setdefault(card[:8].strip(), card[10:])
    fail("END card not found")
    raise AssertionError


def sval(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("'"):
        return raw[1:].split("'", 1)[0].strip()
    return raw.split("/", 1)[0].strip()


def ival(kv: dict, key: str) -> int:
    return int(sval(kv[key]))


def ones_sum(unit: bytes) -> int:
    words = array("I")
    if words.itemsize != 4:
        fail("platform array('I') is not 32-bit")
    words.frombytes(unit)
    if sys.byteorder == "little":
        words.byteswap()
    s = sum(words)
    while s > 0xFFFFFFFF:
        s = (s >> 32) + (s & 0xFFFFFFFF)
    return s


def decode(path: str) -> dict:
    buf = open(path, "rb").read()
    kv, data = scan_header(buf, 0)
    if sval(kv.get("SIMPLE", "")) != "T":
        fail(f"{path}: SIMPLE")
    if (ival(kv, "BITPIX"), ival(kv, "NAXIS"), ival(kv, "NAXIS1"), ival(kv, "NAXIS2")) != (8, 2, SIDE, SIDE):
        fail(f"{path}: BITPIX/NAXIS/shape")
    for key, ok in (("BZERO", {"0", "0.0"}), ("BSCALE", {"1", "1.0"})):
        if key in kv and sval(kv[key]) not in ok:
            fail(f"{path}: {key}={sval(kv[key])}")
    if "BLANK" in kv:
        fail(f"{path}: BLANK present")
    unit_len = -(-NPIX // REC) * REC
    unit = buf[data:data + unit_len]
    if "DATASUM" in kv and ones_sum(unit) != int(sval(kv["DATASUM"])):
        fail(f"{path}: primary DATASUM")
    image = unit[:NPIX]
    ext, tdata = scan_header(buf, data + unit_len)
    if sval(ext.get("XTENSION", "")) != "BINTABLE":
        fail(f"{path}: no BINTABLE")
    w, n = ival(ext, "NAXIS1"), ival(ext, "NAXIS2")
    tab_unit = buf[tdata:tdata + (-(-(w * n) // REC)) * REC]
    if "DATASUM" in ext and ones_sum(tab_unit) != int(sval(ext["DATASUM"])):
        fail(f"{path}: label table DATASUM")
    if (sval(ext["TFORM1"]), sval(ext["TFORM2"])) != ("B", "22A"):
        fail(f"{path}: TFORMs")
    order, table = [], {}
    for r in range(n):
        row = tab_unit[r * w:(r + 1) * w]
        order.append(row[0])
        table[row[0]] = row[1:].rstrip(b"\x00 ").decode("ascii")
    if order != EXPECTED_ORDER or table != EXPECTED_TABLE:
        fail(f"{path}: label table {table}")
    return {
        "buf": buf,
        "image": image,
        "empty": sval(kv["EMPTY"]) == "T",
        "degraded": sval(kv["DEGRADED"]) == "T",
        "date_beg": sval(kv.get("DATE-BEG", kv.get("DATE-OBS", "''"))),
        "inst_id": sval(kv.get("INST_ID", "''")),
        "orb_slot": sval(kv.get("ORB_SLOT", "''")),
        "data_src": sval(kv.get("DATA_SRC", "''")),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--dataset-id", required=True)
    a = ap.parse_args()
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        fail(f"unexpected manifest series {sorted(series)}")
    lines = [ln.rstrip("\n").split("\t") for ln in open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8") if ln.strip()]
    cols = lines[0]
    sources = [dict(zip(cols, ln)) for ln in lines[1:]]
    idx_dir = os.path.join(a.data_root, "index", a.dataset_id)
    rows = [json.loads(ln) for ln in open(os.path.join(idx_dir, "samples.jsonl"), encoding="utf-8") if ln.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path rows")
    skipped_listed = {ln.split("\t")[0] for ln in open(os.path.join(idx_dir, "skipped.tsv"), encoding="utf-8").read().splitlines()[1:] if ln}

    expected_paths, expected_skips = [], set()
    overall = Counter()
    per_sat = Counter()
    for src in sources:
        path = os.path.join(a.data_root, "downloads", a.dataset_id, "fits", src["filename"])
        d = decode(path)
        if len(d["buf"]) != int(src["size_bytes"]) or hashlib.md5(d["buf"]).hexdigest() != src["etag_md5"]:
            fail(f"{src['filename']}: size/md5 differs from pin")
        stamp = d["date_beg"][:19].replace("-", "").replace(":", "")
        if stamp != src["start"]:
            fail(f"{src['filename']}: DATE-BEG {d['date_beg']} != {src['start']}")
        hist = Counter(d["image"])
        if set(hist) - set(EXPECTED_ORDER):
            fail(f"{src['filename']}: codes outside table {sorted(set(hist) - set(EXPECTED_ORDER))}")
        degenerate = max(hist.values()) >= MODE_LIMIT * NPIX or len(hist) < MIN_DISTINCT
        if d["empty"] or d["degraded"] or degenerate:
            expected_skips.add(src["filename"])
            continue
        rel = f"samples/{a.dataset_id}/{SERIES_ID}/g{src['satellite']}_{src['start']}.u8"
        expected_paths.append(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"missing index row for {rel}")
        sample = open(os.path.join(a.data_root, rel), "rb").read()
        if sample != d["image"]:
            fail(f"{rel}: bytes differ from FITS primary image")
        want = {
            "dataset_id": a.dataset_id, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": NPIX, "value_count": NPIX,
            "shape": [SIDE, SIDE], "satellite": f"GOES-{src['satellite']}", "file_prefix": src["prefix"],
            "product_version": src["version"], "source_key": src["key"], "source_md5": src["etag_md5"],
            "inst_id": d["inst_id"], "orb_slot": d["orb_slot"], "data_src": d["data_src"],
            "min": min(hist), "max": max(hist), "class_histogram": {str(k): v for k, v in sorted(hist.items())},
            "sha256": hashlib.sha256(sample).hexdigest(),
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{rel}: index field {k}={row.get(k)!r} expected {v!r}")
        overall.update(hist)
        per_sat[src["satellite"]] += 1

    if sorted(expected_paths) != sorted(by_path):
        fail(f"index rows != expected samples ({len(by_path)} vs {len(expected_paths)})")
    if expected_skips != skipped_listed:
        fail(f"skipped.tsv {sorted(skipped_listed)} != expected skips {sorted(expected_skips)}")
    sample_dir = os.path.join(a.data_root, "samples", a.dataset_id, SERIES_ID)
    on_disk = {f"samples/{a.dataset_id}/{SERIES_ID}/{n}" for n in os.listdir(sample_dir)}
    if on_disk != set(by_path):
        fail(f"sample directory has {len(on_disk)} files, index has {len(by_path)}")
    s = series[SERIES_ID]
    total = NPIX * len(by_path)
    if s.get("sample_count") != len(by_path) or s.get("total_size_bytes") != total:
        fail(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} != {len(by_path)}/{total}")
    for sat in ("16", "18", "19"):
        if per_sat[sat] < 10:
            fail(f"GOES-{sat} has only {per_sat[sat]} samples")
    if len(overall) < 7:
        fail(f"only {len(overall)} distinct codes across the corpus")
    if len({by_path[p]["sha256"] for p in by_path}) != len(by_path):
        fail("duplicate sample contents")
    share = {k: round(v / total, 5) for k, v in sorted(overall.items())}
    print(f"verify ok: samples={len(by_path)} skipped={len(expected_skips)} bytes={total} "
          f"per_satellite={dict(sorted(per_sat.items()))} code_share={share}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
