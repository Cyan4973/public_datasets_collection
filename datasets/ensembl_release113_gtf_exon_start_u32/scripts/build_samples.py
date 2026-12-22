#!/usr/bin/env python3
"""Build uint32 exon-start samples, one per pinned Ensembl release-113 GTF.

One sample = column 4 (1-based start, bp) of every record whose column 3 is
'exon', in published file order (gene, transcript, then that transcript's
exons 5'->3': ascending on '+', descending on '-'), written as little-endian
uint32.  Lines are split on TAB only (the attribute column 9 contains quotes
and semicolons; the csv module is not used).  Nothing is dropped: any
malformed record, start < 1, start > end, end >= 2**32 or strand outside
{+,-} on an exon line is fatal.  Byte-identical samples (none expected after
the one-assembly-per-binomial rule) would be dropped in pin order and
recorded in filtered/<id>/ingest_stats.json.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "ensembl_release113_gtf_exon_start_u32"
SERIES_ID = "exon_start_u32"
SUFFIX = ".113.chr.gtf.gz"
U32_MAX = 2**32 - 1


def read_pins(path: Path) -> list[tuple[str, str, int]]:
    pins = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        d, f, size, _bsum, _blocks = line.split("\t")
        if not f.endswith(SUFFIX):
            raise SystemExit(f"pinned file is not a .chr GTF: {f}")
        pins.append((d, f, int(size)))
    return pins


def parse_one(job: tuple[str, str, str]) -> dict:
    species_dir, src, out = job
    name = os.path.basename(src)
    vals = array("I")
    seqnames: dict[bytes, int] = {}
    features: dict[str, int] = {}
    plus = 0
    transcripts = 0
    nonmono_transcripts = 0
    prev_tid = b""
    prev_start = 0
    prev_strand = b""
    tid_bad = False
    lineno = 0
    with gzip.open(src, "rb") as fh:
        for line in fh:
            lineno += 1
            if line.startswith(b"#"):
                continue
            cols = line.rstrip(b"\n").split(b"\t")
            if len(cols) != 9:
                raise SystemExit(f"{name}:{lineno}: {len(cols)} columns")
            feat = cols[2]
            fs = feat.decode("ascii")
            features[fs] = features.get(fs, 0) + 1
            if feat != b"exon":
                continue
            start = int(cols[3])
            end = int(cols[4])
            if not (1 <= start <= end <= U32_MAX):
                raise SystemExit(f"{name}:{lineno}: bad exon interval {start}..{end}")
            strand = cols[6]
            if strand not in (b"+", b"-"):
                raise SystemExit(f"{name}:{lineno}: exon strand {strand!r}")
            attrs = cols[8]
            i = attrs.find(b'transcript_id "')
            if i < 0:
                raise SystemExit(f"{name}:{lineno}: exon without transcript_id")
            j = attrs.index(b'"', i + 15)
            tid = attrs[i + 15:j]
            if tid != prev_tid:
                if tid_bad:
                    nonmono_transcripts += 1
                transcripts += 1
                tid_bad = False
            else:
                if strand != prev_strand:
                    raise SystemExit(f"{name}:{lineno}: strand changes inside transcript {tid!r}")
                if (strand == b"+" and start <= prev_start) or (strand == b"-" and start >= prev_start):
                    tid_bad = True
            prev_tid, prev_start, prev_strand = tid, start, strand
            vals.append(start)
            seqnames[cols[0]] = seqnames.get(cols[0], 0) + 1
            if strand == b"+":
                plus += 1
    if tid_bad:
        nonmono_transcripts += 1
    n = len(vals)
    if n < 1000:
        raise SystemExit(f"{name}: only {n} exon records")
    if sys.byteorder != "little":
        vals.byteswap()
    raw = vals.tobytes()
    if sys.byteorder != "little":
        vals.byteswap()
    Path(out).write_bytes(raw)
    distinct = len(set(vals))
    if distinct < 2:
        raise SystemExit(f"{name}: constant exon-start stream")
    return {
        "species_dir": species_dir,
        "source_file": name,
        "out": out,
        "value_count": n,
        "sample_size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "min": min(vals),
        "max": max(vals),
        "distinct_values": distinct,
        "distinct_fraction": round(distinct / n, 6),
        "fraction_gt_u16": round(sum(1 for v in vals if v > 0xFFFF) / n, 6),
        "plus_strand_fraction": round(plus / n, 6),
        "seqnames": len(seqnames),
        "transcripts": transcripts,
        "nonmonotone_transcripts": nonmono_transcripts,
        "feature_counts": dict(sorted(features.items())),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--jobs", type=int, default=min(16, os.cpu_count() or 1))
    args = ap.parse_args()
    root = Path(args.data_root)
    gtf_dir = root / "downloads" / DATASET_ID / "gtf"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u32"):
        old.unlink()

    pins = read_pins(Path(args.pins))
    jobs = []
    for d, f, size in pins:
        src = gtf_dir / f
        if not src.is_file() or src.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size download {src} (run download.sh)")
        jobs.append((d, str(src), str(out_dir / (f[: -len(SUFFIX)] + ".u32"))))

    with ProcessPoolExecutor(args.jobs) as pool:
        results = list(pool.map(parse_one, jobs))

    rows, dropped, seen = [], [], {}
    for r in results:
        if r["sha256"] in seen:
            Path(r["out"]).unlink()
            dropped.append({"source_file": r["source_file"], "identical_to": seen[r["sha256"]]})
            print(f"drop byte-identical {r['source_file']} == {seen[r['sha256']]}")
            continue
        seen[r["sha256"]] = r["source_file"]
        path = Path(r.pop("out"))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, root),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
        }
        row.update({k: v for k, v in r.items() if k != "feature_counts"})
        rows.append((row, r["feature_counts"]))
        print(f"sample {path.name} exons={r['value_count']} distinct={r['distinct_fraction']:.3f} "
              f">u16={r['fraction_gt_u16']:.4f} max={r['max']} seqnames={r['seqnames']} "
              f"transcripts={r['transcripts']} nonmono={r['nonmonotone_transcripts']}")

    with open(index_path, "w", encoding="utf-8") as fh:
        for row, _ in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    vc = sorted(r["value_count"] for r, _ in rows)
    total = sum(vc)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "pinned_files": len(pins),
        "samples": len(rows),
        "values": total,
        "bytes": 4 * total,
        "median_values": vc[len(vc) // 2],
        "min_values": vc[0],
        "max_values": vc[-1],
        "fraction_gt_u16_all": round(sum(r["fraction_gt_u16"] * r["value_count"] for r, _ in rows) / total, 6),
        "dropped_identical": dropped,
        "feature_counts": {r["source_file"]: fc for r, fc in rows},
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"built samples={len(rows)} values={total} bytes={4 * total} median_values={stats['median_values']} "
          f"min_values={vc[0]} max_values={vc[-1]} frac_gt_u16={stats['fraction_gt_u16_all']} dropped={len(dropped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
