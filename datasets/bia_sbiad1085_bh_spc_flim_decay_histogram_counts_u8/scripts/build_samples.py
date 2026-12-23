#!/usr/bin/env python3
"""Build S-BIAD1085 TCSPC decay-histogram samples from local downloads only.

For each selected raw .sdt prefix: parse the B&H header, re-check the
acquisition regime, inflate the 'data_block' PKZIP member of data block 0
(raw deflate, CRC32 + size checked), interpret it as 512*512*256 little-endian
uint16 photon counts (pixel-major, micro-time bin fastest, stored order), and
emit the same values as uint8 when every count is <= 255. A file with any count
> 255 is dropped whole (never clipped); a constant or nearly empty cube
(zero share > 0.995) is dropped.
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdt_layout import EXPECTED_BLOCK_LENGTH, parse_header, regime_errors  # noqa: E402

DATASET_ID = "bia_sbiad1085_bh_spc_flim_decay_histogram_counts_u8"
SERIES_ID = "spc160_nadh_decay_histogram_counts_u8"
N_Y, N_X, N_T = 512, 512, 256
N_VALUES = N_Y * N_X * N_T
MIN_SAMPLES = 8
MAX_ZERO_SHARE = 0.995  # nearly empty scan -> dropped (verify re-applies)
MAX_PRIMARY_BYTES = 1_000_000_000


def read_selection(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader((l for l in fh if not l.startswith("#")), delimiter="\t"))


def inflate_block0(buf: bytes) -> tuple[bytes, dict]:
    h = parse_header(buf)
    errs = regime_errors(h)
    if errs:
        raise SystemExit("regime violation: " + "; ".join(errs))
    pk = h["pk"]
    d = zlib.decompressobj(-15)
    raw = d.decompress(memoryview(buf)[pk["payload_offset"]: pk["payload_offset"] + pk["compressed_size"]])
    raw += d.flush()
    if not d.eof or len(raw) != EXPECTED_BLOCK_LENGTH or zlib.crc32(raw) != pk["crc32"]:
        raise SystemExit("block 0 inflate/CRC mismatch")
    return raw, h


def cube_stats(u8: bytes) -> dict:
    counts = [u8.count(bytes([v])) for v in range(256)]
    n = len(u8)
    present = [v for v in range(256) if counts[v]]
    mean = sum(v * c for v, c in enumerate(counts)) / n
    # summed decay over all pixels: per micro-time bin totals
    decay = [sum(u8[t::N_T]) for t in range(N_T)]
    peak_bin = max(range(N_T), key=decay.__getitem__)
    return {
        "min": present[0],
        "max": present[-1],
        "distinct_values": len(present),
        "zero_share": counts[0] / n,
        "top_value_share": max(counts) / n,
        "mean": mean,
        "total_photons": sum(decay),
        "decay_peak_bin": peak_bin,
        "histogram_0_15": counts[:16],
    }


def main() -> int:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    dl = data_root / "downloads" / DATASET_ID / "sdt"
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID

    rows = read_selection(recipe_dir / "scripts" / "selection.tsv")
    if not rows:
        raise SystemExit("empty selection")
    shutil.rmtree(samples_root, ignore_errors=True)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filter_dir.mkdir(parents=True, exist_ok=True)

    index_rows, dropped, per_file = [], [], []
    for row in rows:
        stem = row["file_name"][: -len(".sdt")]
        path = dl / f"{stem}.block0.sdtprefix"
        if not path.is_file():
            raise SystemExit(f"missing {path}; run download.sh")
        buf = path.read_bytes()
        sha = hashlib.sha256(buf).hexdigest()
        recorded = (path.parent / (path.name + ".sha256")).read_text().split()[0]
        if sha != recorded or row["range_sha256"] not in ("-", sha):
            raise SystemExit(f"SHA-256 mismatch for {path}")
        raw, h = inflate_block0(buf)
        lo, hi = raw[0::2], raw[1::2]
        rec = {"file_name": row["file_name"], "anonym_fly_id": row["anonym_fly_id"], "organ": row["organ"],
               "mating_state": row["mating_state"], "days_post_mating": row["days_post_mating"],
               "acq_date": h["meas_desc"][0]["date"], "module_serial": h["meas_desc"][0]["mod_ser_no"],
               "range_sha256": sha}
        if hi.count(0) != len(hi):
            over = len(hi) - hi.count(0)
            rec["dropped"] = f"{over} counts > 255"
            dropped.append(rec)
            per_file.append(rec)
            print(f"{stem}: DROPPED ({over} counts > 255; never clipped)")
            continue
        st = cube_stats(lo)
        rec.update(st)
        per_file.append(rec)
        print(f"{stem} fly={row['anonym_fly_id']} {row['organ']} max={st['max']} zero={st['zero_share']:.4f} "
              f"top={st['top_value_share']:.4f} mean={st['mean']:.4f} photons={st['total_photons']} "
              f"peak_bin={st['decay_peak_bin']} distinct={st['distinct_values']}")
        if st["min"] == st["max"] or st["zero_share"] > MAX_ZERO_SHARE:
            rec["dropped"] = "constant" if st["min"] == st["max"] else f"zero_share {st['zero_share']:.4f} > {MAX_ZERO_SHARE}"
            dropped.append(rec)
            print(f"  dropped: {rec['dropped']}")
            continue
        out = series_dir / f"{stem}.u8"
        out.write_bytes(lo)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": N_VALUES,
            "value_count": N_VALUES,
            "shape": [N_Y, N_X, N_T],
            "axes": ["image_y", "image_x", "micro_time_bin"],
            "source_file": "sperm_FLIM/in_vivo/NADH/1_raw/" + row["file_name"],
            "source_block": "data block 0 (measurement description 0, SPC-160 module %s)" % rec["module_serial"],
            "anonym_fly_id": row["anonym_fly_id"],
            "organ": row["organ"],
            "mating_state": row["mating_state"],
            "days_post_mating": row["days_post_mating"],
            "range_sha256": sha,
            "sample_sha256": hashlib.sha256(lo).hexdigest(),
            "min": st["min"],
            "max": st["max"],
            "zero_share": round(st["zero_share"], 6),
            "top_value_share": round(st["top_value_share"], 6),
            "distinct_values": st["distinct_values"],
            "total_photons": st["total_photons"],
            "decay_peak_bin": st["decay_peak_bin"],
        })

    total = sum(r["sample_size_bytes"] for r in index_rows)
    if len(index_rows) < MIN_SAMPLES:
        raise SystemExit(f"only {len(index_rows)} samples survived (< {MIN_SAMPLES})")
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filter_dir / "ingest_stats.json").write_text(json.dumps({
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "selected": len(rows), "emitted": len(index_rows),
        "dropped": [{"file_name": d["file_name"], "reason": d["dropped"]} for d in dropped],
        "total_size_bytes": total, "per_file": per_file}, indent=1, sort_keys=True) + "\n")
    print(f"build_summary samples={len(index_rows)} dropped={len(dropped)} total_bytes={total} values={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
