#!/usr/bin/env python3
"""Derive genes.tsv (the pinned gene-locus list and byte ranges).

Usage: python3 -I discover.py <refGene.txt.gz> <scores.tsv.bgz.tbi> [out.tsv]
       python3 -I discover.py --check <refGene.txt.gz> <scores.tsv.bgz.tbi> <genes.tsv>

Run once at authoring time (2026-12-22) against the pinned inputs:
  refGene.txt.gz  8,668,756 B  sha256 58fbc18d60bcda5fd4635e71b99dffde09d6eb67995c7f9ded3af194eb789756
                  (UCSC hg38 database dump, Last-Modified 2020-08-18)
  scores.tsv.bgz.tbi 2,782,844 B sha256 6b5241c207be318d35746db54ec20662ba8ae0e63cb97bd44eab9a53f7deb445
                  (HF songlab/gpn-msa-hg38-scores @ cf1718a926db35d078bcb08b9dcebc803494bf37)
The output is committed; --check re-derives it and compares (used by verify.sh).

Selection rule (deterministic):
 1. refGene rows on chr1..chr22, chrX, chrY only (alt/fix/random/chrUn/chrM dropped).
 2. Group transcripts by gene symbol (name2). Drop symbols seen on more than one
    primary chromosome (PAR and other duplicated symbols) and symbols whose
    transcripts do not form one overlapping cluster (multi-locus symbols).
 3. Gene span = [min txStart, max txEnd) of its transcripts, i.e. 1-based
    txStart+1 .. txEnd, which is the tabix 'pos' convention. Keep spans of
    30,000 .. 1,500,000 bp.
 4. Sort eligible genes by (chromosome order, start, end, symbol) and take
    every STRIDE-th one starting at index OFFSET, skipping a pick that
    overlaps the previously picked locus, so the loci are non-overlapping and
    spread over the genome in proportion to gene density.
 5. Byte range per gene from the tabix bins + linear index; the fetch ends
    TAIL_MARGIN (two maximal BGZF members) past the last chunk's block.
"""
from __future__ import annotations

import gzip
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import gpn  # noqa: E402

BGZ_SIZE = 37274961495
PRIMARY = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]
MIN_SPAN, MAX_SPAN = 30_000, 1_500_000
STRIDE, OFFSET = 48, 24
HEADER = ["gene", "chrom", "start", "end", "n_transcripts", "lo_voffset", "hi_voffset",
          "range_start", "range_end"]


def derive(refgene: str, tbi_path: str) -> list[list[str]]:
    tx = defaultdict(list)
    chroms = defaultdict(set)
    with gzip.open(refgene, "rt", encoding="ascii") as fh:
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if f[2] not in PRIMARY:
                continue
            chroms[f[12]].add(f[2])
            tx[f[12]].append((f[2], int(f[4]), int(f[5])))
    elig = []
    for sym, ts in tx.items():
        if len(chroms[sym]) != 1:
            continue
        ts.sort(key=lambda t: (t[1], t[2]))
        s, e = ts[0][1], ts[0][2]
        ok = True
        for _, a, b in ts[1:]:
            if a >= e:
                ok = False
                break
            e = max(e, b)
        if not ok or not MIN_SPAN <= e - s <= MAX_SPAN:
            continue
        elig.append((PRIMARY.index(ts[0][0]), s, e, sym, len(ts)))
    elig.sort()
    picks = []
    for i in range(OFFSET, len(elig), STRIDE):
        c, s, e, sym, n = elig[i]
        if picks and picks[-1][0] == c and s < picks[-1][2]:
            continue
        picks.append(elig[i])
    tbi = gpn.parse_tbi(tbi_path)
    if tbi["names"] != gpn.EXPECTED_NAMES:
        raise SystemExit(f"unexpected tabix sequence names {tbi['names']}")
    rows = []
    for c, s, e, sym, n in picks:
        chrom = PRIMARY[c][3:]
        start1, end1 = s + 1, e
        lo, hi, _ = gpn.query_voffsets(tbi, chrom, start1, end1)
        rs, re_ = gpn.byte_span(lo, hi, BGZ_SIZE)
        rows.append([sym, chrom, str(start1), str(end1), str(n), str(lo), str(hi), str(rs), str(re_)])
    return rows


def render(rows: list[list[str]]) -> str:
    return "\n".join("\t".join(r) for r in [HEADER] + rows) + "\n"


def main() -> None:
    a = sys.argv[1:]
    if a and a[0] == "--check":
        _, ref, tbi, genes = a
        if Path(genes).read_text(encoding="ascii") != render(derive(ref, tbi)):
            raise SystemExit("genes.tsv differs from the re-derivation")
        print("genes.tsv re-derivation ok")
        return
    ref, tbi = a[0], a[1]
    out = render(derive(ref, tbi))
    if len(a) > 2:
        Path(a[2]).write_text(out, encoding="ascii")
    else:
        sys.stdout.write(out)


if __name__ == "__main__":
    main()
