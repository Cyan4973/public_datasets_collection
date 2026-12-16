#!/usr/bin/env python3
"""Expand pinned Roadmap 18-state ChromHMM bigBed segmentations to u8 bins.

For every row of sources.tsv: decode the local bigBed (scripts/bigbed.py,
R-tree-driven block walk), keep chr1..chr22, chrX (karyotype order), check
that the dense segmentation tiles each chromosome from 0 on the 200-bp grid
with no gaps or overlaps, and write one uint8 per 200-bp bin (the ChromHMM
state number 1..18, unchanged) for the whole genome, one sample per
epigenome.

Bin grid: chromosome c contributes floor(size_c / 200) bins.  ChromHMM never
segments the trailing partial bin (size_c mod 200 bp); if a file ever ends a
chromosome's last segment at size_c instead of floor(size_c/200)*200, that
partial tail is dropped (counted as tail_truncations), never rounded up.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bigbed  # noqa: E402

DATASET_ID = "encode_roadmap_chromhmm18_state_bins_u8"
SERIES_ID = "chromhmm18_state_u8"
BIN = 200
KARYOTYPE = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
EXCLUDED = {"chrY", "chrM"}
HG19 = {
    "chr1": 249250621, "chr2": 243199373, "chr3": 198022430, "chr4": 191154276,
    "chr5": 180915260, "chr6": 171115067, "chr7": 159138663, "chr8": 146364022,
    "chr9": 141213431, "chr10": 135534747, "chr11": 135006516, "chr12": 133851895,
    "chr13": 115169878, "chr14": 107349540, "chr15": 102531392, "chr16": 90354753,
    "chr17": 81195210, "chr18": 78077248, "chr19": 59128983, "chr20": 63025520,
    "chr21": 48129895, "chr22": 51304566, "chrX": 155270560,
}
MNEMONICS = {
    1: "TssA", 2: "TssFlnk", 3: "TssFlnkU", 4: "TssFlnkD", 5: "Tx", 6: "TxWk",
    7: "EnhG1", 8: "EnhG2", 9: "EnhA1", 10: "EnhA2", 11: "EnhWk", 12: "ZNF/Rpts",
    13: "Het", 14: "TssBiv", 15: "EnhBiv", 16: "ReprPC", 17: "ReprPCWk", 18: "Quies",
}
NAME_TO_STATE = {f"{k}_{v}".encode(): k for k, v in MNEMONICS.items()}
BINS_PER_SAMPLE = sum(HG19[c] // BIN for c in KARYOTYPE)


class SegError(ValueError):
    pass


def read_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "sources.tsv") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def expand(path: Path) -> tuple[bytearray, dict]:
    blob = path.read_bytes()
    hdr = bigbed.parse_header(blob)
    if hdr["field_count"] != 9 or hdr["defined_field_count"] != 9:
        raise SegError(f"expected bed9, got fieldCount={hdr['field_count']}")
    chroms = bigbed.parse_chrom_tree(blob, hdr)
    for c in KARYOTYPE:
        if c not in chroms:
            raise SegError(f"{c} missing from chrom tree")
        if chroms[c][1] != HG19[c]:
            raise SegError(f"{c} size {chroms[c][1]} != hg19 {HG19[c]}")
    unknown = set(chroms) - set(KARYOTYPE) - EXCLUDED
    if unknown:
        raise SegError(f"unexpected chromosomes {sorted(unknown)}")
    id2name = {v[0]: k for k, v in chroms.items()}
    leaves = bigbed.parse_rtree_leaves(blob, hdr)
    per = {c: bytearray() for c in KARYOTYPE}
    nseg = collections.Counter()
    pos = {}  # chrom -> current end
    done = set()
    last_cid = None
    tail_trunc = 0
    n_records = 0
    for cid, s, e, rest in bigbed.iter_records(blob, hdr, leaves):
        n_records += 1
        name = id2name.get(cid)
        if name is None:
            raise SegError(f"record with unknown chromId {cid}")
        if cid != last_cid:
            if name in done:
                raise SegError(f"{name} records are not contiguous in the file")
            if last_cid is not None:
                done.add(id2name[last_cid])
            last_cid = cid
        fields = rest.split(b"\t")
        if len(fields) != 6:
            raise SegError(f"{name}:{s} expected 6 rest fields, got {len(fields)}")
        state = NAME_TO_STATE.get(fields[0])
        if state is None:
            raise SegError(f"{name}:{s} unknown state name {fields[0]!r}")
        if fields[3] != str(s).encode() or fields[4] != str(e).encode():
            raise SegError(f"{name}:{s} thickStart/thickEnd disagree with segment")
        if name in EXCLUDED:
            continue
        size = HG19[name]
        if s != pos.get(name, 0):
            raise SegError(f"{name}: gap/overlap at {s} (expected {pos.get(name, 0)})")
        if e <= s or e > size:
            raise SegError(f"{name}: bad segment {s}-{e}")
        if s % BIN:
            raise SegError(f"{name}: start {s} off the {BIN}-bp grid")
        pos[name] = e
        if e % BIN:
            if e != size:
                raise SegError(f"{name}: end {e} off the {BIN}-bp grid")
            tail_trunc += 1  # partial tail bin dropped (floor grid)
            e = size // BIN * BIN
            if e == s:
                continue
        per[name] += bytes((state,)) * ((e - s) // BIN)
        nseg[name] += 1
    if n_records != bigbed.record_count(blob, hdr):
        raise SegError(f"decoded {n_records} records, header says {bigbed.record_count(blob, hdr)}")
    out = bytearray()
    for c in KARYOTYPE:
        want = HG19[c] // BIN
        if len(per[c]) != want:
            raise SegError(f"{c}: {len(per[c])} bins, expected {want} (segmentation does not reach chromosome end)")
        out += per[c]
    stats = {"segments": sum(nseg.values()), "tail_truncations": tail_trunc, "records_in_file": n_records}
    return out, stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    dl = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.u8"):
        old.unlink()
    rows = read_sources(args.recipe_dir)
    if len(rows) != 40:
        raise SystemExit(f"expected 40 sources, got {len(rows)}")
    index_rows = []
    agg = collections.Counter()
    for r in rows:
        src = dl / f"{r['file_accession']}.bigBed"
        if not src.is_file() or src.stat().st_size != int(r["file_size"]):
            raise SystemExit(f"missing or wrong-size local file {src}; run download.sh")
        md5 = hashlib.md5(src.read_bytes()).hexdigest()
        if md5 != r["md5sum"]:
            raise SystemExit(f"md5 mismatch for {src}")
        try:
            data, st = expand(src)
        except (SegError, bigbed.BigBedError) as exc:
            raise SystemExit(f"FATAL {r['file_accession']}: {exc}")
        if len(data) != BINS_PER_SAMPLE:
            raise SystemExit("bin count mismatch")
        counts = collections.Counter(data)
        if min(counts) < 1 or max(counts) > 18:
            raise SystemExit("state out of range")
        agg.update(counts)
        name = f"{r['epigenome']}_{r['file_accession']}.u8"
        out = sample_dir / name
        tmp = out.with_suffix(".part")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        mode_state, mode_n = counts.most_common(1)[0]
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
            "epigenome": r["epigenome"], "annotation": r["annotation"],
            "file_accession": r["file_accession"], "label": r["label"],
            "min": min(counts), "max": max(counts), "distinct_states": len(counts),
            "mode_state": mode_state, "mode_share": round(mode_n / len(data), 6),
            "segments": st["segments"], "tail_truncations": st["tail_truncations"],
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        index_rows.append(row)
        print(f"sample {name} bins={len(data)} segments={st['segments']} distinct={len(counts)} "
              f"mode=state{mode_state}:{row['mode_share']:.4f} tail_trunc={st['tail_truncations']}")
    with open(index_dir / "samples.jsonl.part", "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.part", index_dir / "samples.jsonl")
    total = sum(agg.values())
    stats = {
        "samples": len(index_rows), "bins_per_sample": BINS_PER_SAMPLE, "total_bins": total,
        "state_fraction": {str(k): round(agg[k] / total, 6) for k in range(1, 19)},
        "max_sample_mode_share": max(r["mode_share"] for r in index_rows),
        "min_sample_mode_share": min(r["mode_share"] for r in index_rows),
        "chromosome_order": KARYOTYPE,
        "chromosome_bin_offsets": dict(zip(KARYOTYPE, _offsets())),
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(f"build ok samples={len(index_rows)} bytes={total} quiescent_fraction={stats['state_fraction']['18']} "
          f"max_mode_share={stats['max_sample_mode_share']}")
    return 0


def _offsets() -> list[int]:
    o, out = 0, []
    for c in KARYOTYPE:
        out.append(o)
        o += HG19[c] // BIN
    return out


if __name__ == "__main__":
    sys.exit(main())
