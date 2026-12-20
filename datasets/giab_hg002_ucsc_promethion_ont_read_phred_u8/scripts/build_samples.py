"""Build per-read Phred quality samples from the 3 pinned FASTQ prefixes.

Usage: python3 -I -B build_samples.py DATA_ROOT RECIPE_DIR
"""

import csv
import hashlib
import json
import os
import shutil
import sys

DATASET_ID = "giab_hg002_ucsc_promethion_ont_read_phred_u8"
SERIES_ID = "ont_read_phred_u8"
PREFIX_BYTES = 100663296
HEAD_BYTES = 16777216
MIN_READ_LENGTH = 1000
PHRED_OFFSET = 33
MAX_QUAL_CHAR = 126  # '~' (Phred 93), the FASTQ Sanger ceiling


def sha256_file(path, limit=None):
    h = hashlib.sha256()
    left = limit
    with open(path, "rb") as fh:
        while True:
            n = 1 << 20 if left is None else min(1 << 20, left)
            if n == 0:
                break
            b = fh.read(n)
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
    return h.hexdigest()


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    sys.path.insert(0, os.path.join(recipe_dir, "scripts"))
    import ont_fastq as of

    ddir = os.path.join(data_root, "downloads", DATASET_ID)
    sdir_rel = os.path.join("samples", DATASET_ID, SERIES_ID)
    sdir = os.path.join(data_root, sdir_rel)
    idir = os.path.join(data_root, "index", DATASET_ID)
    fdir = os.path.join(data_root, "filtered", DATASET_ID)
    if os.path.isdir(os.path.join(data_root, "samples", DATASET_ID)):
        shutil.rmtree(os.path.join(data_root, "samples", DATASET_ID))
    os.makedirs(sdir)
    os.makedirs(idir, exist_ok=True)
    os.makedirs(fdir, exist_ok=True)

    sources = list(csv.DictReader(open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8"), delimiter="\t"))
    inv = list(csv.DictReader(open(os.path.join(ddir, "prefix_inventory.tsv"), encoding="utf-8"), delimiter="\t"))
    if len(sources) != 3 or len(inv) != 3:
        raise SystemExit(f"expected 3 sources / inventory rows, got {len(sources)} / {len(inv)}")

    rows = []
    stats = {"dataset_id": DATASET_ID, "min_read_length": MIN_READ_LENGTH, "prefix_bytes": PREFIX_BYTES, "files": []}
    hist = [0] * 256
    for src, r in zip(sources, inv):
        if (src["ordinal"], src["sample_label"], src["file"]) != (r["ordinal"], r["sample_label"], r["file"]):
            raise SystemExit(f"inventory row does not match sources.tsv: {r}")
        path = os.path.join(ddir, r["prefix_file"])
        if os.path.getsize(path) != PREFIX_BYTES or int(r["prefix_bytes"]) != PREFIX_BYTES:
            raise SystemExit(f"{path}: wrong prefix size")
        if sha256_file(path, HEAD_BYTES) != src["head16m_sha256"]:
            raise SystemExit(f"{path}: first 16 MiB sha256 differs from sources.tsv")
        if sha256_file(path) != r["prefix_sha256"]:
            raise SystemExit(f"{path}: sha256 differs from prefix_inventory.tsv")
        want_sample = "GM24185_" + src["ordinal"]  # upstream header spelling (sic)
        fs = {"sample_label": src["sample_label"], "flowcell_id": src["flowcell_id"], "prefix_file": r["prefix_file"],
              "prefix_sha256": r["prefix_sha256"], "complete_records": 0, "kept": 0, "kept_values": 0,
              "dropped_short": 0, "dropped_constant": 0, "dropped_out_of_range": 0, "runids": {}, "sampleids": {}}
        gen = of.iter_records(path)
        while True:
            try:
                ordinal, header, seq, plus, qual = next(gen)
            except StopIteration as stop:
                fs["dropped_tail_bytes"] = stop.value
                break
            fs["complete_records"] += 1
            f = of.header_fields(header)
            sid = f.get("sampleid", "")
            if not (sid == want_sample or sid.startswith(want_sample + "_")):
                raise SystemExit(f"{r['prefix_file']} record {ordinal}: sampleid {sid!r} not {want_sample}")
            if "runid" not in f:
                raise SystemExit(f"{r['prefix_file']} record {ordinal}: header without runid")
            fs["runids"][f["runid"]] = fs["runids"].get(f["runid"], 0) + 1
            fs["sampleids"][sid] = fs["sampleids"].get(sid, 0) + 1
            if len(qual) < MIN_READ_LENGTH:
                fs["dropped_short"] += 1
                continue
            lo, hi = min(qual), max(qual)
            if lo < PHRED_OFFSET or hi > MAX_QUAL_CHAR:
                fs["dropped_out_of_range"] += 1
                continue
            if lo == hi:
                fs["dropped_constant"] += 1
                continue
            vals = qual.translate(bytes((i - PHRED_OFFSET) & 0xFF for i in range(256)))
            name = f"{src['sample_label']}_r{ordinal:07d}.bin"
            with open(os.path.join(sdir, name), "wb") as out:
                out.write(vals)
            # histogram via bytes.count over the observed range
            for v in range(lo - PHRED_OFFSET, hi - PHRED_OFFSET + 1):
                c = vals.count(v)
                if c:
                    hist[v] += c
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": os.path.join(sdir_rel, name),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(vals),
                "value_count": len(vals),
                "flowcell_id": src["flowcell_id"],
                "source_file": src["file"],
                "record_ordinal": ordinal,
                "read_length": len(seq),
                "min_value": lo - PHRED_OFFSET,
                "max_value": hi - PHRED_OFFSET,
                "sha256": hashlib.sha256(vals).hexdigest(),
            })
            fs["kept"] += 1
            fs["kept_values"] += len(vals)
        print(f"{src['sample_label']}: complete_records={fs['complete_records']} kept={fs['kept']} "
              f"values={fs['kept_values']} short={fs['dropped_short']} constant={fs['dropped_constant']} "
              f"out_of_range={fs['dropped_out_of_range']} tail_bytes={fs['dropped_tail_bytes']} runids={len(fs['runids'])}")
        stats["files"].append(fs)

    if not rows:
        raise SystemExit("no samples")
    with open(os.path.join(idir, "samples.jsonl.part"), "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.part"), os.path.join(idir, "samples.jsonl"))
    lengths = sorted(r["value_count"] for r in rows)
    stats["sample_count"] = len(rows)
    stats["total_size_bytes"] = sum(lengths)
    stats["median_value_count"] = lengths[len(lengths) // 2]
    stats["max_value_count"] = lengths[-1]
    stats["phred_histogram"] = {str(v): c for v, c in enumerate(hist) if c}
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1)
    print(f"samples={len(rows)} total_bytes={stats['total_size_bytes']} median={stats['median_value_count']} "
          f"max={stats['max_value_count']} distinct_values={len(stats['phred_histogram'])}")


if __name__ == "__main__":
    main()
