#!/usr/bin/env python3
"""DANDI:000026 sub-I46 serial-sectioning OCT OME-TIFF: pinned layout checks,
range inventory and sample build (pure standard library).

The pinned asset is a classic big-endian TIFF ('MM', 42) written by OME
Bio-Formats 6.7.0: 627 uncompressed uint8 pages (one per z-plane, XYCZT,
SizeC = SizeT = 1), 1230 x 1271 px, RowsPerStrip 1.  Page k's IFD sits at
8 + k*1573800 and is immediately followed by its out-of-line tag values
(ImageDescription, StripOffsets, StripByteCounts, resolutions, Software) and
then by its 1271 contiguous 1230-byte strips, so the byte range
[8 + k*1573800, 8 + (k+1)*1573800) holds exactly IFD k + its values + plane k.
Nothing here trusts that stride: every fetched block is re-parsed and every
tag, strip offset, strip byte count and next-IFD pointer must match.

Subcommands (all local, no network):
  check-metadata  live DANDI JSON (license, access, asset identity, sidecar)
  check-container TIFF header bytes 0-7 and the OME-XML tail
  inventory       validate every fetched plane block, write inventory.tsv
  build           write one raw uint8 [1271, 1230] sample per plane + index
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "dandi_000026_broca_sectioning_oct_enface_u8"
SERIES_ID = "oct_enface_reflectivity_u8"
ASSET_ID = "b686f4c2-fee7-447c-b86e-35059795522c"
ASSET_PATH = "sub-I46/ses-OCT/micr/sub-I46_ses-OCT_sample-BrocaAreaS01_OCT.ome.tiff"
ASSET_SIZE = 986902655
ASSET_ETAG = "07ad1d5b5b1da2e64e34c6a3ae2c51ea-15"
ASSET_SHA256 = "c4ed7d0537afc9af4b06d910b890ea47e407500c554799d1b27aa60d72e813a7"
SIDECAR_ID = "61ea8f8f-5e54-4781-b5a2-96a3d0e0b831"
SIDECAR_PATH = "sub-I46/ses-OCT/micr/sub-I46_ses-OCT_sample-BrocaAreaS01_OCT.json"
SIDECAR_SIZE = 168
SIDECAR_SHA256 = "07c6cb8934d36453e21f414108e49a65bdace95a8206008a53ac6f87b8814a85"

WIDTH = 1230
HEIGHT = 1271
NZ = 627
FIRST_IFD = 8
STRIDE = 1573800
TAIL_OFFSET = 986772608
TAIL_LENGTH = 130047
SOFTWARE = b"OME Bio-Formats 6.7.0\x00"
# Selection (fixed before content inspection beyond the tissue extent):
# planes 0..559 (tissue-bearing range), every 4th plane -> 140 planes.
PLANES = tuple(range(0, 560, 4))

# The 46 codes the published 8-bit volume uses: min(255, floor(k*256/45)),
# k = 0..45 (0, 5, 11, 17, 22, 28, ..., 244, 250, 255).
LATTICE = tuple(sorted({min(255, (k * 256) // 45) for k in range(46)}))
LATTICE_BYTES = bytes(LATTICE)

# Degeneracy rule shared with verify (fatal, never a silent drop).
MIN_DISTINCT = 32
MIN_NONZERO_FRACTION = 0.10

EXPECTED_TAGS = (256, 257, 258, 259, 262, 270, 273, 277, 278, 279, 282, 283,
                 284, 296, 305, 339)
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8}


class LayoutError(Exception):
    pass


def real_geom():
    return {"width": WIDTH, "height": HEIGHT, "nz": NZ, "stride": STRIDE,
            "first_ifd": FIRST_IFD, "tail_offset": TAIL_OFFSET,
            "tail_length": TAIL_LENGTH}


def block_start(k, geom):
    return geom["first_ifd"] + k * geom["stride"]


def parse_ifd(block, base):
    """Parse the big-endian IFD at block[0]; block starts at file offset base."""
    if len(block) < 2:
        raise LayoutError("block too short for IFD")
    (n,) = struct.unpack_from(">H", block, 0)
    if n != len(EXPECTED_TAGS):
        raise LayoutError(f"IFD at {base} has {n} entries, expected {len(EXPECTED_TAGS)}")
    entries = {}
    for i in range(n):
        tag, typ, count, raw = struct.unpack_from(">HHI4s", block, 2 + 12 * i)
        if typ not in TYPE_SIZE:
            raise LayoutError(f"tag {tag} has unsupported type {typ}")
        if tag in entries:
            raise LayoutError(f"duplicate tag {tag}")
        entries[tag] = (typ, count, raw)
    (nxt,) = struct.unpack_from(">I", block, 2 + 12 * n)
    return entries, nxt, 2 + 12 * n + 4


def tag_bytes(block, base, entry, allow_outside=False):
    typ, count, raw = entry
    size = TYPE_SIZE[typ] * count
    if size <= 4:
        return raw[:size], None
    (off,) = struct.unpack(">I", raw)
    rel = off - base
    if 0 <= rel and rel + size <= len(block):
        return block[rel:rel + size], off
    if allow_outside:
        return None, off
    raise LayoutError(f"out-of-line value at {off} (+{size}) is outside the fetched block at {base}")


def scalar(block, base, entries, tag, typ):
    e = entries[tag]
    if e[0] != typ or e[1] != 1:
        raise LayoutError(f"tag {tag}: type/count {e[0]}/{e[1]}, expected {typ}/1")
    data, _ = tag_bytes(block, base, e)
    return struct.unpack(">H" if typ == 3 else ">I", data)[0]


def check_plane_block(block, k, geom=None):
    """Validate the fetched block of page k; return the plane bytes (rows top->bottom)."""
    geom = geom or real_geom()
    w, h, stride = geom["width"], geom["height"], geom["stride"]
    plane_len = w * h
    ifd_area = stride - plane_len
    base = block_start(k, geom)
    if len(block) != stride:
        raise LayoutError(f"plane {k}: block has {len(block)} bytes, expected {stride}")
    entries, nxt, ifd_len = parse_ifd(block, base)
    if tuple(sorted(entries)) != EXPECTED_TAGS:
        raise LayoutError(f"plane {k}: tag set {sorted(entries)} != {list(EXPECTED_TAGS)}")
    want = {256: (4, w), 257: (4, h), 258: (3, 8), 259: (3, 1), 262: (3, 1),
            277: (3, 1), 278: (4, 1), 284: (3, 1), 339: (3, 1)}
    for tag, (typ, val) in want.items():
        got = scalar(block, base, entries, tag, typ)
        if got != val:
            raise LayoutError(f"plane {k}: tag {tag} = {got}, expected {val}")
    for tag in (282, 283):
        if entries[tag][0] != 5 or entries[tag][1] != 1:
            raise LayoutError(f"plane {k}: tag {tag} is not one RATIONAL")
    for tag in (273, 279):
        if entries[tag][0] != 4 or entries[tag][1] != h:
            raise LayoutError(f"plane {k}: tag {tag} is not {h} LONGs")
    offs_raw, _ = tag_bytes(block, base, entries[273])
    cnts_raw, _ = tag_bytes(block, base, entries[279])
    offsets = struct.unpack(f">{h}I", offs_raw)
    counts = struct.unpack(f">{h}I", cnts_raw)
    data_start = base + ifd_area
    if offsets[0] != data_start:
        raise LayoutError(f"plane {k}: StripOffsets[0] = {offsets[0]}, expected {data_start}")
    for i in range(h):
        if counts[i] != w:
            raise LayoutError(f"plane {k}: StripByteCounts[{i}] = {counts[i]}, expected {w}")
        if offsets[i] != data_start + i * w:
            raise LayoutError(f"plane {k}: strip {i} not contiguous ({offsets[i]})")
    # Out-of-line values must sit inside the IFD area of this block (page 0's
    # ImageDescription is the OME-XML at the file tail, checked separately).
    for tag, entry in entries.items():
        size = TYPE_SIZE[entry[0]] * entry[1]
        if size <= 4:
            continue
        if tag == 270 and k == 0:
            data, off = tag_bytes(block, base, entry, allow_outside=True)
            if entry[0] != 2 or off != geom["tail_offset"] or entry[1] != geom["tail_length"]:
                raise LayoutError(f"plane 0: ImageDescription at {off} (+{entry[1]}) is not the pinned OME-XML tail")
            continue
        data, off = tag_bytes(block, base, entry)
        if not (base + ifd_len <= off and off + size <= data_start):
            raise LayoutError(f"plane {k}: tag {tag} value at {off} outside the IFD area")
    sw, _ = tag_bytes(block, base, entries[305])
    if entries[305][0] != 2 or sw != SOFTWARE:
        raise LayoutError(f"plane {k}: Software tag {sw!r}")
    if k != 0:
        desc, _ = tag_bytes(block, base, entries[270])
        if entries[270][0] != 2 or not desc.startswith(b"ImageJ="):
            raise LayoutError(f"plane {k}: unexpected ImageDescription {desc[:20]!r}")
    expected_next = base + stride if k < geom["nz"] - 1 else 0
    if nxt != expected_next:
        raise LayoutError(f"plane {k}: next IFD {nxt}, expected {expected_next}")
    return block[ifd_area:]


def histogram(plane):
    return [plane.count(bytes((v,))) for v in range(256)]


def plane_stats(plane):
    hist = histogram(plane)
    n = len(plane)
    present = [v for v in range(256) if hist[v]]
    return {
        "distinct_values": len(present),
        "min": present[0],
        "max": present[-1],
        "zero_count": hist[0],
        "mean": round(sum(v * c for v, c in enumerate(hist)) / n, 4),
        "off_lattice_count": len(plane.translate(None, LATTICE_BYTES)),
    }


def check_plane_values(plane, k):
    st = plane_stats(plane)
    if st["off_lattice_count"]:
        raise LayoutError(f"plane {k}: {st['off_lattice_count']} values off the 46-code lattice")
    if st["distinct_values"] < MIN_DISTINCT:
        raise LayoutError(f"plane {k}: only {st['distinct_values']} distinct codes")
    nonzero = 1.0 - st["zero_count"] / len(plane)
    if nonzero < MIN_NONZERO_FRACTION:
        raise LayoutError(f"plane {k}: nonzero fraction {nonzero:.4f} < {MIN_NONZERO_FRACTION}")
    return st


def check_header(head):
    if head[:8] != b"MM\x00\x2a\x00\x00\x00\x08":
        raise LayoutError(f"TIFF header {head[:8]!r} is not big-endian classic TIFF with IFD0 at 8")


OME_ATTRS = {"DimensionOrder": "XYCZT", "SizeX": str(WIDTH), "SizeY": str(HEIGHT),
             "SizeZ": str(NZ), "SizeC": "1", "SizeT": "1", "Type": "uint8"}


def check_tail(tail):
    if len(tail) != TAIL_LENGTH:
        raise LayoutError(f"OME-XML tail has {len(tail)} bytes, expected {TAIL_LENGTH}")
    text = tail.rstrip(b"\x00").decode("utf-8")
    if not text.startswith("<?xml") or not text.endswith("</OME>"):
        raise LayoutError("tail is not an OME-XML document")
    m = re.findall(r"<Pixels\s([^>]*)>", text)
    if len(m) != 1:
        raise LayoutError(f"{len(m)} Pixels elements in OME-XML")
    attrs = dict(re.findall(r'(\w+)="([^"]*)"', m[0]))
    for key, val in OME_ATTRS.items():
        if attrs.get(key) != val:
            raise LayoutError(f"OME Pixels {key} = {attrs.get(key)!r}, expected {val!r}")
    if len(re.findall(r"<Image\s", text)) != 1:
        raise LayoutError("OME-XML must describe exactly one Image")
    tiffdata = re.findall(r'<TiffData FirstC="0" FirstT="0" FirstZ="(\d+)" IFD="(\d+)" PlaneCount="1">', text)
    if len(tiffdata) != NZ or any(int(z) != i or int(f) != i for i, (z, f) in enumerate(tiffdata)):
        raise LayoutError("OME TiffData does not map z-plane k to IFD k for all 627 planes")
    return attrs


def load_json(path):
    with open(path, "rb") as fh:
        return json.load(fh)


def cmd_check_metadata(args):
    md = os.path.join(args.download_dir, "metadata")
    ver = load_json(os.path.join(md, "dandiset_draft.json"))
    if ver.get("identifier") != "DANDI:000026":
        raise LayoutError(f"dandiset identifier {ver.get('identifier')!r}")
    if ver.get("license") != ["spdx:CC-BY-4.0"]:
        raise LayoutError(f"dandiset license {ver.get('license')!r} is not ['spdx:CC-BY-4.0']")
    if not any(a.get("status") == "dandi:OpenAccess" for a in ver.get("access", [])):
        raise LayoutError("dandiset access is not dandi:OpenAccess")
    for fname, aid, path, size, sha in (
            ("asset_tiff.json", ASSET_ID, ASSET_PATH, ASSET_SIZE, ASSET_SHA256),
            ("asset_sidecar.json", SIDECAR_ID, SIDECAR_PATH, SIDECAR_SIZE, SIDECAR_SHA256)):
        a = load_json(os.path.join(md, fname))
        dig = a.get("digest", {})
        problems = []
        if a.get("identifier") != aid:
            problems.append("identifier")
        if a.get("path") != path:
            problems.append("path")
        if a.get("contentSize") != size:
            problems.append("contentSize")
        if dig.get("dandi:sha2-256") != sha:
            problems.append("sha2-256")
        if aid == ASSET_ID:
            if dig.get("dandi:dandi-etag") != ASSET_ETAG:
                problems.append("dandi-etag")
            if a.get("encodingFormat") != "image/tiff":
                problems.append("encodingFormat")
        if not any(x.get("status") == "dandi:OpenAccess" for x in a.get("access", [])):
            problems.append("access")
        if problems:
            raise LayoutError(f"asset {aid} metadata mismatch: {problems}")
    side_path = os.path.join(md, "sidecar.json")
    with open(side_path, "rb") as fh:
        raw = fh.read()
    if hashlib.sha256(raw).hexdigest() != SIDECAR_SHA256:
        raise LayoutError("sidecar JSON sha256 mismatch")
    side = json.loads(raw)
    if side.get("BitDepth") != 8 or side.get("PixelSize") != [12, 12, 12]:
        raise LayoutError(f"sidecar {side!r} is not BitDepth 8 / PixelSize 12 um")
    print(f"metadata ok license={ver['license']} asset={ASSET_ID} size={ASSET_SIZE} sidecar={side}")


def cmd_check_container(args):
    with open(os.path.join(args.download_dir, "container", "header_0_7.bin"), "rb") as fh:
        check_header(fh.read())
    with open(os.path.join(args.download_dir, "container", "ome_xml_tail.bin"), "rb") as fh:
        attrs = check_tail(fh.read())
    print(f"container ok header=MM42@8 ome={ {k: attrs[k] for k in OME_ATTRS} }")


def block_path(download_dir, k):
    return os.path.join(download_dir, "planes", f"ifd_{k:03d}.bin")


def cmd_inventory(args):
    rows = []
    total = 0
    pins = load_pins(args.recipe_dir)
    for k in PLANES:
        path = block_path(args.download_dir, k)
        with open(path, "rb") as fh:
            block = fh.read()
        try:
            plane = check_plane_block(block, k)
            st = check_plane_values(plane, k)
            if k in pins and hashlib.sha256(plane).hexdigest() != pins[k]:
                raise LayoutError(f"plane {k}: sha256 differs from pinned {pins[k]}")
        except LayoutError:
            os.replace(path, path + ".rejected")
            raise
        rows.append((k, block_start(k, real_geom()), len(block),
                     hashlib.sha256(block).hexdigest(), hashlib.sha256(plane).hexdigest(),
                     st["distinct_values"], st["zero_count"]))
        total += len(block)
    out = os.path.join(args.download_dir, "inventory.tsv")
    with open(out + ".tmp", "w") as fh:
        fh.write("z_index\tfile_offset\tblock_bytes\tblock_sha256\tplane_sha256\tdistinct\tzero_count\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    os.replace(out + ".tmp", out)
    print(f"inventory ok planes={len(rows)} block_bytes={total}")


def load_pins(recipe_dir):
    path = os.path.join(recipe_dir, "plane_sha256.tsv")
    pins = {}
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                if line.startswith("z_index") or not line.strip():
                    continue
                z, sha = line.split()
                pins[int(z)] = sha
    return pins


def cmd_build(args):
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        os.remove(os.path.join(sample_dir, name))
    pins = load_pins(args.recipe_dir)
    rows = []
    for k in PLANES:
        with open(block_path(dl, k), "rb") as fh:
            block = fh.read()
        plane = check_plane_block(block, k)
        st = check_plane_values(plane, k)
        sha = hashlib.sha256(plane).hexdigest()
        if k in pins and pins[k] != sha:
            raise LayoutError(f"plane {k}: sha256 {sha} != pinned {pins[k]}")
        name = f"oct_enface_z{k:03d}.u8"
        tmp = os.path.join(sample_dir, name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(plane)
        os.replace(tmp, os.path.join(sample_dir, name))
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(plane),
            "value_count": len(plane),
            "shape": [HEIGHT, WIDTH],
            "axes": ["image_row", "image_col"],
            "z_index": k,
            "tiff_ifd": k,
            "depth_um_nominal": k * 12,
            "sha256": sha,
            "distinct_values": st["distinct_values"],
            "min": st["min"],
            "max": st["max"],
            "mean": st["mean"],
            "zero_count": st["zero_count"],
        })
    idx = os.path.join(index_dir, "samples.jsonl")
    with open(idx + ".tmp", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx + ".tmp", idx)
    stats = {
        "planes": len(rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "pinned_sha256": sum(1 for k in PLANES if k in pins),
        "zero_fraction_min": min(r["zero_count"] for r in rows) / (WIDTH * HEIGHT),
        "zero_fraction_max": max(r["zero_count"] for r in rows) / (WIDTH * HEIGHT),
        "mean_min": min(r["mean"] for r in rows),
        "mean_max": max(r["mean"] for r in rows),
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"build ok {json.dumps(stats, sort_keys=True)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check-metadata", "check-container", "inventory"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        if name == "inventory":
            p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    sub.add_parser("ranges")
    args = ap.parse_args()
    try:
        if args.cmd == "check-metadata":
            cmd_check_metadata(args)
        elif args.cmd == "check-container":
            cmd_check_container(args)
        elif args.cmd == "inventory":
            cmd_inventory(args)
        elif args.cmd == "build":
            cmd_build(args)
        elif args.cmd == "ranges":
            g = real_geom()
            for k in PLANES:
                s = block_start(k, g)
                print(f"{k}\t{s}\t{s + STRIDE - 1}")
    except LayoutError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
