#!/usr/bin/env python3
"""Independent verifier for swisstopo_smr25_national_map_palette_index_u8.

Does not import smr_tiff.py. It re-parses each pinned komb GeoTIFF with its
own IFD reader, re-decodes IFD0 with its own LZW decoder (accumulator bit
reader, dict string table), re-crops the tile padding, and requires the
result to equal the emitted sample byte for byte. It also checks the index
rows, the pinned sizes/SHA-256 of the downloads, the shared colour table,
sample count and total bytes against manifest.toml, and rejects constant or
degenerate rasters (fewer than 8 distinct indices, or one index >= 95%).
Mode shares >= 0.80 are reported as fill warnings.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "swisstopo_smr25_national_map_palette_index_u8"
SERIES_ID = "palette_index_u8"


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def ifd0(blob: bytes) -> dict:
    if blob[:4] != b"II*\x00":
        fail("not a classic little-endian TIFF")
    (off,) = struct.unpack_from("<I", blob, 4)
    (n,) = struct.unpack_from("<H", blob, off)
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 12: 8}
    codes = {1: "B", 2: "B", 3: "H", 4: "I", 7: "B"}
    tags = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack_from("<HHI", blob, off + 2 + 12 * i)
        if typ not in codes:
            continue
        nbytes = sizes[typ] * cnt
        pos = off + 10 + 12 * i
        if nbytes > 4:
            (pos,) = struct.unpack_from("<I", blob, pos)
        tags[tag] = list(struct.unpack_from(f"<{cnt}{codes[typ]}", blob, pos))
    return tags


def lzw(src: bytes, want: int) -> bytearray:
    out = bytearray()
    strings = {i: bytes([i]) for i in range(256)}
    nxt = 258
    bits = 9
    acc = 0
    nacc = 0
    pos = 0
    old = None
    end = len(src)
    while True:
        while nacc < bits:
            if pos >= end:
                break
            acc = (acc << 8) | src[pos]
            pos += 1
            nacc += 8
        if nacc < bits:
            break
        nacc -= bits
        code = (acc >> nacc) & ((1 << bits) - 1)
        acc &= (1 << nacc) - 1
        if code == 257:
            break
        if code == 256:
            strings = {i: bytes([i]) for i in range(256)}
            nxt, bits, old = 258, 9, None
            continue
        if old is None:
            cur = strings[code]
        else:
            if code in strings:
                cur = strings[code]
                strings[nxt] = old + cur[:1]
            elif code == nxt:
                cur = old + old[:1]
                strings[nxt] = cur
            else:
                fail(f"LZW code {code} out of range ({nxt})")
            nxt += 1
            if nxt + 1 >= (1 << bits) and bits < 12:
                bits += 1
        out += cur
        old = cur
    if len(out) != want:
        fail(f"tile decoded to {len(out)} bytes, expected {want}")
    return out


def decode(blob: bytes) -> tuple[int, int, bytearray, list[int]]:
    t = ifd0(blob)
    w, h = t[256][0], t[257][0]
    req = {258: 8, 259: 5, 262: 3, 277: 1, 284: 1}
    for tag, val in req.items():
        if t.get(tag, [None])[0] != val:
            fail(f"IFD0 tag {tag} = {t.get(tag)}, expected {val}")
    if t.get(317, [1])[0] != 1 or t.get(254, [0])[0] != 0 or t.get(339, [1])[0] != 1:
        fail("IFD0 predictor/subfile/sampleformat not as pinned")
    tw, th = t[322][0], t[323][0]
    offs, cnts = t[324], t[325]
    across = (w + tw - 1) // tw
    down = (h + th - 1) // th
    if len(offs) != across * down:
        fail("tile grid mismatch")
    img = bytearray(w * h)
    for k, (o, c) in enumerate(zip(offs, cnts)):
        if c == 0:
            fail("sparse tile")
        tile = lzw(blob[o:o + c], tw * th)
        ty, tx = divmod(k, across)
        cols = min(tw, w - tx * tw)
        for r in range(min(th, h - ty * th)):
            y = ty * th + r
            img[y * w + tx * tw:y * w + tx * tw + cols] = tile[r * tw:r * tw + cols]
    return w, h, img, t[320]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    root = args.data_root
    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text())
    with (args.recipe / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(sources):
        fail(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*.bin"))
    if on_disk != sorted(f"{s['item_id']}.bin" for s in sources):
        fail(f"sample files on disk {on_disk} do not match sources.tsv")
    by_path = {r["sample_path"]: r for r in rows}
    cmap_hashes, shas = set(), set()
    total = 0
    for src in sources:
        sp = f"samples/{DATASET_ID}/{SERIES_ID}/{src['item_id']}.bin"
        row = by_path.get(sp)
        if row is None:
            fail(f"no index row for {sp}")
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                         ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if row.get(key) != val:
                fail(f"{sp}: index {key}={row.get(key)!r}")
        blob = (root / "downloads" / DATASET_ID / src["asset_name"]).read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.sha256(blob).hexdigest() != src["sha256"]:
            fail(f"{src['asset_name']}: download size/sha256 mismatch")
        w, h, img, cmap = decode(blob)
        cmap_hashes.add(hashlib.sha256(struct.pack(f"<{len(cmap)}H", *cmap)).hexdigest())
        sample = (root / sp).read_bytes()
        if len(sample) != w * h or row["value_count"] != w * h or row["sample_size_bytes"] != w * h:
            fail(f"{sp}: size {len(sample)} / index {row['value_count']} != {w}x{h}")
        if sample != img:
            fail(f"{sp}: sample bytes differ from the independent re-decode")
        counts = [img.count(bytes((v,))) for v in range(256)]
        used = [v for v in range(256) if counts[v]]
        share = max(counts) / len(img)
        if len(used) < 8 or share >= 0.95:
            fail(f"{sp}: degenerate (distinct={len(used)}, mode_share={share:.3f})")
        if row["min"] != used[0] or row["max"] != used[-1] or row["distinct_values"] != len(used):
            fail(f"{sp}: index min/max/distinct disagree with re-decode")
        if abs(row["mode_share"] - share) > 1e-6:
            fail(f"{sp}: index mode_share disagrees with re-decode")
        sha = hashlib.sha256(sample).hexdigest()
        if row["sha256"] != sha or sha in shas:
            fail(f"{sp}: sha256 mismatch or duplicate raster")
        shas.add(sha)
        total += len(sample)
        warn = "  FILL_WARNING" if share >= 0.80 else ""
        print(f"ok {src['item_id']}: {w}x{h} distinct={len(used)} mode_share={share:.4f}{warn}", flush=True)
    if len(cmap_hashes) != 1 or cmap_hashes.pop() != sources[0]["colormap_sha256"]:
        fail("sheets do not share the pinned komb colour table")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the series entry")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes ({series[0]['sample_count']}/{series[0]['total_size_bytes']}) "
             f"!= realized ({len(rows)}/{total})")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verified {len(rows)} samples, {total} bytes")


if __name__ == "__main__":
    main()
