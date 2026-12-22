#!/usr/bin/env python3
"""Build one int16 qlp-coefficient sample (plus an auxiliary uint8 order
sample) per pinned FLAC file.

usage: build_samples.py <sources.tsv> <files_dir> <data_root> <jobs>
"""
from __future__ import annotations

import hashlib
import json
import sys
from array import array
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacqlp as F  # noqa: E402

DATASET_ID = "ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16"
PRIMARY = "flac_lpc_qlp_coeffs_i16"
AUX = "flac_lpc_order_u8"
EXPECTED_FRAMES = 28128  # ceil(115,212,265 / 4096)


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line.strip()]


def stem(row: dict) -> str:
    return row["file"][:-len(".flac")]


def process(args):
    row, files_dir, data_root = args
    path = Path(files_dir) / row["identifier"] / row["file"]
    data = path.read_bytes()
    if len(data) != int(row["size_bytes"]) or hashlib.md5(data).hexdigest() != row["md5"]:
        raise SystemExit(f"{path}: size/md5 differ from sources.tsv; re-run download.sh")
    meta = F.parse_metadata(data)
    F.check_profile(meta)
    if meta["total_samples"] != int(row["total_samples"]):
        raise SystemExit(f"{path}: total_samples {meta['total_samples']} != pinned {row['total_samples']}")
    coefs = array("h")
    orders = array("B")
    kinds = Counter()
    order_hist = Counter()
    shift_hist = Counter()
    prec_hist = Counter()
    wasted = 0
    frames = 0
    for fn, bs, sub in F.walk(data, meta):
        frames += 1
        kinds[sub["kind"]] += 1
        if sub["wasted"]:
            wasted += 1
        if sub["kind"] != "LPC":
            continue
        prec_hist[sub["precision"]] += 1
        if sub["precision"] != F.EXPECTED_PRECISION:
            raise SystemExit(f"{path}: frame {fn} QLP precision {sub['precision']} != {F.EXPECTED_PRECISION}")
        if sub["shift"] < 0:
            raise SystemExit(f"{path}: frame {fn} negative QLP shift {sub['shift']}")
        order_hist[sub["order"]] += 1
        shift_hist[sub["shift"]] += 1
        coefs.extend(sub["coeffs"])
        orders.append(sub["order"])
    if frames != EXPECTED_FRAMES:
        raise SystemExit(f"{path}: {frames} frames, expected {EXPECTED_FRAMES}")
    if not coefs:
        raise SystemExit(f"{path}: no LPC subframes")
    ranges = {PRIMARY: (min(coefs), max(coefs)), AUX: (min(orders), max(orders))}
    if sys.byteorder != "little":
        coefs.byteswap()
    rows = []
    for sid, arr, kind, width in ((PRIMARY, coefs, "int", 16), (AUX, orders, "uint", 8)):
        rel = f"samples/{DATASET_ID}/{sid}/{stem(row)}.bin"
        out = Path(data_root) / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(arr.tobytes())
        tmp.replace(out)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": sid,
            "sample_path": rel,
            "numeric_kind": kind,
            "bit_width": width,
            "endianness": "little",
            "element_size_bytes": width // 8,
            "sample_size_bytes": len(arr) * (width // 8),
            "value_count": len(arr),
            "min": ranges[sid][0],
            "max": ranges[sid][1],
            "source_identifier": row["identifier"],
            "source_file": row["file"],
            "source_md5": row["md5"],
            "recorder": f"HNCSW{row['recorder']}",
            "site": row["site"],
            "season": row["season"],
            "recording_date": row["recording_date"],
            "licenseurl": row["licenseurl"],
        })
    stats = {
        "file": row["file"],
        "frames": frames,
        "subframe_kinds": dict(kinds),
        "wasted_bits_subframes": wasted,
        "lpc_orders": {str(k): v for k, v in sorted(order_hist.items())},
        "lpc_shifts": {str(k): v for k, v in sorted(shift_hist.items())},
        "lpc_precisions": {str(k): v for k, v in sorted(prec_hist.items())},
        "coefficients": len(coefs),
    }
    return rows, stats


def main() -> None:
    sources, files_dir, data_root, jobs = Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4])
    rows = read_sources(sources)
    root = Path(data_root)
    for sid in (PRIMARY, AUX):
        d = root / "samples" / DATASET_ID / sid
        if d.exists():
            for p in d.glob("*.bin*"):
                p.unlink()
    with Pool(min(jobs, len(rows))) as pool:
        results = pool.map(process, [(r, files_dir, data_root) for r in rows])
    index = root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(index.with_suffix(".jsonl.tmp"), "w") as fh:
        for rws, _ in results:
            for r in rws:
                fh.write(json.dumps(r) + "\n")
    index.with_suffix(".jsonl.tmp").replace(index)
    tot = Counter()
    for _, st in results:
        for k, v in st["subframe_kinds"].items():
            tot[k] += v
        tot["frames"] += st["frames"]
        tot["coefficients"] += st["coefficients"]
        tot["wasted_bits_subframes"] += st["wasted_bits_subframes"]
        print(f"{st['file']}: frames={st['frames']} kinds={st['subframe_kinds']} orders={st['lpc_orders']} "
              f"shifts={st['lpc_shifts']} wasted={st['wasted_bits_subframes']} coefs={st['coefficients']}")
    summary = {"files": len(results), "totals": dict(tot), "per_file": [st for _, st in results]}
    sp = root / "filtered" / DATASET_ID / "build_stats.json"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(summary, indent=1))
    prim = [r for rws, _ in results for r in rws if r["series_id"] == PRIMARY]
    aux = [r for rws, _ in results for r in rws if r["series_id"] == AUX]
    print(f"TOTAL files={len(results)} {dict(tot)}")
    print(f"primary samples={len(prim)} bytes={sum(r['sample_size_bytes'] for r in prim)} "
          f"values={sum(r['value_count'] for r in prim)}")
    print(f"auxiliary samples={len(aux)} bytes={sum(r['sample_size_bytes'] for r in aux)}")


if __name__ == "__main__":
    main()
