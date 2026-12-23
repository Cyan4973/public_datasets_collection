#!/usr/bin/env python3
"""Build one int16 FLAC-residual sample per pinned VCTK mic1 utterance FLAC.

usage: build_samples.py <recipe_dir> <data_root> <jobs>

Each FLAC is fully decoded with flacres.decode_residuals: CRC-8 headers,
CRC-16 frames, consecutive frame numbers, 4096-sample blocks, PCM MD5 ==
STREAMINFO MD5. The FIXED/LPC residuals, in frame order without warm-up
samples, are written as raw little-endian int16. A file with any residual
outside int16 is dropped and logged (none expected); any other decode
problem is fatal.
"""
from __future__ import annotations

import csv
import json
import shutil
import sys
import zlib
from array import array
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacres as F  # noqa: E402

DATASET_ID = "edinburgh_vctk092_mic1_flac_lpc_residual_i16"
SERIES = "flac_lpc_residual_i16"


def read_sources(path: Path) -> list:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def stem(row: dict) -> str:
    return row["member"].split("/")[-1][:-len(".flac")]


def process(args):
    row, data_root = args
    path = Path(data_root) / "downloads" / DATASET_ID / "flac" / row["speaker"] / row["member"].split("/")[-1]
    data = path.read_bytes()
    if len(data) != int(row["usize"]) or zlib.crc32(data) != int(row["crc32"]):
        return ("fatal", row["member"], f"{path}: size/CRC32 differ from sources.tsv; re-run download.sh")
    try:
        info, res, stats = F.decode_residuals(data)
    except F.ResidualRangeError as exc:
        return ("dropped", row["member"], str(exc))
    except F.FlacError as exc:
        return ("fatal", row["member"], f"{path}: {exc}")
    if info["total_samples"] != int(row["total_samples"]) or info["md5"] != row["streaminfo_md5"]:
        return ("fatal", row["member"], f"{path}: STREAMINFO differs from sources.tsv")
    if not res:
        return ("fatal", row["member"], f"{path}: no FIXED/LPC residuals")
    lo, hi = min(res), max(res)
    if sys.byteorder != "little":
        res.byteswap()
    rel = f"samples/{DATASET_ID}/{SERIES}/{stem(row)}.bin"
    out = Path(data_root) / rel
    out.write_bytes(res.tobytes())
    idx = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES,
        "sample_path": rel,
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * len(res),
        "value_count": len(res),
        "min": lo,
        "max": hi,
        "speaker": row["speaker"],
        "source_member": row["member"],
        "source_total_samples": info["total_samples"],
        "frames": stats["frames"],
        "fixed_subframes": stats["FIXED"],
        "lpc_subframes": stats["LPC"],
        "constant_subframes": stats["CONSTANT"],
        "verbatim_subframes": stats["VERBATIM"],
    }
    return ("ok", row["member"], idx, stats)


def main() -> None:
    recipe_dir, data_root, jobs = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    rows = read_sources(recipe_dir / "sources.tsv")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    with Pool(jobs) as pool:
        results = pool.map(process, [(r, str(data_root)) for r in rows], chunksize=4)
    fatal = [r for r in results if r[0] == "fatal"]
    if fatal:
        for _, member, msg in fatal[:20]:
            print(f"FATAL: {member}: {msg}", file=sys.stderr)
        raise SystemExit(f"FATAL: {len(fatal)} files failed to decode")
    dropped = [{"member": m, "reason": msg} for kind, m, msg, *_ in results if kind == "dropped"]
    ok = [r for r in results if r[0] == "ok"]
    totals = Counter()
    fixed_orders, lpc_orders, precisions = Counter(), Counter(), Counter()
    per_file = []
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for _, member, idx, st in ok:
            fh.write(json.dumps(idx, sort_keys=True) + "\n")
            for k in ("frames", "CONSTANT", "VERBATIM", "FIXED", "LPC", "wasted_bits_subframes", "warmup_values",
                      "rice_partitions", "escape_partitions", "samples", "residual_values"):
                totals[k] += st[k]
            fixed_orders.update({k: v for k, v in st["fixed_orders"].items()})
            lpc_orders.update({k: v for k, v in st["lpc_orders"].items()})
            precisions.update({k: v for k, v in st["lpc_precisions"].items()})
            per_file.append({"member": member, **{k: st[k] for k in ("frames", "CONSTANT", "VERBATIM", "FIXED", "LPC",
                                                                    "wasted_bits_subframes", "warmup_values",
                                                                    "residual_values")}})
    lo = min(r[2]["min"] for r in ok)
    hi = max(r[2]["max"] for r in ok)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES,
        "pinned_files": len(rows),
        "samples": len(ok),
        "speakers": len({r[2]["speaker"] for r in ok}),
        "dropped_out_of_int16": dropped,
        "total_bytes": 2 * totals["residual_values"],
        "residual_min": lo,
        "residual_max": hi,
        "totals": dict(totals),
        "fixed_orders": dict(sorted(fixed_orders.items())),
        "lpc_orders": dict(sorted(lpc_orders.items(), key=lambda kv: int(kv[0]))),
        "lpc_precisions": dict(sorted(precisions.items())),
        "per_file": per_file,
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    vc = sorted(r[2]["value_count"] for r in ok)
    print(f"build=ok samples={len(ok)} dropped={len(dropped)} speakers={summary['speakers']} "
          f"values={totals['residual_values']} bytes={summary['total_bytes']} median_values={vc[len(vc) // 2]} "
          f"range=[{lo},{hi}] subframes FIXED={totals['FIXED']} LPC={totals['LPC']} CONSTANT={totals['CONSTANT']} "
          f"VERBATIM={totals['VERBATIM']} wasted={totals['wasted_bits_subframes']} warmup={totals['warmup_values']}")
    for d in dropped:
        print(f"dropped {d['member']}: {d['reason']}")


if __name__ == "__main__":
    main()
