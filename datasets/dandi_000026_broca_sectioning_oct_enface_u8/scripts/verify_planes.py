#!/usr/bin/env python3
"""Independent re-derivation of every sample from the cached plane blocks.

Uses its own generic TIFF strip reader (walk the IFD entries, read
StripOffsets/StripByteCounts, concatenate the strips one by one), not the
slice shortcut of oct_tiff.py, then byte-compares each sample, recomputes
every index field, re-checks the 46-code lattice and the degeneracy rule,
the manifest totals, stray files and any pinned per-plane SHA-256.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "dandi_000026_broca_sectioning_oct_enface_u8"
SERIES_ID = "oct_enface_reflectivity_u8"
W, H = 1230, 1271
STRIDE = 1573800
FIRST_IFD = 8
SELECTED = [z for z in range(560) if z % 4 == 0]
# Lattice written independently: the 46 values int(k*256/45) capped at 255.
LATTICE = set(min(int(k * 256 / 45), 255) for k in range(46))
MIN_DISTINCT = 32
MIN_NONZERO_FRACTION = 0.10
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_tag(buf, base, typ, count, field):
    size = SIZES[typ] * count
    if size <= 4:
        data = field[:size]
    else:
        off = int.from_bytes(field, "big") - base
        if off < 0 or off + size > len(buf):
            return None
        data = buf[off:off + size]
    code = {1: "B", 2: "s", 3: "H", 4: "I"}.get(typ)
    if code is None:
        return data
    if code == "s":
        return data
    return list(struct.unpack(">" + code * count, data))


def assemble_plane(buf, base, w, h):
    """Generic uncompressed 8-bit strip decode of the IFD at buf[0] (file offset base)."""
    count = int.from_bytes(buf[0:2], "big")
    tags = {}
    pos = 2
    for _ in range(count):
        tag = int.from_bytes(buf[pos:pos + 2], "big")
        typ = int.from_bytes(buf[pos + 2:pos + 4], "big")
        cnt = int.from_bytes(buf[pos + 4:pos + 8], "big")
        if typ in SIZES:
            tags[tag] = read_tag(buf, base, typ, cnt, buf[pos + 8:pos + 12])
        pos += 12
    for tag, val in ((256, w), (257, h), (258, 8), (259, 1), (277, 1), (339, 1)):
        if tags.get(tag) != [val]:
            raise ValueError(f"tag {tag} = {tags.get(tag)}, expected [{val}]")
    offsets, counts = tags.get(273), tags.get(279)
    if offsets is None or counts is None or len(offsets) != len(counts):
        raise ValueError("strip tables missing or unreadable")
    rows_per_strip = (tags.get(278) or [h])[0]
    out = bytearray()
    for off, n in zip(offsets, counts):
        rel = off - base
        if rel < 0 or rel + n > len(buf):
            raise ValueError(f"strip at {off} outside block")
        out += buf[rel:rel + n]
    if len(out) != w * h or rows_per_strip * len(offsets) < h:
        raise ValueError(f"decoded {len(out)} bytes, expected {w * h}")
    return bytes(out)


def describe(plane):
    present = set(plane)
    zeros = plane.count(0)
    return {
        "distinct_values": len(present),
        "min": min(plane),
        "max": max(plane),
        "zero_count": zeros,
        "mean": round(sum(plane) / len(plane), 4),
        "off_lattice": sorted(present - LATTICE),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")

    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]

    pins = {}
    pin_path = os.path.join(args.recipe_dir, "plane_sha256.tsv")
    if os.path.exists(pin_path):
        for line in open(pin_path):
            if line.strip() and not line.startswith("z_index"):
                z, sha = line.split()
                pins[int(z)] = sha

    with open(index_path) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    if [r.get("z_index") for r in rows] != SELECTED:
        fail(f"index z_index list differs from the {len(SELECTED)} selected planes")
    listed = set()
    total = 0
    seen_sha = set()
    for z, row in zip(SELECTED, rows):
        name = f"oct_enface_z{z:03d}.u8"
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": want_path,
                 "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                 "element_size_bytes": 1, "sample_size_bytes": W * H, "value_count": W * H,
                 "shape": [H, W], "tiff_ifd": z, "depth_um_nominal": 12 * z}
        for key, val in fixed.items():
            if row.get(key) != val:
                fail(f"z={z}: index {key} = {row.get(key)!r}, expected {val!r}")
        base = FIRST_IFD + z * STRIDE
        with open(os.path.join(dl, "planes", f"ifd_{z:03d}.bin"), "rb") as fh:
            block = fh.read()
        if len(block) != STRIDE:
            fail(f"z={z}: cached block has {len(block)} bytes")
        try:
            plane = assemble_plane(block, base, W, H)
        except ValueError as exc:
            fail(f"z={z}: {exc}")
        with open(os.path.join(root, want_path), "rb") as fh:
            sample = fh.read()
        if sample != plane:
            fail(f"z={z}: sample bytes differ from the independently decoded strips")
        sha = hashlib.sha256(sample).hexdigest()
        if row.get("sha256") != sha:
            fail(f"z={z}: index sha256 mismatch")
        if z in pins and pins[z] != sha:
            fail(f"z={z}: sha256 {sha} != pinned {pins[z]}")
        if sha in seen_sha:
            fail(f"z={z}: duplicate plane content")
        seen_sha.add(sha)
        d = describe(sample)
        if d["off_lattice"]:
            fail(f"z={z}: codes off the 46-level lattice: {d['off_lattice'][:10]}")
        if d["distinct_values"] < MIN_DISTINCT:
            fail(f"z={z}: degenerate, only {d['distinct_values']} distinct codes")
        if 1 - d["zero_count"] / len(sample) < MIN_NONZERO_FRACTION:
            fail(f"z={z}: degenerate, nonzero fraction below {MIN_NONZERO_FRACTION}")
        for key in ("distinct_values", "min", "max", "zero_count", "mean"):
            if row.get(key) != d[key]:
                fail(f"z={z}: index {key} {row.get(key)} != recomputed {d[key]}")
        listed.add(name)
        total += len(sample)

    on_disk = set(os.listdir(sample_dir))
    if on_disk != listed:
        fail(f"stray or missing sample files: {sorted(on_disk ^ listed)[:5]}")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']}"
             f" != realized {len(rows)}/{total}")
    if series.get("role") != "primary" or series.get("bit_width") != 8 or series.get("numeric_kind") != "uint":
        fail("manifest series role/width/kind mismatch")
    means = [r["mean"] for r in rows]
    print(f"verify ok samples={len(rows)} bytes={total} pinned_sha256={sum(1 for z in SELECTED if z in pins)}"
          f" mean_range=[{min(means)}, {max(means)}]")


if __name__ == "__main__":
    main()
