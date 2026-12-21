#!/usr/bin/env python3
"""Build one little-endian uint16 PHIDP sample per pinned FMI Korpo PVOL
volume (local files only) plus the sample index and ingest stats."""
from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from phidp import EXPECTED_SIG, code_stats, extract_volume  # noqa: E402

DATASET_ID = "fmi_opendata_fikor_pvol_phidp_u16"
SERIES_ID = "fikor_pvol_phidp_codes_u16"
MAX_UNDETECT_SHARE = 0.75
MIN_DISTINCT = 2000
VALUES_PER_VOLUME = sum(n * b for _e, n, b in EXPECTED_SIG)


def read_volumes(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, size, etag = line.split("\t")
        rows.append((key, int(size), etag))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--volumes", type=Path, required=True)
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()

    out_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = args.data_root / "index" / DATASET_ID
    filt_dir = args.data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.u16"):
        stale.unlink()

    rows = []
    stats_all = []
    for key, size, _etag in read_volumes(args.volumes):
        name = key.rsplit("/", 1)[1]
        src = args.downloads / name
        if not src.is_file() or src.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size download {src}")
        with open(src, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            payload, sweeps = extract_volume(mm)
        if len(payload) != 2 * VALUES_PER_VOLUME:
            raise SystemExit(f"{name}: {len(payload) // 2} values != {VALUES_PER_VOLUME}")
        st = code_stats(payload)
        if st["undetect_share"] > MAX_UNDETECT_SHARE:
            raise SystemExit(f"{name}: undetect share {st['undetect_share']:.4f} > {MAX_UNDETECT_SHARE}")
        if st["distinct_codes"] < MIN_DISTINCT:
            raise SystemExit(f"{name}: only {st['distinct_codes']} distinct codes")
        stamp = name[:12]
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"fikor_{stamp}_phidp.u16"
        (args.data_root / rel).write_bytes(payload)
        sha = hashlib.sha256(payload).hexdigest()
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(rel),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(payload) // 2,
            "source_key": key,
            "volume_time_utc": stamp,
            "sweeps": [[s["elangle"], s["nrays"], s["nbins"], s["moment"]] for s in sweeps],
            "undetect_count": st["undetect_count"],
            "undetect_share": round(st["undetect_share"], 6),
            "nodata_count": st["nodata_count"],
            "distinct_codes": st["distinct_codes"],
            "min": st["min"],
            "max": st["max"],
            "sha256": sha,
        })
        stats_all.append({"key": key, **st, "sha256": sha})
        print(f"{stamp} values={st['value_count']} undetect={st['undetect_share']:.4f} "
              f"nodata={st['nodata_count']} distinct={st['distinct_codes']} range={st['min']}..{st['max']}")

    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats_all, indent=1) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"samples={len(rows)} total_bytes={total} values={total // 2}")


if __name__ == "__main__":
    main()
