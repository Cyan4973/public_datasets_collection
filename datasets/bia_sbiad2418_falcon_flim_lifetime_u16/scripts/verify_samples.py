#!/usr/bin/env python3
"""Independent verification of the S-BIAD2418 lifetime samples.

Does not import the build code or tiff_layout.py: it walks the TIFF IFD
chain itself, re-derives the plane-1 byte range from IFD1's StripOffsets /
StripByteCounts, checks the downloaded plane digest, compares every sample
byte-for-byte with the plane, recomputes the statistics and the zero-share
policy, and checks the manifest totals against the realized output.
"""
from __future__ import annotations

import csv
import hashlib
import json
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "bia_sbiad2418_falcon_flim_lifetime_u16"
SERIES_ID = "falcon_flim_fast_lifetime_u16"
MAX_ZERO_SHARE = 0.5
MIN_SAMPLES = 8


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def ifd_entries(header: bytes, tail: bytes, base: int) -> list[dict[int, tuple]]:
    sizes = {3: 2, 4: 4}
    out = []
    off = struct.unpack_from("<I", header, 4)[0]
    while off:
        p = off - base
        n = struct.unpack_from("<H", tail, p)[0]
        ent = {}
        for i in range(n):
            tag, typ, cnt, val = struct.unpack_from("<HHI4s", tail, p + 2 + 12 * i)
            if typ not in sizes:
                continue
            nb = sizes[typ] * cnt
            raw = val[:nb] if nb <= 4 else tail[struct.unpack("<I", val)[0] - base:][:nb]
            ent[tag] = struct.unpack("<" + ("H" if typ == 3 else "I") * cnt, raw)
        out.append(ent)
        off = struct.unpack_from("<I", tail, p + 2 + 12 * n)[0]
    return out


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    dl = data_root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    with (recipe_dir / "scripts" / "selection.tsv").open(newline="", encoding="utf-8") as h:
        selection = {r["file_name"]: r for r in csv.DictReader((l for l in h if not l.startswith("#")), delimiter="\t")}
    index = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    stats_doc = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())

    seen_files = set()
    total = 0
    for row in index:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(key) != want:
                fail(f"index field {key}={row.get(key)!r}")
        name = row["source_file"].split("/")[-1]
        sel = selection.get(name) or fail(f"sample not in selection: {name}")
        seen_files.add(name)
        stem = name[:-4]
        header = (dl / "tiff" / f"{stem}.header").read_bytes()
        tail = (dl / "tiff" / f"{stem}.tail").read_bytes()
        ifds = ifd_entries(header, tail, int(sel["ifd0_offset"]))
        if len(ifds) != 2:
            fail(f"{stem}: {len(ifds)} IFDs")
        ifd1 = ifds[1]
        w, h = ifd1[256][0], ifd1[257][0]
        if ifd1[258][0] != 16 or ifd1.get(259, (1,))[0] != 1:
            fail(f"{stem}: IFD1 not uncompressed 16-bit")
        offs, cnts = ifd1[273], ifd1[279]
        start, length = offs[0], sum(cnts)
        if any(offs[i] + cnts[i] != offs[i + 1] for i in range(len(offs) - 1)):
            fail(f"{stem}: IFD1 strips not contiguous")
        if length != w * h * 2 or start != int(sel["plane1_offset"]) or (w, h) != (int(sel["width"]), int(sel["height"])):
            fail(f"{stem}: IFD1 range {start}+{length} / {w}x{h} disagrees with selection")
        if row["shape"] != [h, w] or row["value_count"] != w * h or row["sample_size_bytes"] != length:
            fail(f"{stem}: index shape/size mismatch")
        plane = (dl / "planes" / f"{stem}.lifetime_plane1.u16le").read_bytes()
        digest = hashlib.sha256(plane).hexdigest()
        if digest != row["plane_sha256"] or (sel["plane_sha256"] != "-" and digest != sel["plane_sha256"]):
            fail(f"{stem}: plane digest mismatch")
        sample_path = data_root / row["sample_path"]
        sample = sample_path.read_bytes()
        if sample != plane:
            fail(f"{stem}: sample bytes differ from IFD1 plane bytes")
        vals = array("H")
        vals.frombytes(sample)
        if sys.byteorder != "little":
            vals.byteswap()
        vmin, vmax = min(vals), max(vals)
        zeros, clipped = vals.count(0), vals.count(65535)
        if vmin == vmax:
            fail(f"{stem}: constant sample")
        if (vmin, vmax) != (row["min"], row["max"]):
            fail(f"{stem}: min/max mismatch {vmin},{vmax} vs {row['min']},{row['max']}")
        if abs(zeros / len(vals) - row["zero_share"]) > 1e-5 or abs(clipped / len(vals) - row["clip_65535_share"]) > 1e-5:
            fail(f"{stem}: zero/clip share mismatch")
        if zeros / len(vals) > MAX_ZERO_SHARE:
            fail(f"{stem}: zero share {zeros / len(vals):.4f} above policy")
        if zeros + clipped >= len(vals) * 0.99:
            fail(f"{stem}: degenerate (sentinel-only) sample")
        total += len(sample)
        print(f"ok {stem} {w}x{h} zero={zeros / len(vals):.4f} clip={clipped / len(vals):.5f} min={vmin} max={vmax}")

    dropped = {d["file_name"]: d["reason"] for d in stats_doc["dropped"]}
    for name in selection:
        if name not in seen_files and name not in dropped:
            fail(f"selected file neither emitted nor dropped: {name}")
    for d in stats_doc["per_sample"]:
        if d["file_name"] in dropped and dropped[d["file_name"]].startswith("zero_share") and d["zero_share"] <= MAX_ZERO_SHARE:
            fail(f"{d['file_name']} dropped without cause")
    if len(index) < MIN_SAMPLES:
        fail(f"only {len(index)} samples")
    files = sorted((data_root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(files) != len(index):
        fail("stray or missing sample files")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        fail(f"manifest declares {series['sample_count']} samples / {series['total_size_bytes']} B; "
             f"realized {len(index)} / {total}")
    counts = sorted(r["value_count"] for r in index)
    if counts[len(counts) // 2] < 1000 or total > 1_000_000_000:
        fail("floor/cap violated")
    print(f"verify_summary samples={len(index)} dropped={len(dropped)} total_bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
