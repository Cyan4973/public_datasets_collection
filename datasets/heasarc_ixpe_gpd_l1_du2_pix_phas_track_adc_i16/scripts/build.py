#!/usr/bin/env python3
"""Build heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16 from local gzip prefixes only."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ixpe_fits as F  # noqa: E402
import download_check as D  # noqa: E402

DATASET_ID = "heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16"
SERIES = "ixpe_gpd_du2_l1_pix_phas_roi_adc_i16"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir).resolve()
    dl = data / "downloads" / DATASET_ID
    sources = D.load_sources(args.sources)
    names = [s["file_name"] for s in sources]
    if len(set(names)) != len(names) or len({s["obs_dir"] for s in sources}) != len(sources):
        raise SystemExit("sources.tsv must pin one file per observation directory")

    recorded = {}
    ptsv = dl / "prefixes.tsv"
    if not ptsv.is_file():
        raise SystemExit(f"missing {ptsv}: run download.sh first")
    for line in ptsv.read_text(encoding="utf-8").splitlines():
        name, pbytes, values, tdig, pdig, need = line.split("\t")
        recorded[name] = (int(pbytes), int(values), tdig, pdig, int(need))

    out_dir = data / "samples" / DATASET_ID / SERIES
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir = data / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filt = data / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)

    index_rows, stats_all, digests = [], {}, set()
    for src in sources:
        name = src["file_name"]
        prefix = dl / "prefix" / f"{name}.prefix"
        if not prefix.is_file():
            raise SystemExit(f"missing prefix {prefix}")
        rec = recorded.get(name)
        if rec is None:
            raise SystemExit(f"{name}: not recorded in prefixes.tsv")
        buf = F.decompress_prefix(str(prefix), limit=rec[4])
        values, tdig, pdig, st, need = D.validate_prefix(src, buf)
        del buf
        if (rec[0], rec[1], rec[2], rec[3], rec[4]) != (prefix.stat().st_size, len(values), tdig, pdig, need):
            raise SystemExit(f"{name}: prefix differs from what download.sh validated ({rec})")
        payload = F.to_le_bytes(values)
        if hashlib.sha256(payload).hexdigest() != pdig:
            raise SystemExit(f"{name}: payload hash mismatch")
        if pdig in digests:
            raise SystemExit(f"{name}: duplicate sample")
        digests.add(pdig)
        stem = name.removesuffix(".fits.gz")
        rel = f"samples/{DATASET_ID}/{SERIES}/{stem}.bin"
        (data / rel).write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES, "sample_path": rel, "role": "primary",
            "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(payload), "value_count": len(values), "shape": [len(values)],
            "min": min(values), "max": max(values), "unit": "ADC channel", "events": st["events"],
            "source_file": name, "obs_id": src["obs_id"], "object": src["object"], "cycle": src["cycle"],
            "date_obs": src["date_obs"], "table_sha256": tdig, "sample_sha256": pdig,
        })
        stats_all[name] = {**st, "object": src["object"], "obs_id": src["obs_id"], "cycle": src["cycle"],
                           "zsupthr": src["zsupthr"], "prefix_bytes": prefix.stat().st_size,
                           "gzip_size_bytes": int(src["size_bytes"]), "decoded_need_bytes": need}
        print(f"ok {name} object={src['object']!r} events={st['events']} values={st['values']} "
              f"range={st['min']}..{st['max']} zeros={st['zero_fraction']:.3f} >255={st['above_255_fraction']:.4f} "
              f">1000={st['above_1000_fraction']:.5f} neg={st['negatives']} distinct={st['distinct']} "
              f"min_nz={st['min_nonzero_positive']} contiguous={st['heap_contiguous']} "
              f"numpix_ok={st['numpix_consistency']:.4f}", flush=True)

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (filt / "file_stats.json").write_text(json.dumps(stats_all, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    values = sum(r["value_count"] for r in index_rows)
    print(f"samples={len(index_rows)} values={values} bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
