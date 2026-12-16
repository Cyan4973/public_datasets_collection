#!/usr/bin/env python3
"""Generate windows.tsv (the pinned site-range plan) from the 22 autosome .tbi files.

Run by the recipe author on 2026-12-16 (first with stride 16, then regenerated
with stride 8 the same day, keeping the pins of the 10,336 unchanged rows);
download.sh re-derives every row from the downloaded .tbi with
`gnomad_dp.py check-plan`.

Rule, per autosome chr1..chr22:
  * take tabix linear-index entries (16,384 bp windows) w = OFFSET0, OFFSET0 +
    STRIDE, OFFSET0 + 2*STRIDE, ... (STRIDE = 8, i.e. one entry per 131,072 bp);
  * drop an entry whose virtual offset is 0 or equals the previously kept
    entry's virtual offset (empty windows in gaps/centromeres repeat offsets);
  * range = RANGE_BYTES compressed bytes starting at (voff >> 16), clamped to
    the remote object size.
first_pos and sha256 are pinned from the first download ("pending" until then).

usage: plan_sites.py <tbi_dir> <chromosomes.tsv> <out windows.tsv>
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gnomad_dp as G  # noqa: E402


def main() -> None:
    tbi_dir, chrom_tsv, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    lines = chrom_tsv.read_text(encoding="ascii").splitlines()
    head = lines[0].split("\t")
    chroms = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    rows = G.plan_rows(chroms, lambda c: tbi_dir / f"{c}.vcf.bgz.tbi")
    with out.open("w", encoding="ascii") as fh:
        fh.write("\t".join(G.PLAN_COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in G.PLAN_COLUMNS) + "\n")
    print(f"wrote {out} rows={len(rows)} range_bytes={sum(r['range_bytes'] for r in rows)}")


if __name__ == "__main__":
    main()
