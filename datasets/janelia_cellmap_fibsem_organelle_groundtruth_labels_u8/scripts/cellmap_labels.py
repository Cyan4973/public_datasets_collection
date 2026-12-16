#!/usr/bin/env python3
"""Build CellMap ground-truth class-code volumes (labels/groundtruth/cropN/all/s0).

Pure standard library (Python >= 3.14 for compression.zstd). For every pinned
crop: read the zarr v2 .zarray, decompress every zstd 64^3 chunk (absent chunk
files = fill_value 0), assemble the crop C-order (z, y, x) trimmed to the
declared shape, cross-check the per-code voxel counts against the per-class
complement_counts, apply the pinned quality rules, and write one raw uint8
sample per crop.

Subcommands: ``selftest`` (synthetic zarr store) and ``build``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import tempfile
from pathlib import Path

import compression.zstd as zstd

DATASET_ID = "janelia_cellmap_fibsem_organelle_groundtruth_labels_u8"
SERIES_ID = "cellmap_organelle_class_4nm_u8"
# Global CellMap class ids: code k <-> CANON[k-1] (canonical 66-name
# class_names order); 0 = unlabeled. Only atomic classes may appear as codes.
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
# Atomic (leaf) classes: the only codes allowed in 'all'. The other canonical
# names (nuc, golgi, mito, er, cell, *_all, ...) are unions of atomic classes.
EXTRA_ATOMIC = "vim glyco rbc perox_mem perox_lum isg_mem isg_lum isg_ins actin tbar bm".split()
ATOMIC = [n for n in CANON if CANON.index(n) < 36 or n in EXTRA_ATOMIC]
MAX_CODE = len(CANON)  # 66
CHUNK = 64
# Pinned quality rules (same constants in verify_cellmap_labels.py).
MAX_MODAL_FRACTION = 0.80   # modal code must stay below 80% of voxels
MAX_UNLABELED_FRACTION = 0.05
MIN_DISTINCT_CODES = 5


def fail(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def read_crops(path: Path) -> list[tuple[str, str, list[int]]]:
    out = []
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            ds, crop, shape = line.split("\t")[:3]
            out.append((ds, crop, [int(v) for v in shape.split("x")]))
    return out


def assemble(store: Path, shape: list[int], fill: int = 0) -> tuple[bytearray, int, int]:
    """Assemble a uint8 zarr v2 array (64^3 zstd chunks, '/' separator).

    Returns (C-order z,y,x volume trimmed to shape, chunks read, chunks absent).
    """
    Z, Y, X = shape
    vol = bytearray([fill]) * (Z * Y * X) if fill else bytearray(Z * Y * X)
    gz, gy, gx = ((n + CHUNK - 1) // CHUNK for n in shape)
    read = absent = 0
    for cz in range(gz):
        for cy in range(gy):
            for cx in range(gx):
                p = store / str(cz) / str(cy) / str(cx)
                if not p.is_file():
                    absent += 1
                    continue  # fill_value already in place
                raw = zstd.decompress(p.read_bytes())
                if len(raw) != CHUNK ** 3:
                    fail(f"{p}: decoded {len(raw)} bytes, expected {CHUNK ** 3}")
                read += 1
                ez = min(CHUNK, Z - cz * CHUNK)
                ey = min(CHUNK, Y - cy * CHUNK)
                ex = min(CHUNK, X - cx * CHUNK)
                for iz in range(ez):
                    zo = ((cz * CHUNK + iz) * Y + cy * CHUNK) * X + cx * CHUNK
                    so = iz * CHUNK * CHUNK
                    for iy in range(ey):
                        d = zo + iy * X
                        s = so + iy * CHUNK
                        vol[d:d + ex] = raw[s:s + ex]
    return vol, read, absent


def code_counts(vol: bytes) -> list[int]:
    stray = vol.translate(None, bytes(range(MAX_CODE + 1)))
    if stray:
        fail(f"label codes outside 0..{MAX_CODE}: {sorted(set(stray))[:10]}")
    counts = [vol.count(bytes([v])) for v in range(MAX_CODE + 1)]
    if sum(counts) != len(vol):
        fail("code histogram does not sum to the voxel count")
    return counts


def present_count(a: dict, nvox: int) -> int:
    """Voxels of the class according to its complement_counts."""
    cc = a["complement_counts"]
    t = a["annotation_type"]["type"]
    if t == "semantic_segmentation":
        if cc["absent"] + cc["present"] + cc.get("unknown", 0) != nvox:
            fail(f"complement_counts of {a['class_name']} do not sum to {nvox}")
        return cc["present"]
    if t == "instance_segmentation":  # e.g. vim: no 'present' key
        return nvox - cc["absent"] - cc.get("unknown", 0)
    fail(f"unknown annotation type {t} for {a['class_name']}")


def cross_check(counts: list[int], crop_dir: Path, nvox: int) -> dict:
    """code-k voxel count must equal the complement_counts of class CANON[k-1]."""
    names = json.loads((crop_dir / "crop.zattrs").read_text())["cellmap"]["annotation"]["class_names"]
    if [n for n in CANON if n in names] != names:
        fail(f"{crop_dir}: class_names is not an ordered subsequence of the canonical list")
    for k in range(1, MAX_CODE + 1):
        if counts[k] and CANON[k - 1] not in ATOMIC:
            fail(f"{crop_dir}: code {k} ({CANON[k - 1]}) is a composite class")
    labelled = 0
    for name in ATOMIC:
        k = CANON.index(name) + 1
        if name not in names:
            if counts[k]:
                fail(f"{crop_dir}: code {k} ({name}) present but class not annotated in this crop")
            continue
        a = json.loads((crop_dir / "classes" / f"{name}.zattrs").read_text())["cellmap"]["annotation"]
        if a["class_name"] != name:
            fail(f"{crop_dir}: class metadata mismatch {a['class_name']} != {name}")
        present = present_count(a, nvox)
        if present != counts[k]:
            fail(f"{crop_dir}: code {k} ({name}) count {counts[k]} != complement_counts present {present}")
        labelled += present
    if nvox - labelled != counts[0]:
        fail(f"{crop_dir}: unlabeled count {counts[0]} != voxels - annotated present {nvox - labelled}")
    return {"annotated_atomic": [n for n in ATOMIC if n in names],
            "codes_present": {str(k): CANON[k - 1] for k in range(1, MAX_CODE + 1) if counts[k]}}


def quality(counts: list[int], nvox: int) -> dict:
    modal = max(range(len(counts)), key=lambda v: counts[v])
    nz = [c for c in counts if c]
    h0 = -sum(c / nvox * math.log2(c / nvox) for c in nz)
    q = {
        "distinct_codes": len(nz), "modal_code": modal, "modal_fraction": counts[modal] / nvox,
        "unlabeled_fraction": counts[0] / nvox, "entropy_bits": round(h0, 4),
    }
    if q["modal_fraction"] >= MAX_MODAL_FRACTION:
        fail(f"modal code {modal} covers {q['modal_fraction']:.3f} >= {MAX_MODAL_FRACTION}")
    if q["unlabeled_fraction"] > MAX_UNLABELED_FRACTION:
        fail(f"unlabeled fraction {q['unlabeled_fraction']:.4f} > {MAX_UNLABELED_FRACTION}")
    if q["distinct_codes"] < MIN_DISTINCT_CODES:
        fail(f"only {q['distinct_codes']} distinct codes")
    return q


def selftest() -> None:
    rng = random.Random(1234)
    shape = [70, 65, 130]  # partial edge chunks on every axis; grid 2x2x3
    Z, Y, X = shape
    expected = bytearray(Z * Y * X)
    for i in range(len(expected)):
        expected[i] = rng.choice((1, 2, 3, 35, 35, 35, 16, 17))
    absent_key = (1, 0, 2)
    with tempfile.TemporaryDirectory() as td:
        store = Path(td)
        for cz in range(2):
            for cy in range(2):
                for cx in range(3):
                    if (cz, cy, cx) == absent_key:
                        for z in range(64, Z):
                            for y in range(0, 64):
                                o = (z * Y + y) * X
                                expected[o + 128:o + X] = bytes(X - 128)
                        continue
                    block = bytearray([0xEE]) * CHUNK ** 3  # padding garbage must be trimmed
                    for iz in range(CHUNK):
                        z = cz * CHUNK + iz
                        if z >= Z:
                            break
                        for iy in range(CHUNK):
                            y = cy * CHUNK + iy
                            if y >= Y:
                                break
                            n = min(CHUNK, X - cx * CHUNK)
                            o = (z * Y + y) * X + cx * CHUNK
                            block[(iz * CHUNK + iy) * CHUNK:(iz * CHUNK + iy) * CHUNK + n] = expected[o:o + n]
                    p = store / str(cz) / str(cy) / str(cx)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(zstd.compress(bytes(block), 3))
        vol, read, absent = assemble(store, shape)
        assert (read, absent) == (11, 1), (read, absent)
        assert vol == expected, "assembled synthetic volume differs"
        assert 0xEE not in vol
        counts = code_counts(vol)
        assert counts[35] == expected.count(35) and counts[0] == expected.count(0)
        # truncated chunk must be rejected
        (store / "0" / "0" / "0").write_bytes(zstd.compress(b"\x01" * 1000))
        try:
            assemble(store, shape)
        except SystemExit:
            pass
        else:
            raise AssertionError("short chunk accepted")
    try:
        code_counts(bytearray(b"\x01\x02\x43"))
    except SystemExit:
        pass
    else:
        raise AssertionError("code 67 accepted")
    print("selftest_ok assemble/trim/absent-chunk/short-chunk/code-range")


def build(args: argparse.Namespace) -> None:
    data_root = args.data_root.resolve()
    out_dir = args.samples_dir / SERIES_ID
    if args.samples_dir.exists():
        for p in sorted(args.samples_dir.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
    out_dir.mkdir(parents=True, exist_ok=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    rows, stats, hashes = [], [], set()
    for ds, crop, shape in read_crops(args.crops):
        crop_dir = args.download_dir / ds / crop
        arr = json.loads((crop_dir / "s0.zarray").read_text())
        if arr["shape"] != shape or arr["dtype"] != "|u1" or arr["chunks"] != [CHUNK] * 3 or arr["compressor"]["id"] != "zstd":
            fail(f"{ds}/{crop}: unexpected .zarray {arr}")
        nvox = shape[0] * shape[1] * shape[2]
        vol, read, absent = assemble(crop_dir / "s0", shape, int(arr["fill_value"]))
        counts = code_counts(vol)
        info = cross_check(counts, crop_dir, nvox)
        q = quality(counts, nvox)
        digest = hashlib.sha256(vol).hexdigest()
        if digest in hashes:
            fail(f"{ds}/{crop}: duplicate sample content")
        hashes.add(digest)
        path = out_dir / f"{ds}__{crop}.u8"
        path.write_bytes(vol)
        present = [v for v in range(MAX_CODE + 1) if counts[v]]
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path.resolve(), data_root),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": nvox, "value_count": nvox,
            "source_dataset": ds, "crop": crop, "shape_zyx": shape, "voxel_size_nm": [4.0, 4.0, 4.0],
            "min": present[0], "max": present[-1], "sha256": digest,
            "distinct_codes": q["distinct_codes"], "modal_fraction": round(q["modal_fraction"], 6),
            "unlabeled_fraction": round(q["unlabeled_fraction"], 6),
        })
        stats.append({"dataset": ds, "crop": crop, "shape_zyx": shape, "chunks_read": read, "chunks_absent": absent,
                      "code_counts": {str(v): counts[v] for v in present}, **q, **info})
        print(f"sample {ds}/{crop} shape={shape} chunks={read}+{absent}absent codes={q['distinct_codes']} "
              f"modal={q['modal_code']}:{q['modal_fraction']:.3f} unlabeled={q['unlabeled_fraction']:.4f} H0={q['entropy_bits']}")
    with args.index.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    args.stats.write_text(json.dumps(stats, indent=1) + "\n")
    print(f"build_ok samples={len(rows)} bytes={sum(r['sample_size_bytes'] for r in rows)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "build"])
    ap.add_argument("--crops", type=Path)
    ap.add_argument("--download-dir", type=Path)
    ap.add_argument("--samples-dir", type=Path)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--stats", type=Path)
    ap.add_argument("--data-root", type=Path)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    else:
        build(args)


if __name__ == "__main__":
    sys.exit(main())
