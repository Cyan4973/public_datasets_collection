#!/usr/bin/env python3
"""Independently re-derive every PHA sample from the local FUSE 1A TTAG files.

Deliberately does not import fuse_ttag.py: inflation uses a streaming
zlib.decompressobj, FITS headers are parsed by a separate card reader, and the
event table is unpacked row by row with struct (big-endian >f h h B) rather
than by byte slicing. Also checks index rows, manifest totals, scope and
degeneracy.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "mast_fuse_fuv_ttag_raw_pha_u8"
SERIES_ID = "fuse_1a_ttag_raw_pha_u8"
EXPECTED_FILES = 445
EXPECTED_EVENTS = 115115574
ROW = struct.Struct(">fhhB")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def inflate(path: Path) -> tuple[bytes, int, int]:
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    parts = []
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            parts.append(d.decompress(chunk))
    parts.append(d.flush())
    if not d.eof or d.unused_data:
        fail(f"{path.name}: gzip stream incomplete or has trailing members")
    raw = b"".join(parts)
    tail = path.read_bytes()[-8:]
    crc, isize = struct.unpack("<II", tail)
    return raw, crc, isize


def header(raw: bytes, start: int) -> tuple[dict, int]:
    cards = {}
    pos = start
    while pos + 2880 <= len(raw):
        for i in range(36):
            c = raw[pos + 80 * i: pos + 80 * (i + 1)].decode("ascii")
            k = c[:8].rstrip()
            if k == "END":
                return cards, pos + 2880
            if c[8:10] == "= ":
                v = c[10:]
                if v.lstrip().startswith("'"):
                    v = v.lstrip()[1:].split("'")[0].rstrip()
                else:
                    v = v.split("/")[0].strip()
                cards.setdefault(k, v)
        pos += 2880
    fail(f"header at {start} has no END")
    return {}, 0


def check_file(path: Path, row: dict) -> tuple[bytes, dict]:
    raw, crc, isize = inflate(path)
    if f"{crc:08x}" != row["gzip_crc32"] or isize != int(row["gzip_isize"]) or len(raw) != isize:
        fail(f"{path.name}: gzip trailer/size differs from pin")
    if zlib.crc32(raw) != crc:
        fail(f"{path.name}: CRC32 mismatch")
    p, off = header(raw, 0)
    want_p = {"TELESCOP": "FUSE", "INSTRUME": "FUV", "INSTMODE": "TTAG", "DETECTOR": "1A",
              "FILETYPE": "RAW PHOTON ADDRESS", "NAXIS": "0", "EXP_STAT": "0"}
    for k, v in want_p.items():
        if p.get(k, "").upper() != v:
            fail(f"{path.name}: primary {k}={p.get(k)!r}")
    try:
        hv_min = int(p.get("DET1HVAL", ""))
        hv_max = int(p.get("DET1HVAH", ""))
    except ValueError:
        fail(f"{path.name}: primary DET1HVAL/DET1HVAH not integers")
    # Segment 1A at operating HV (science settings 127-164) for the whole exposure.
    if not 100 <= hv_min <= hv_max <= 255:
        fail(f"{path.name}: segment 1A not at operating HV throughout (DET1HVAL={hv_min}, DET1HVAH={hv_max})")
    e, doff = header(raw, off)
    want_e = {"XTENSION": "BINTABLE", "EXTNAME": "EVENTS", "NAXIS1": "9", "TFIELDS": "4",
              "TTYPE1": "TIME", "TFORM1": "1E", "TTYPE2": "X", "TFORM2": "1I",
              "TTYPE3": "Y", "TFORM3": "1I", "TTYPE4": "PHA", "TFORM4": "1B", "PCOUNT": "0"}
    for k, v in want_e.items():
        if e.get(k, "").upper() != v:
            fail(f"{path.name}: events {k}={e.get(k)!r}")
    for k in ("TZERO4", "TSCAL4"):
        if k in e:
            fail(f"{path.name}: events has {k}")
    n = int(e["NAXIS2"])
    if n != int(p["NEVENTS"]) or n != int(row["nevents"]):
        fail(f"{path.name}: NAXIS2 {n} vs NEVENTS {p['NEVENTS']} vs pin {row['nevents']}")
    pha = bytearray(n)
    decreases = 0
    prev_t = float("-inf")
    for i, (t, x, y, h) in enumerate(ROW.iter_unpack(raw[doff:doff + 9 * n])):
        if not (0 <= x <= 16383 and 0 <= y <= 1023 and 0 <= h <= 31):
            fail(f"{path.name}: row {i} out of documented range x={x} y={y} pha={h}")
        if t < prev_t:
            decreases += 1
        prev_t = t
        pha[i] = h
    return bytes(pha), {"time_decreases": decreases}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    data = a.data_dir
    downloads = data / "downloads" / DATASET_ID
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = {s["id"]: s for s in manifest["series"]}[SERIES_ID]

    with (a.recipe_dir / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    with (downloads / "download_plan.tsv").open(newline="") as fh:
        plan = {r["filename"]: r["sha256"] for r in csv.DictReader(fh, delimiter="\t")}
    if len(sources) != EXPECTED_FILES or len({r["obs_dir"] for r in sources}) != EXPECTED_FILES:
        fail("sources.tsv must list one file per observation directory, 445 in total")
    for r in sources:
        if not r["filename"].endswith("1attagfraw.fit.gz") or r["obs_dir"][0] in "ms":
            fail(f"sources.tsv row out of selection rules: {r['filename']}")

    index_path = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_source = {r["source_file"]: r for r in rows}
    if len(rows) != EXPECTED_FILES or len(by_source) != EXPECTED_FILES:
        fail(f"index has {len(rows)} rows, expected {EXPECTED_FILES}")
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if len(on_disk) != EXPECTED_FILES:
        fail(f"{len(on_disk)} files in {out_dir}, expected {EXPECTED_FILES}")

    hist = collections.Counter()
    total = 0
    digests = set()
    total_decreases = 0
    files_with_decreases = 0
    for src in sources:
        name = src["filename"]
        path = downloads / "ttag" / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != plan.get(name):
            fail(f"{name}: sha256 differs from download_plan.tsv")
        pha, info = check_file(path, src)
        idx = by_source.get(name)
        if idx is None:
            fail(f"{name}: missing from index")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                  "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(pha),
                  "value_count": len(pha)}
        for k, v in expect.items():
            if idx.get(k) != v:
                fail(f"{name}: index {k}={idx.get(k)!r}, expected {v!r}")
        sample = data / idx["sample_path"]
        if sample.parent != out_dir:
            fail(f"{name}: sample path outside series directory")
        if sample.read_bytes() != pha:
            fail(f"{name}: sample bytes differ from independently decoded PHA column")
        c = collections.Counter(pha)
        mode_share = c.most_common(1)[0][1] / len(pha)
        # Electronic stim pulses (~1e4 per exposure at PHA 15/16) dominate short,
        # faint exposures (observed maximum mode share 0.88); 0.95 / 20 is a backstop.
        if len(c) < 20 or mode_share > 0.95:
            fail(f"{name}: degenerate PHA distribution (distinct={len(c)}, mode share={mode_share:.3f})")
        if (idx["min_value"], idx["max_value"]) != (min(pha), max(pha)):
            fail(f"{name}: index min/max mismatch")
        d = hashlib.sha256(pha).hexdigest()
        if d in digests or d != idx["sample_sha256"]:
            fail(f"{name}: duplicate PHA stream or sha mismatch")
        digests.add(d)
        if len(pha) < 1000:
            fail(f"{name}: below 1,000 events")
        total_decreases += info["time_decreases"]
        files_with_decreases += info["time_decreases"] > 0
        hist.update(c)
        total += len(pha)

    if total != EXPECTED_EVENTS:
        fail(f"total events {total} != {EXPECTED_EVENTS}")
    if series["sample_count"] != EXPECTED_FILES or series["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes do not match realized output")
    if set(hist) - set(range(32)) or len(hist) != 32:
        fail(f"aggregate PHA alphabet is not exactly 0-31: {sorted(hist)}")
    sizes = sorted(r["value_count"] for r in rows)
    median = (sizes[221] + sizes[222]) / 2 if len(sizes) % 2 == 0 else sizes[len(sizes) // 2]
    if median < 1000:
        fail(f"median sample {median} < 1000 values")
    years = collections.Counter(r["date_obs"][:4] for r in rows)
    if not set(map(str, range(1999, 2008))) <= set(years):
        fail(f"scope: years 1999-2007 not all represented: {sorted(years)}")
    print(json.dumps({
        "verified_samples": len(rows), "total_values": total, "median_values": median,
        "min_values": sizes[0], "max_values": sizes[-1], "years": dict(sorted(years.items())),
        "files_with_time_decreases": files_with_decreases, "time_decreases": total_decreases,
        "pha_histogram": [hist[k] for k in range(32)],
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
