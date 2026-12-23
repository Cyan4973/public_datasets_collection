#!/usr/bin/env python3
"""Build one little-endian float64 Ka-phase sample per pinned KBR1A product."""
import argparse
import array
import hashlib
import json
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kbr1a  # noqa: E402

DATASET_ID = "grail_lgrs_kbr1a_ka_carrier_phase_cycles_f64"
SERIES_ID = "kbr1a_ka_phase_cycles_f64"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    root = a.data_root
    rows = kbr1a.read_sources(a.sources)
    if len(rows) != 30:
        raise SystemExit(f"FATAL: expected 30 pinned products, found {len(rows)}")
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_rel = f"samples/{DATASET_ID}/{SERIES_ID}"
    out_dir = os.path.join(root, out_rel)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    index_rows = []
    totals = {"products": 0, "records": 0, "values": 0, "bytes": 0, "excluded": 0, "snr_records": 0,
              "gaps": 0, "wraps": 0, "quality_flag_records": {}, "excluded_by_flags": {}}
    concat = hashlib.sha256()
    for row in rows:
        path = os.path.join(dl, row["date"], row["file"])
        if os.path.getsize(path) != int(row["http_bytes"]) or kbr1a.md5_file(path) != row["asc_md5"]:
            raise SystemExit(f"FATAL: {path} size/MD5 differ from sources.tsv; re-run download.sh")
        with open(path, "rb") as fh:
            values, st = kbr1a.parse_product(fh.read(), row["spacecraft"])
        if st["record_count"] != int(row["data_records"]):
            raise SystemExit(f"FATAL: {row['file']} record count {st['record_count']} != {row['data_records']}")
        if st["excluded_records"] > kbr1a.MAX_EXCLUDED_FRACTION * st["record_count"]:
            raise SystemExit(f"FATAL: {row['file']} excludes {st['excluded_records']} records (> 1%): {st['excluded_by_flags']}")
        if st["nonpositive_time_steps"]:
            raise SystemExit(f"FATAL: {row['file']} has {st['nonpositive_time_steps']} non-increasing time steps")
        payload = kbr1a.to_le_bytes(values)
        stored = struct.unpack(f"<{len(values)}d", payload)
        name = f"{row['date']}_{row['spacecraft']}.f64"
        tmp = os.path.join(out_dir, name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, os.path.join(out_dir, name))
        concat.update(payload)
        f32_exact = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"{out_rel}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "date": row["date"],
            "spacecraft": "GRAIL-" + row["spacecraft"].upper(),
            "source_file": row["file"],
            "source_md5": row["asc_md5"],
            "record_count": st["record_count"],
            "excluded_records": st["excluded_records"],
            "excluded_by_flags": st["excluded_by_flags"],
            "snr_records": st["snr_records"],
            "quality_flag_records": st["quality_flag_records"],
            "other_channel_records": st["other_channel_records"],
            "first_time_s": st["first_time_s"],
            "last_time_s": st["last_time_s"],
            "gap_count": st["gap_count"],
            "max_gap_s": st["max_gap_s"],
            "gaps": st["gaps"],
            "wrap_count": st["wrap_count"],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(payload[i:i + 8] for i in range(0, len(payload), 8))),
            "float32_exact_values": f32_exact,
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
        }
        index_rows.append(rec)
        totals["products"] += 1
        totals["records"] += st["record_count"]
        totals["values"] += len(values)
        totals["bytes"] += len(payload)
        totals["excluded"] += st["excluded_records"]
        totals["snr_records"] += st["snr_records"]
        totals["gaps"] += st["gap_count"]
        totals["wraps"] += st["wrap_count"]
        for k, v in st["quality_flag_records"].items():
            totals["quality_flag_records"][k] = totals["quality_flag_records"].get(k, 0) + v
        for k, v in st["excluded_by_flags"].items():
            totals["excluded_by_flags"][k] = totals["excluded_by_flags"].get(k, 0) + v
        print(f"{name} records={st['record_count']} values={len(values)} excluded={st['excluded_records']} "
              f"gaps={st['gap_count']} max_gap_s={st['max_gap_s']} wraps={st['wrap_count']} "
              f"quality={st['quality_flag_records']} min={rec['min']} max={rec['max']}", flush=True)

    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w", encoding="utf-8") as fh:
        for rec in index_rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    totals["primary_sha256_concat"] = concat.hexdigest()
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(totals, fh, indent=1, sort_keys=True)
    print("totals " + json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
