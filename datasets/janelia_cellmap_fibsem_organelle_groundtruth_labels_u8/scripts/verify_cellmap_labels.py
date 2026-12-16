#!/usr/bin/env python3
"""Independent verifier for the CellMap ground-truth class-code samples.

Does not import the build module. Re-decodes every zstd chunk of every pinned
crop and compares its in-bounds region with the emitted sample bytes (absent
chunk files must read as fill_value 0 and padding must be gone), recounts the
codes chunk by chunk, cross-checks them against each annotated atomic class's
complement_counts (by class name: code k = CellMap atomic id k), and re-applies
the quality rules, index fields, hashes and manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path

import compression.zstd as zstd

DATASET_ID = "janelia_cellmap_fibsem_organelle_groundtruth_labels_u8"
SERIES_ID = "cellmap_organelle_class_4nm_u8"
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
C = 64
MAX_MODAL_FRACTION = 0.80
MAX_UNLABELED_FRACTION = 0.05
MIN_DISTINCT_CODES = 5
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]

errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"FAIL: {msg}", file=sys.stderr)


def verify_crop(ds: str, crop: str, shape: list[int], crop_dir: Path, sample: bytes) -> list[int]:
    Z, Y, X = shape
    if len(sample) != Z * Y * X:
        err(f"{crop}: sample has {len(sample)} bytes, expected {Z * Y * X}")
        return []
    hist = [0] * 256
    mv = memoryview(sample)
    for cz in range(-(-Z // C)):
        for cy in range(-(-Y // C)):
            for cx in range(-(-X // C)):
                ez, ey, ex = min(C, Z - cz * C), min(C, Y - cy * C), min(C, X - cx * C)
                f = crop_dir / "s0" / f"{cz}/{cy}/{cx}"
                if f.is_file():
                    block = zstd.decompress(f.read_bytes())
                    if len(block) != C * C * C:
                        err(f"{crop}: chunk {cz}/{cy}/{cx} decodes to {len(block)} bytes")
                        return []
                    region = b"".join(block[(iz * C + iy) * C:(iz * C + iy) * C + ex] for iz in range(ez) for iy in range(ey))
                else:
                    region = bytes(ez * ey * ex)
                got = b"".join(mv[((cz * C + iz) * Y + cy * C + iy) * X + cx * C:((cz * C + iz) * Y + cy * C + iy) * X + cx * C + ex]
                               for iz in range(ez) for iy in range(ey))
                if got != region:
                    err(f"{crop}: sample differs from re-decoded chunk {cz}/{cy}/{cx}")
                    return []
                for v in set(region):
                    hist[v] += region.count(bytes([v]))
    if sum(hist) != Z * Y * X:
        err(f"{crop}: chunk histograms cover {sum(hist)} voxels")
    return hist


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--crops", type=Path, required=True)
    ap.add_argument("--download-dir", type=Path, required=True)
    ap.add_argument("--samples-dir", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()

    crops = []
    for line in args.crops.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            ds, crop, shape = line.split("\t")[:3]
            crops.append((ds, crop, [int(v) for v in shape.split("x")]))
    rows = [json.loads(x) for x in args.index.read_text().splitlines() if x.strip()]
    by_name = {}
    for i, r in enumerate(rows, 1):
        miss = [k for k in INDEX_KEYS if k not in r]
        if miss:
            err(f"index row {i}: missing {miss}")
            continue
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            err(f"index row {i}: wrong type fields {r}")
        by_name[Path(r["sample_path"]).name] = r
    expected_names = {f"{ds}__{crop}.u8" for ds, crop, _ in crops}
    on_disk = {p.name for p in (args.samples_dir / SERIES_ID).glob("*")} if (args.samples_dir / SERIES_ID).is_dir() else set()
    extra_dirs = {p.name for p in args.samples_dir.iterdir()} - {SERIES_ID} if args.samples_dir.is_dir() else set()
    if set(by_name) != expected_names or on_disk != expected_names or extra_dirs or len(rows) != len(crops):
        err(f"sample set mismatch: index={len(by_name)} disk={len(on_disk)} expected={len(expected_names)} extra_dirs={extra_dirs}")

    hashes = set()
    total = 0
    for ds, crop, shape in crops:
        name = f"{ds}__{crop}.u8"
        r = by_name.get(name)
        if r is None:
            continue
        path = args.data_root / r["sample_path"]
        sample = path.read_bytes()
        nvox = shape[0] * shape[1] * shape[2]
        if not (len(sample) == r["sample_size_bytes"] == r["value_count"] == nvox):
            err(f"{name}: size {len(sample)} index {r['sample_size_bytes']}/{r['value_count']} expected {nvox}")
            continue
        digest = hashlib.sha256(sample).hexdigest()
        if digest != r.get("sha256"):
            err(f"{name}: sha256 differs from index")
        if digest in hashes:
            err(f"{name}: duplicate content")
        hashes.add(digest)
        crop_dir = args.download_dir / ds / crop
        hist = verify_crop(ds, crop, shape, crop_dir, sample)
        if not hist:
            continue
        if any(hist[v] for v in range(len(CANON) + 1, 256)):
            err(f"{name}: codes above {len(CANON)} present")
        names = json.loads((crop_dir / "crop.zattrs").read_text())["cellmap"]["annotation"]["class_names"]
        if [n for n in CANON if n in names] != names:
            err(f"{name}: class_names not an ordered subsequence of the canonical list")
        for k in range(1, len(CANON) + 1):
            if hist[k] and CANON[k - 1] not in ATOMIC:
                err(f"{name}: composite class code {k} ({CANON[k - 1]}) present")
        labelled = 0
        for cname in ATOMIC:
            k = CANON.index(cname) + 1
            if cname not in names:
                if hist[k]:
                    err(f"{name}: code {k} ({cname}) present but not annotated")
                continue
            a = json.loads((crop_dir / "classes" / f"{cname}.zattrs").read_text())["cellmap"]["annotation"]
            cc = a["complement_counts"]
            if a["annotation_type"]["type"] == "semantic_segmentation":
                n_present = cc["present"]
            else:
                n_present = nvox - cc["absent"] - cc.get("unknown", 0)
            if n_present != hist[k]:
                err(f"{name}: code {k} ({cname}) count {hist[k]} != complement_counts {n_present}")
            labelled += n_present
        if hist[0] != nvox - labelled:
            err(f"{name}: unlabeled {hist[0]} != {nvox - labelled}")
        present = [v for v in range(256) if hist[v]]
        modal = max(hist) / nvox
        if len(present) < MIN_DISTINCT_CODES or modal >= MAX_MODAL_FRACTION or hist[0] / nvox > MAX_UNLABELED_FRACTION:
            err(f"{name}: quality rule violated codes={len(present)} modal={modal:.3f} unlabeled={hist[0] / nvox:.4f}")
        if len(present) < 2:
            err(f"{name}: constant sample")
        if (r.get("min"), r.get("max"), r.get("distinct_codes")) != (present[0], present[-1], len(present)):
            err(f"{name}: index min/max/distinct {r.get('min')}/{r.get('max')}/{r.get('distinct_codes')} "
                f"!= {present[0]}/{present[-1]}/{len(present)}")
        total += len(sample)
        print(f"verified {name} codes={len(present)} modal={modal:.3f} unlabeled={hist[0] / nvox:.4f}")

    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        err("manifest must declare exactly one series " + SERIES_ID)
    elif (series[0]["sample_count"], series[0]["total_size_bytes"]) != (len(rows), total):
        err(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {len(rows)}/{total}")
    if errors:
        print(f"verify_failed errors={len(errors)}", file=sys.stderr)
        sys.exit(1)
    print(f"verify_ok samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
