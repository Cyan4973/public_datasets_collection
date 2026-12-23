#!/usr/bin/env python3
"""Build uint8 DPH snapshot samples from the pinned, downloaded BAT survey files.

Local only.  For every pinned file (sources.tsv order) and every BAT_DPH row
(survey snapshot) in stored order: decode DPH_COUNTS (big-endian int16,
TDIM (80,286,173)), fail on any value outside 0..255 other than TNULL, drop
channel indices 0 and 79 (the modulo-256-wrapping underflow/overflow bins),
apply the row policy (bat_fits.row_decision) and write each kept row as one
raw uint8 sample of 173 x 286 x 78 = 3,859,284 values in stored order
(DETY, DETX, channel 1..78; structural zeros kept in place).  Every row's
outcome goes to filtered/<id>/row_decisions.tsv.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bat_fits as bf  # noqa: E402

DATASET_ID = "heasarc_swift_bat_survey_dph_counts_u8"
SERIES = "swift_bat_survey_dph_counts_u8"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    data = Path(a.data_dir).resolve()
    dl = data / "downloads" / DATASET_ID
    out_dir = data / "samples" / DATASET_ID / SERIES
    idx_dir = data / "index" / DATASET_ID
    flt_dir = data / "filtered" / DATASET_ID
    with open(a.sources, encoding="utf-8", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    with (dl / "download_plan.tsv").open(encoding="utf-8", newline="") as fh:
        plan = {r["file_name"]: r for r in csv.DictReader(fh, delimiter="\t")}
    if len({s["obsid"] for s in sources}) != len(sources) or len({s["month"] for s in sources}) != len(sources):
        raise SystemExit("FATAL duplicate obsid or month in sources.tsv")

    if out_dir.parent.exists():
        shutil.rmtree(out_dir.parent)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    flt_dir.mkdir(parents=True, exist_ok=True)

    index, decisions, digests = [], [], set()
    total_bytes = 0
    for src in sources:
        name = src["file_name"]
        gzb = (dl / "dph" / name).read_bytes()
        if len(gzb) != int(src["size_bytes"]) or hashlib.sha256(gzb).hexdigest() != plan[name]["sha256"]:
            raise SystemExit(f"FATAL {name}: size/sha256 differs from pin/download plan")
        raw = gzip.decompress(gzb)
        prim, dph, dpos = bf.find_hdu(raw, "BAT_DPH")
        bad = bf.regime_problems(prim, dph, src["obsid"])
        if bad:
            raise SystemExit(f"FATAL {name}: regime {bad}")
        if dph["NAXIS2"] != src["naxis2"] or dpos != int(src["dph_data_offset"]):
            raise SystemExit(f"FATAL {name}: geometry differs from pin")
        bf.check_datasum(raw, dph, dpos)
        stem = name.removesuffix(".dph.gz")
        for r in range(int(dph["NAXIS2"])):
            d = bf.decode_row(raw[dpos + r * bf.NAXIS1:dpos + (r + 1) * bf.NAXIS1])
            why = bf.row_decision(d)
            rec = {"month": src["month"], "obsid": src["obsid"], "file_name": name, "row": r,
                   "time": repr(d["time"]), "exposure": repr(d["exposure"]), "data_flags": d["data_flags"],
                   "gain_index": d["gain_index"], "offset_index": d["offset_index"],
                   "num_dets": d["num_dets"], "inband_max": d.get("inband_max", ""),
                   "edge_max_ch0": d.get("edge_max", ["", ""])[0], "edge_max_ch79": d.get("edge_max", ["", ""])[1],
                   "decision": why}
            decisions.append(rec)
            print(f"{name} row={r} exp={d['exposure']:.0f} flags={d['data_flags']} "
                  f"inband_max={d.get('inband_max')} edge_max={d.get('edge_max')} -> {why}", flush=True)
            if why != "keep":
                continue
            kept = d["kept"]
            if min(kept) == max(kept):
                raise SystemExit(f"FATAL {name} row {r}: constant sample")
            dig = hashlib.sha256(kept).hexdigest()
            if dig in digests:
                raise SystemExit(f"FATAL {name} row {r}: duplicate sample content")
            digests.add(dig)
            rel = f"samples/{DATASET_ID}/{SERIES}/{stem}_row{r}.bin"
            (data / rel).write_bytes(kept)
            total_bytes += len(kept)
            index.append({
                "dataset_id": DATASET_ID, "series_id": SERIES, "role": "primary",
                "sample_path": rel, "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(kept), "value_count": len(kept),
                "shape": [bf.NDETY, bf.NDETX, bf.NKEEP], "axes": ["dety", "detx", "channel_1_78"],
                "min": min(kept), "max": max(kept),
                "zero_fraction": round(kept.count(0) / len(kept), 6),
                "month": src["month"], "obsid": src["obsid"], "file_name": name, "row": r,
                "time_met_s": d["time"], "exposure_s": d["exposure"],
                "gain_index": d["gain_index"], "offset_index": d["offset_index"], "num_dets": d["num_dets"],
                "date_obs": src["date_obs"], "object": src["object"], "procver": src["procver"],
                "edge_channel_max": d["edge_max"], "sha256": dig,
            })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    cols = list(decisions[0])
    with (flt_dir / "row_decisions.tsv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, cols, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(decisions)
    dropped = [d for d in decisions if d["decision"] != "keep"]
    print(f"build ok: files={len(sources)} rows={len(decisions)} kept={len(index)} dropped={len(dropped)} "
          f"bytes={total_bytes}")
    for d in dropped:
        print(f"dropped {d['file_name']} row={d['row']} reason={d['decision']}")


if __name__ == "__main__":
    main()
