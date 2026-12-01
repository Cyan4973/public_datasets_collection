#!/usr/bin/env python3
"""Build Voyager 1 PWS spectrum-analyzer 4-s DN samples (pure stdlib).

usage: build.py <recipe_dir> <data_root>

For every day file pinned in sources.tsv (already fetched and MD5-checked by
download.sh; the MD5 is re-checked here):
  * walk the 48-byte records in file order;
  * keep records whose TELEMETRY_MODE is a 4-s non-summed mode
    (0x01 CR-2, 0x07 CR-1, 0x0A GS-3 and the GS-3 aliases 0x08, 0x0C, 0x0E,
    0x16, 0x17, 0x19, 0x1A); summed CR-5A/UV-5A (0x18/0x1D) and the slower
    CR-3..CR-6 modes are dropped;
  * drop kept records whose 16 channels are all zero (whole sweep missing);
  * every remaining CHANNEL value must satisfy |DN| <= 255, otherwise fatal;
  * emit abs(DN) (negative = archive interference flag on the same magnitude;
    zero = missing channel inside a sweep, kept verbatim) as uint8,
    record-major [records, 16], channel 1..16 within each record;
  * a day is emitted only if it has >= MIN_RECORDS such records, at least
    MIN_DISTINCT distinct values and no single value above MAX_TOP_FRACTION.
"""
import collections
import hashlib
import json
import os
import struct
import sys

DATASET_ID = "nasa_pds_voyager1_pws_spectrum_analyzer_dn_u8"
SERIES_ID = "vg1_pws_sa_4s_dn_u8"
FOUR_SECOND_MODES = {0x01, 0x07, 0x0A, 0x08, 0x0C, 0x0E, 0x16, 0x17, 0x19, 0x1A}
MIN_RECORDS = 1000
MIN_DISTINCT = 16
MAX_TOP_FRACTION = 0.5
REC = struct.Struct("<14xBB16h")


def read_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def decode_day(data):
    out = bytearray()
    stats = collections.Counter()
    modes = collections.Counter()
    for r in REC.iter_unpack(data):
        mode, sc = r[0], r[1]
        if sc != 1:
            raise SystemExit(f"SPACECRAFT={sc}")
        if mode not in FOUR_SECOND_MODES:
            stats["records_other_modes"] += 1
            continue
        ch = r[2:]
        if not any(ch):
            stats["records_all_zero_dropped"] += 1
            continue
        for v in ch:
            if v < 0:
                stats["flagged_values"] += 1
                v = -v
            elif v == 0:
                stats["zero_values"] += 1
            if v > 255:
                raise SystemExit(f"|DN|={v} > 255 in 4-s mode 0x{mode:02X}")
            out.append(v)
        modes[f"0x{mode:02X}"] += 1
        stats["records_kept"] += 1
    return bytes(out), stats, modes


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID, "days")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".u8"):
            os.remove(os.path.join(out_dir, name))

    rows = read_sources(recipe_dir)
    index = []
    totals = collections.Counter()
    skipped = collections.Counter()
    for row in rows:
        path = os.path.join(dl, row["path_stem"] + ".DAT")
        data = open(path, "rb").read()
        if len(data) != int(row["dat_size"]) or hashlib.md5(data).hexdigest() != row["dat_md5"]:
            raise SystemExit(f"size/MD5 mismatch {path}")
        try:
            payload, stats, modes = decode_day(data)
        except SystemExit as e:
            raise SystemExit(f"{row['product_id']}: {e}")
        nrec = stats["records_kept"]
        totals["days_seen"] += 1
        totals["source_records"] += len(data) // 48
        totals["records_other_modes"] += stats["records_other_modes"]
        totals["records_all_zero_dropped"] += stats["records_all_zero_dropped"]
        if nrec < MIN_RECORDS:
            skipped["too_few_4s_records"] += 1
            continue
        counts = collections.Counter(payload)
        top = counts.most_common(1)[0][1] / len(payload)
        if len(counts) < MIN_DISTINCT or top > MAX_TOP_FRACTION:
            skipped["degenerate"] += 1
            continue
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, row["product_id"] + ".u8")
        with open(os.path.join(data_root, rel), "wb") as fh:
            fh.write(payload)
        totals["days_emitted"] += 1
        totals["records_kept"] += nrec
        totals["flagged_values"] += stats["flagged_values"]
        totals["zero_values"] += stats["zero_values"]
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "shape": [nrec, 16],
            "product_id": row["product_id"],
            "source_file": row["path_stem"] + ".DAT",
            "mission_phase": row["mission_phase"],
            "start_time": row["start_time"],
            "records": nrec,
            "telemetry_modes": dict(sorted(modes.items())),
            "flagged_values": stats["flagged_values"],
            "zero_values": stats["zero_values"],
            "min": min(counts),
            "max": max(counts),
            "distinct_values": len(counts),
            "top_value_fraction": round(top, 6),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "days_pinned": len(rows),
        "skipped": dict(skipped),
        "sample_count": len(index),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index),
        **dict(totals),
    }
    sizes = sorted(r["value_count"] for r in index)
    if sizes:
        summary["median_value_count"] = sizes[len(sizes) // 2]
        summary["min_value_count"] = sizes[0]
        summary["max_value_count"] = sizes[-1]
    with open(os.path.join(filt_dir, "build_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
