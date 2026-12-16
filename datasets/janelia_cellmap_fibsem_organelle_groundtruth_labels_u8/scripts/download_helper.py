#!/usr/bin/env python3
"""Download-side checks for the CellMap ground-truth crop recipe.

Self-contained (run with ``python3 -I``). Subcommands:

* ``check-meta``: pinned listing (object count, byte total, SHA-256 of the
  sorted ``key<TAB>size<TAB>etag`` lines) and crop metadata semantics.
* ``plan``: write a curl ``--config`` file for every class-metadata file and
  chunk object that is missing or invalid; print how many were listed.
* ``validate``: final check of all local files (size, ETag MD5, zstd decode to
  64^3 bytes, class metadata with complement_counts).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import compression.zstd as zstd

# Canonical CellMap class list (66 names). Label code k in the 'all' array is
# the global CellMap class id k, i.e. CANON[k-1]; 0 = unlabeled. Every crop's
# class_names must be an order-preserving subsequence of CANON (it records
# which classes were annotated; it does not renumber codes).
CANON = (
    "ecs pm mito_mem mito_lum mito_ribo golgi_mem golgi_lum ves_mem ves_lum "
    "endo_mem endo_lum lyso_mem lyso_lum ld_mem ld_lum er_mem er_lum eres_mem "
    "eres_lum ne_mem ne_lum np_out np_in hchrom nhchrom echrom nechrom nucpl "
    "nucleo mt_out cent cent_dapp cent_sdapp ribo cyto mt_in "
    "nuc vim glyco golgi ves endo lyso ld rbc eres perox_mem perox_lum perox "
    "mito er ne np chrom mt isg_mem isg_lum isg_ins isg cell actin tbar bm "
    "er_mem_all ne_mem_all cent_all"
).split()
assert len(CANON) == 66
# Atomic (leaf) classes, i.e. the only codes that may appear in 'all'; the
# others (nuc, golgi, mito, er, cell, *_all, ...) are unions of atomic classes.
EXTRA_ATOMIC = "vim glyco rbc perox_mem perox_lum isg_mem isg_lum isg_ins actin tbar bm".split()
ATOMIC = [n for n in CANON if CANON.index(n) < 36 or n in EXTRA_ATOMIC]
# Selection rule: the 36 core atomic classes must all be annotated, except ribo
# (not annotated in the jrc_sum159-4 / jrc_ut21-1413-003 crops).
REQUIRED = [n for n in CANON[:36] if n != "ribo"]
CHUNK = 64
CHUNK_BYTES = CHUNK ** 3


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def read_crops(path: Path) -> list[dict]:
    crops = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        ds, crop, shape, nobj, nbytes, sha = line.split("\t")
        crops.append({
            "dataset": ds, "crop": crop,
            "shape": [int(v) for v in shape.split("x")],
            "objects": int(nobj), "bytes": int(nbytes), "listing_sha256": sha,
        })
    return crops


def base_key(c: dict) -> str:
    ds = c["dataset"]
    return f"{ds}/{ds}.zarr/recon-1/labels/groundtruth/{c['crop']}"


def parse_listing(path: Path, c: dict) -> list[tuple[str, int, str]]:
    text = path.read_text()
    if "<ListBucketResult" not in text:
        fail(f"{path}: not an S3 ListBucketResult")
    if re.findall(r"<IsTruncated>([^<]*)</IsTruncated>", text) != ["false"]:
        fail(f"{path}: listing truncated or malformed")
    prefix = base_key(c) + "/all/s0/"
    out = []
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = re.search(r"<Key>([^<]*)</Key>", block).group(1)
        etag = re.search(r"<ETag>([^<]*)</ETag>", block).group(1).replace("&quot;", "").strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        if not key.startswith(prefix):
            fail(f"{path}: unexpected key {key}")
        rel = key[len(prefix):]
        if rel in (".zarray", ".zattrs"):
            continue
        out.append((rel, size, etag))
    out.sort()
    return out


def check_listing(c: dict, entries: list[tuple[str, int, str]]) -> None:
    grid = [(n + CHUNK - 1) // CHUNK for n in c["shape"]]
    for rel, size, etag in entries:
        m = re.fullmatch(r"(\d+)/(\d+)/(\d+)", rel)
        if not m or any(int(v) >= g for v, g in zip(m.groups(), grid)):
            fail(f"{c['crop']}: chunk key {rel!r} outside grid {grid}")
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            fail(f"{c['crop']}: chunk {rel} has non-MD5 (multipart?) ETag {etag}")
        if size <= 0:
            fail(f"{c['crop']}: chunk {rel} empty")
    digest = hashlib.sha256("".join(f"{k}\t{s}\t{e}\n" for k, s, e in entries).encode()).hexdigest()
    total = sum(s for _, s, _ in entries)
    if (len(entries), total, digest) != (c["objects"], c["bytes"], c["listing_sha256"]):
        fail(f"{c['dataset']}/{c['crop']}: listing changed: objects={len(entries)} bytes={total} sha256={digest} "
             f"pinned objects={c['objects']} bytes={c['bytes']} sha256={c['listing_sha256']}")


def check_meta_files(c: dict, d: Path) -> list[str]:
    arr = json.loads((d / "s0.zarray").read_text())
    want = {"zarr_format": 2, "dtype": "|u1", "chunks": [CHUNK] * 3, "order": "C",
            "fill_value": 0, "filters": None, "shape": c["shape"]}
    for k, v in want.items():
        if arr.get(k) != v:
            fail(f"{c['crop']}: .zarray {k}={arr.get(k)!r}, expected {v!r}")
    if (arr.get("compressor") or {}).get("id") != "zstd":
        fail(f"{c['crop']}: compressor {arr.get('compressor')!r} is not zstd")
    if arr.get("dimension_separator", ".") != "/":
        fail(f"{c['crop']}: dimension_separator {arr.get('dimension_separator')!r}")
    ms = json.loads((d / "all.zattrs").read_text())["multiscales"][0]
    if [a["name"] for a in ms["axes"]] != ["z", "y", "x"] or {a.get("unit") for a in ms["axes"]} != {"nanometer"}:
        fail(f"{c['crop']}: unexpected axes {ms['axes']}")
    s0 = ms["datasets"][0]
    scale = [t for t in s0["coordinateTransformations"] if t["type"] == "scale"][0]["scale"]
    if s0["path"] != "s0" or [float(v) for v in scale] != [4.0, 4.0, 4.0]:
        fail(f"{c['crop']}: s0 voxel size {scale} (path {s0['path']}) is not 4 nm isotropic")
    names = json.loads((d / "crop.zattrs").read_text())["cellmap"]["annotation"]["class_names"]
    if [n for n in CANON if n in names] != names:
        fail(f"{c['crop']}: class_names is not an ordered subsequence of the canonical 66-name list: {names}")
    missing = [n for n in REQUIRED if n not in names]
    if missing:
        fail(f"{c['crop']}: atomic classes not annotated: {missing}")
    return [n for n in ATOMIC if n in names]


def class_meta_ok(path: Path, name: str) -> bool:
    try:
        a = json.loads(path.read_text())["cellmap"]["annotation"]
    except (OSError, ValueError, KeyError):
        return False
    cc = a.get("complement_counts")
    return a.get("class_name") == name and isinstance(cc, dict) and "absent" in cc


def chunk_ok(path: Path, size: int, etag: str) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    return len(data) == size and hashlib.md5(data).hexdigest() == etag


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check-meta", "plan", "validate"])
    ap.add_argument("--crops", type=Path, required=True)
    ap.add_argument("--download-dir", type=Path, required=True)
    ap.add_argument("--bucket")
    ap.add_argument("--config", type=Path)
    args = ap.parse_args()
    crops = read_crops(args.crops)
    lines: list[str] = []
    n_chunks = n_classes = 0
    for c in crops:
        d = args.download_dir / c["dataset"] / c["crop"]
        entries = parse_listing(d / "listing.xml", c)
        check_listing(c, entries)
        annotated = check_meta_files(c, d)
        if args.cmd == "check-meta":
            print(f"meta_ok {c['dataset']}/{c['crop']} shape={c['shape']} chunks={len(entries)} atomic_annotated={len(annotated)}")
            continue
        for name in annotated:
            p = d / "classes" / f"{name}.zattrs"
            if not class_meta_ok(p, name):
                if args.cmd == "validate":
                    fail(f"{c['crop']}: class metadata {name} missing or invalid")
                lines += [f'url = "{args.bucket}/{base_key(c)}/{name}/s0/.zattrs"', f'output = "{p}"']
            n_classes += 1
        for rel, size, etag in entries:
            p = d / "s0" / rel
            if not chunk_ok(p, size, etag):
                if args.cmd == "validate":
                    fail(f"{c['crop']}: chunk {rel} missing or size/MD5 mismatch")
                p.unlink(missing_ok=True)
                lines += [f'url = "{args.bucket}/{base_key(c)}/all/s0/{rel}"', f'output = "{p}"']
                continue
            if args.cmd == "validate":
                raw = zstd.decompress(p.read_bytes())
                if len(raw) != CHUNK_BYTES:
                    fail(f"{c['crop']}: chunk {rel} decodes to {len(raw)} bytes, expected {CHUNK_BYTES}")
            n_chunks += 1
    if args.cmd == "plan":
        args.config.write_text("".join(x + "\n" for x in lines))
        print(len(lines) // 2)
    elif args.cmd == "validate":
        print(f"validate_ok crops={len(crops)} chunks={n_chunks} class_metadata={n_classes} "
              f"chunk_bytes={sum(c['bytes'] for c in crops)}")


if __name__ == "__main__":
    main()
