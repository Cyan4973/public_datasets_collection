#!/usr/bin/env python3
"""Build uint32 samples from the range-fetched .hic pieces (local files only).

One sample per (file, chromosome): the nonzero observed (normalization NONE)
contact counts of that chromosome's intra-chromosomal 1 Mb matrix, in native
block order (block index order = ascending blockNumber; inside a type-1 block
rows in stored order, records in stored order; inside a type-2 dense block
row-major, skipping NaN / -32768 sentinels and zero cells).

File-level exclusions (applied before any sample of the file is written,
counted in ingest_stats.json):
  * any of its chr1-22/chrX 1 Mb blocks stores counts as int16
    (useFloatContact == 0): uint32 would only widen int16 there;
  * no count of the file exceeds 65535: the file would fit uint16.
"""
import argparse
import array
import csv
import hashlib
import json
import os
import shutil
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hic  # noqa: E402

DATASET_ID = "encode_hic_intrachrom_1mb_contact_counts_u32"
SERIES_ID = "hic_observed_counts_1mb_u32"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(a.data_root, "index", DATASET_ID)
    fdir = os.path.join(a.data_root, "filtered", DATASET_ID)
    if os.path.isdir(sdir):
        shutil.rmtree(sdir)
    os.makedirs(sdir)
    os.makedirs(idir, exist_ok=True)
    os.makedirs(fdir, exist_ok=True)
    sources = list(csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv")), delimiter="\t"))

    rows = []
    files = []
    excluded = {"int16_block": [], "fits_u16": []}
    for src in sources:
        acc = src["accession"]
        d = os.path.join(dl, acc)
        h = hic.parse_header(open(os.path.join(d, "head.bin"), "rb").read())
        if h["version"] != 9 or h["footer_pos"] != int(src["footer_pos"]):
            raise SystemExit(f"{acc}: header does not match pins")
        per_chrom = []
        short_blocks = []
        for ch in hic.CHROMS:
            m = hic.load_meta(h, os.path.join(d, "meta"), ch)
            t = m["target"]
            if ch == "chr1" and int(t["sum_counts"]) != int(src["chr1_sum_1mb"]):
                raise SystemExit(f"{acc}: chr1 sumCounts differs from pin")
            vals = []
            types = []
            zeros = sentinels = 0
            for num, _pos, size in t["blocks"]:
                raw = open(os.path.join(d, "blocks", f"{ch}_{num}.bin"), "rb").read()
                if len(raw) != size:
                    raise SystemExit(f"{acc} {ch} block {num}: size {len(raw)} != {size}")
                info, v = hic.block_counts(raw)
                if not info["use_float"]:
                    short_blocks.append(f"{ch}:{num}")
                types.append(info["type"])
                zeros += info["zeros"]
                sentinels += info["sentinels"]
                vals.extend(v)
            if not vals:
                raise SystemExit(f"{acc} {ch}: no nonzero counts")
            per_chrom.append((ch, t, vals, types, zeros, sentinels))
        fmax = max(max(p[2]) for p in per_chrom)
        if short_blocks:
            excluded["int16_block"].append({"accession": acc, "biosample": src["biosample_term_name"], "blocks": short_blocks})
            print(f"exclude {acc}: int16 blocks {short_blocks}")
            continue
        if fmax <= 65535:
            excluded["fits_u16"].append({"accession": acc, "biosample": src["biosample_term_name"], "max": fmax})
            print(f"exclude {acc}: max count {fmax} fits uint16")
            continue
        fvals = fbig = 0
        for ch, t, vals, types, zeros, sentinels in per_chrom:
            arr = array.array("I", vals)
            if sys.byteorder != "little":
                arr.byteswap()
            data = arr.tobytes()
            name = f"{acc}_{ch}.bin"
            with open(os.path.join(sdir, name), "wb") as fh:
                fh.write(data)
            big = sum(1 for v in vals if v > 65535)
            fvals += len(vals)
            fbig += big
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(vals),
                "min": min(vals), "max": max(vals), "count_gt_65535": big,
                "sha256": hashlib.sha256(data).hexdigest(),
                "accession": acc, "experiment": src["experiment"],
                "biosample_term_name": src["biosample_term_name"],
                "assay_title": src["assay_title"], "chromosome": ch,
                "bin_size_bp": hic.TARGET_BIN, "sum_counts_1mb": int(t["sum_counts"]),
                "n_blocks": len(types), "block_types": sorted(set(types)),
                "dense_zero_cells_skipped": zeros, "sentinel_cells_skipped": sentinels,
            })
        files.append({"accession": acc, "biosample": src["biosample_term_name"],
                      "assay_title": src["assay_title"], "values": fvals, "count_gt_65535": fbig,
                      "frac_gt_65535": round(fbig / fvals, 6), "max": fmax})
        print(f"file {acc} '{src['biosample_term_name']}' values={fvals} gt_u16={fbig} ({100 * fbig / fvals:.2f}%) max={fmax}")

    with open(os.path.join(idir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in rows]
    tot = sum(counts)
    big = sum(r["count_gt_65535"] for r in rows)
    by_chr = {}
    for r in rows:
        by_chr.setdefault(r["chromosome"], []).append(r["value_count"])
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "pinned_files": len(sources), "kept_files": len(files),
        "kept_biosamples": len({f["biosample"] for f in files}),
        "excluded_int16_block_files": len(excluded["int16_block"]),
        "excluded_fits_u16_files": len(excluded["fits_u16"]), "excluded": excluded,
        "sample_count": len(rows), "total_values": tot, "total_size_bytes": 4 * tot,
        "median_sample_values": statistics.median(counts) if counts else 0,
        "min_sample_values": min(counts) if counts else 0,
        "samples_below_1000_values": sum(1 for c in counts if c < 1000),
        "values_gt_65535": big, "frac_values_gt_65535": round(big / tot, 6) if tot else 0,
        "samples_with_value_gt_65535": sum(1 for r in rows if r["count_gt_65535"] > 0),
        "per_chrom_min_values": {c: min(v) for c, v in by_chr.items()},
        "per_chrom_median_values": {c: statistics.median(v) for c, v in by_chr.items()},
        "files": files,
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k not in ("files", "excluded")}, indent=1))
    if not rows:
        raise SystemExit("no samples built")


if __name__ == "__main__":
    main()
