#!/usr/bin/env python3
"""GOES-R SUVI L2 thematic map (suvi-l2-thmap) FITS helper. Pure stdlib.

Subcommands
  header   --file F                 print primary-header keywords (JSON) of a
                                    file or a header-only range-GET prefix
  validate --file F --size N --md5 H --satellite G --start T
                                    full semantic validation of one map file
  build    --sources TSV --downloads DIR --data-root DIR --dataset-id ID
           --series-id SID          emit raw uint8 samples + samples.jsonl

Product layout (checked, not assumed): primary HDU BITPIX=8, NAXIS=2,
NAXIS1=NAXIS2=1280 (thematic class code per pixel, row-major, NAXIS1 fastest),
no BZERO/BSCALE/BLANK, EMPTY/DEGRADED logical flags; one BINTABLE extension
with 9 rows (TFORM1 'B' = Thematic Map Value, TFORM2 '22A' = Feature Name).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys

BLOCK = 2880
NAX = 1280
IMG_BYTES = NAX * NAX  # 1,638,400
FILE_BYTES = 1653120
# Expected NCEI label table (BINTABLE extension), identical in v1-0-2 and v1-0-3.
LABELS = [
    (0, "unlabeled"),
    (1, "empty_outer_space"),
    (3, "bright_region"),
    (4, "filament"),
    (5, "prominence"),
    (6, "coronal_hole"),
    (7, "quiet_sun"),
    (8, "limb"),
    (9, "flare"),
]
ALLOWED = bytes(code for code, _ in LABELS)
# Degenerate-map policy (shared with verify_samples.py): a map is not emitted
# if one code holds >= 95% of the pixels or fewer than 3 distinct codes occur.
MAX_MODE_SHARE = 0.95
MIN_CODES = 3
KEY_RE = re.compile(
    r"^(dr|dn)_suvi-l2-thmap_g(16|18|19)_s(\d{8}T\d{6})Z_e(\d{8}T\d{6})Z_v(\d+-\d+-\d+)\.fits$"
)


def parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and end + 1 < len(raw) and raw[end + 1] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip() if end != -1 else raw[1:].rstrip()
    val = raw.split("/", 1)[0].strip()
    if val == "T":
        return True
    if val == "F":
        return False
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        return val


def read_header(buf: bytes, offset: int) -> tuple[dict, int]:
    """Parse one FITS header starting at offset; return (cards, data_offset)."""
    cards: dict = {}
    pos = offset
    while True:
        block = buf[pos:pos + BLOCK]
        if len(block) < BLOCK:
            raise ValueError(f"truncated header at byte {pos}")
        pos += BLOCK
        for i in range(36):
            card = block[i * 80:(i + 1) * 80].decode("ascii")
            key = card[:8].rstrip()
            if key == "END":
                return cards, pos
            if card[8:10] == "= " and key not in cards:
                cards[key] = parse_value(card[10:])


def datasum(data: bytes) -> int:
    """FITS 32-bit ones-complement sum of a block-padded data unit."""
    total = 0
    step = 1 << 20
    for i in range(0, len(data), step):
        chunk = data[i:i + step]
        total += sum(struct.unpack(f">{len(chunk) // 4}I", chunk))
    while total >> 32:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def decode_file(buf: bytes) -> dict:
    """Fully decode and validate one thematic-map file; raise ValueError."""
    if len(buf) != FILE_BYTES:
        raise ValueError(f"size {len(buf)} != {FILE_BYTES}")
    hdr, data_off = read_header(buf, 0)
    if hdr.get("SIMPLE") is not True:
        raise ValueError("SIMPLE != T")
    if hdr.get("BITPIX") != 8 or hdr.get("NAXIS") != 2:
        raise ValueError(f"BITPIX/NAXIS {hdr.get('BITPIX')}/{hdr.get('NAXIS')}")
    if hdr.get("NAXIS1") != NAX or hdr.get("NAXIS2") != NAX:
        raise ValueError(f"shape {hdr.get('NAXIS1')}x{hdr.get('NAXIS2')}")
    if hdr.get("BZERO", 0) not in (0, 0.0) or hdr.get("BSCALE", 1) not in (1, 1.0):
        raise ValueError("BZERO/BSCALE present with non-identity value")
    if "BLANK" in hdr:
        raise ValueError("BLANK keyword present")
    if hdr.get("TITLE") != "SUVI Level 2 Thematic Map Image":
        raise ValueError(f"TITLE {hdr.get('TITLE')!r}")
    if not isinstance(hdr.get("EMPTY"), bool) or not isinstance(hdr.get("DEGRADED"), bool):
        raise ValueError("EMPTY/DEGRADED flags missing")
    unit = buf[data_off:data_off + padded(IMG_BYTES)]
    if len(unit) != padded(IMG_BYTES):
        raise ValueError("truncated primary data unit")
    if "DATASUM" in hdr and int(str(hdr["DATASUM"])) != datasum(unit):
        raise ValueError("primary DATASUM mismatch")
    img = unit[:IMG_BYTES]
    if unit[IMG_BYTES:].strip(b"\0"):
        raise ValueError("non-zero padding after primary image")
    ext_off = data_off + padded(IMG_BYTES)
    ext, tab_off = read_header(buf, ext_off)
    if ext.get("XTENSION") != "BINTABLE" or ext.get("TFIELDS") != 2:
        raise ValueError("extension is not the 2-field label BINTABLE")
    if (ext.get("TFORM1"), ext.get("TFORM2")) != ("B", "22A"):
        raise ValueError(f"label TFORMs {ext.get('TFORM1')!r}/{ext.get('TFORM2')!r}")
    width, rows = ext.get("NAXIS1"), ext.get("NAXIS2")
    if width != 23:
        raise ValueError(f"label row width {width}")
    tab_unit = buf[tab_off:tab_off + padded(width * rows)]
    if "DATASUM" in ext and int(str(ext["DATASUM"])) != datasum(tab_unit):
        raise ValueError("label table DATASUM mismatch")
    labels = []
    for r in range(rows):
        row = tab_unit[r * width:(r + 1) * width]
        labels.append((row[0], row[1:].split(b"\0", 1)[0].decode("ascii").rstrip()))
    if labels != LABELS:
        raise ValueError(f"label table differs from pinned NCEI table: {labels}")
    if tab_off + padded(width * rows) != len(buf):
        raise ValueError("unexpected trailing HDUs")
    bad = img.translate(None, ALLOWED)
    if bad:
        raise ValueError(f"pixel codes outside {sorted(ALLOWED)}: e.g. {bad[0]}")
    hist = {code: img.count(bytes([code])) for code, _ in LABELS}
    return {"header": hdr, "image": img, "hist": hist, "labels": labels}


def degenerate_reason(hist: dict) -> str:
    nonzero = sum(1 for v in hist.values() if v)
    mode = max(hist.values())
    if mode >= MAX_MODE_SHARE * IMG_BYTES:
        return f"mode_share {mode / IMG_BYTES:.4f} >= {MAX_MODE_SHARE}"
    if nonzero < MIN_CODES:
        return f"only {nonzero} distinct codes"
    return ""


def cmd_header(args) -> int:
    buf = open(args.file, "rb").read()
    hdr, data_off = read_header(buf, 0)
    hdr["_DATA_OFFSET"] = data_off
    print(json.dumps(hdr, sort_keys=True))
    return 0


def expect_identity(hdr: dict, satellite: str, start: str) -> None:
    obs = str(hdr.get("DATE-BEG") or hdr.get("DATE-OBS"))
    stamp = obs[:19].replace("-", "").replace(":", "")
    if stamp != start:
        raise ValueError(f"DATE-BEG {obs!r} does not match file start {start}")
    want_fm = {"16": "FM1", "17": "FM2", "18": "FM3", "19": "FM4"}[satellite]
    if str(hdr.get("INST_ID")) != want_fm:
        raise ValueError(f"INST_ID {hdr.get('INST_ID')!r} != {want_fm} for GOES-{satellite}")


def cmd_validate(args) -> int:
    buf = open(args.file, "rb").read()
    if len(buf) != args.size:
        sys.exit(f"size {len(buf)} != pinned {args.size}")
    md5 = hashlib.md5(buf).hexdigest()
    if args.md5 and md5 != args.md5:
        sys.exit(f"md5 {md5} != pinned ETag {args.md5}")
    try:
        dec = decode_file(buf)
        expect_identity(dec["header"], args.satellite, args.start)
    except ValueError as exc:
        sys.exit(f"invalid thematic map: {exc}")
    h = dec["header"]
    print("\t".join([md5, f"EMPTY={'T' if h['EMPTY'] else 'F'}", f"DEGRADED={'T' if h['DEGRADED'] else 'F'}",
                     "hist=" + ",".join(f"{k}:{v}" for k, v in dec["hist"].items() if v)]))
    return 0


def read_sources(path: str) -> list[dict]:
    lines = [ln.rstrip("\n") for ln in open(path, encoding="utf-8") if ln.strip()]
    cols = lines[0].split("\t")
    return [dict(zip(cols, ln.split("\t"))) for ln in lines[1:]]


def cmd_build(args) -> int:
    sources = read_sources(args.sources)
    out_dir = os.path.join(args.data_root, "samples", args.dataset_id, args.series_id)
    idx_dir = os.path.join(args.data_root, "index", args.dataset_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    rows, skipped = [], []
    for src in sources:
        path = os.path.join(args.downloads, "fits", src["filename"])
        buf = open(path, "rb").read()
        if len(buf) != int(src["size_bytes"]):
            sys.exit(f"FATAL: {src['filename']} size {len(buf)} != {src['size_bytes']}")
        md5 = hashlib.md5(buf).hexdigest()
        if md5 != src["etag_md5"]:
            sys.exit(f"FATAL: {src['filename']} md5 {md5} != pinned {src['etag_md5']}")
        try:
            dec = decode_file(buf)
            expect_identity(dec["header"], src["satellite"], src["start"])
        except ValueError as exc:
            sys.exit(f"FATAL: {src['filename']}: {exc}")
        h = dec["header"]
        if h["EMPTY"] or h["DEGRADED"]:
            skipped.append((src["filename"], f"EMPTY={h['EMPTY']} DEGRADED={h['DEGRADED']}"))
            print(f"skip {src['filename']}: EMPTY={h['EMPTY']} DEGRADED={h['DEGRADED']}")
            continue
        reason = degenerate_reason(dec["hist"])
        if reason:
            skipped.append((src["filename"], reason))
            print(f"skip {src['filename']}: degenerate map ({reason})")
            continue
        name = f"g{src['satellite']}_{src['start']}.u8"
        rel = os.path.join("samples", args.dataset_id, args.series_id, name)
        with open(os.path.join(args.data_root, rel), "wb") as fh:
            fh.write(dec["image"])
        img = dec["image"]
        present = [k for k, v in dec["hist"].items() if v]
        rows.append({
            "dataset_id": args.dataset_id,
            "series_id": args.series_id,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(img),
            "value_count": len(img),
            "shape": [NAX, NAX],
            "axis_order": "row-major, NAXIS1 (helioprojective x) fastest, FITS storage order",
            "satellite": f"GOES-{src['satellite']}",
            "inst_id": str(h.get("INST_ID")),
            "orb_slot": str(h.get("ORB_SLOT")),
            "file_prefix": src["prefix"],
            "product_version": src["version"],
            "data_src": str(h.get("DATA_SRC")),
            "date_beg": str(h.get("DATE-BEG")),
            "selection_day": src["day"],
            "source_key": src["key"],
            "source_md5": md5,
            "source_size_bytes": len(buf),
            "min": min(present),
            "max": max(present),
            "class_histogram": {str(k): v for k, v in dec["hist"].items() if v},
            "sha256": hashlib.sha256(img).hexdigest(),
        })
        print(f"sample {name} prefix={src['prefix']} v{src['version']} codes={present}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(idx_dir, "skipped.tsv"), "w", encoding="utf-8") as fh:
        fh.write("filename\treason\n")
        for name, reason in skipped:
            fh.write(f"{name}\t{reason}\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    per_sat: dict = {}
    for r in rows:
        per_sat[r["satellite"]] = per_sat.get(r["satellite"], 0) + 1
    print(f"samples={len(rows)} skipped={len(skipped)} bytes={total} per_satellite={per_sat}")
    if not rows:
        sys.exit("FATAL: no samples emitted")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("header")
    p.add_argument("--file", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--md5", default="")
    p.add_argument("--satellite", required=True)
    p.add_argument("--start", required=True)
    p = sub.add_parser("build")
    for name in ("--sources", "--downloads", "--data-root", "--dataset-id", "--series-id"):
        p.add_argument(name, required=True)
    args = ap.parse_args()
    return {"header": cmd_header, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
