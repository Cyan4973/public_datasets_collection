#!/usr/bin/env python3
"""Build nist_mds2_4282_memory_chip_sem_etd_se_images_u8 from local files only.

For each of the 62 pinned FEI TIFFs: re-check size/sha256, validate the TIFF
layout and FEI INI (scripts/sem_common.check_layout), then walk the strips of
rows 0..1767 one by one (StripOffsets order), take every third byte (R) of
each 6144-byte RGB strip, and write the 2048 x 1768 uint8 R plane as one
sample.  The 119 databar strips (rows 1768..1886) and the G/B planes are not
emitted.  Per-frame R==G==B fraction, statistics and acquisition parameters go
to the index and to filtered/<id>/build_stats.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sem_common as C  # noqa: E402


def grey_fraction(r: bytes, g: bytes, b: bytes) -> float:
    """Fraction of pixels with R == G == B (byte-wise XOR via big ints)."""
    n = len(r)
    x = (int.from_bytes(r, "little") ^ int.from_bytes(g, "little")) | \
        (int.from_bytes(r, "little") ^ int.from_bytes(b, "little"))
    diff = x.to_bytes(n, "little")
    return diff.count(0) / n


def extract_planes(buf: bytes, offs: list[int]) -> tuple[bytes, bytes, bytes]:
    """R, G, B planes of image rows 0..IMG_ROWS-1, strip by strip."""
    rp, gp, bp = bytearray(), bytearray(), bytearray()
    for r in range(C.IMG_ROWS):
        strip = buf[offs[r]:offs[r] + C.ROW_BYTES]
        rp += strip[0::3]
        gp += strip[1::3]
        bp += strip[2::3]
    return bytes(rp), bytes(gp), bytes(bp)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_dir)
    dl = root / "downloads" / C.DATASET_ID
    out_dir = root / "samples" / C.DATASET_ID / C.SERIES_ID
    idx_dir = root / "index" / C.DATASET_ID
    filt_dir = root / "filtered" / C.DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*"):
        old.unlink()

    files = C.load_files()
    rows = []
    seen: dict[str, str] = {}
    for f in files:
        label = f["path"]
        tif = dl / f["local"]
        if not tif.is_file() or tif.stat().st_size != f["tif_size"]:
            raise SystemExit(f"FATAL: {tif} missing or wrong size (run download.sh)")
        buf = tif.read_bytes()
        if hashlib.sha256(buf).hexdigest() != f["tif_sha256"]:
            raise SystemExit(f"FATAL: {label}: sha256 mismatch")
        try:
            offs, ini = C.check_layout(buf, label)
        except C.TiffError as exc:
            raise SystemExit(f"FATAL: {exc}")
        sample, gplane, bplane = extract_planes(buf, offs)
        if len(sample) != C.VALUES:
            raise SystemExit(f"FATAL: {label}: {len(sample)} values")
        gf = round(grey_fraction(sample, gplane, bplane), 6)
        st = C.stats(sample)
        crows = C.constant_row_count(sample)
        C.check_policy(st, gf, crows, label)
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            raise SystemExit(f"FATAL: {label}: payload identical to {seen[digest]}")
        seen[digest] = label
        rel = f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{f['sample']}"
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(sample)
        tmp.replace(root / rel)
        row = {"dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "sample_path": rel,
               "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
               "element_size_bytes": 1, "sample_size_bytes": C.VALUES, "value_count": C.VALUES,
               "shape": [C.IMG_ROWS, C.WIDTH], "source_file": label,
               "source_sha256": f["tif_sha256"], "sha256": digest,
               "rgb_equal_fraction": gf, "constant_rows": crows, **st, **C.frame_info(ini)}
        rows.append(row)
        print(f"ok {f['sample']}: pixel={row['pixel_width_m']:.4g} m mean={st['mean']} "
              f"min={st['min']} max={st['max']} distinct={st['distinct_values']} "
              f"grey={gf} const_rows={crows}", flush=True)

    with (idx_dir / "samples.jsonl.tmp").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (idx_dir / "samples.jsonl.tmp").replace(idx_dir / "samples.jsonl")
    total = sum(r["sample_size_bytes"] for r in rows)
    summary = {"dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "samples": len(rows),
               "total_bytes": total,
               "rgb_equal_fraction_min": min(r["rgb_equal_fraction"] for r in rows),
               "rgb_equal_fraction_mean": round(sum(r["rgb_equal_fraction"] for r in rows) / len(rows), 6),
               "pixel_width_m_range": [min(r["pixel_width_m"] for r in rows),
                                       max(r["pixel_width_m"] for r in rows)]}
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"build ok: samples={len(rows)} total_bytes={total} {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
