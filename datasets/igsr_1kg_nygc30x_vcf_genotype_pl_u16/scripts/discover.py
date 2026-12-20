#!/usr/bin/env python3
"""Resolve and pin the window table of the NYGC 30x FORMAT/PL recipe.

Documentation of how chromosomes.tsv and windows.tsv were produced
(run once on 2026-12-20; not part of download/build/verify). Network I/O is
done with curl subprocesses; run it from a scratch directory:

  python3 -I scripts/discover.py <out_dir>

Rule, per autosome chr1..chr22 (L = HEAD Content-Length of the VCF):
  target_k   = floor(L * k / 3)  for k = 1, 2
  block_off  = first BGZF block header at or after target_k (its successor
               block must also be a valid BGZF header and the block must
               inflate), found in a 262,144-byte probe range at target_k
  window     = bytes [block_off, block_off + RANGE_BYTES)
  first_pos  = POS of the first complete record (the text before the first
               newline of the window is discarded)
Header range = bytes [0, HEADER_BYTES), must hold the whole VCF header.
"""
from __future__ import annotations

import hashlib
import os
import statistics
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nygc_pl as P  # noqa: E402

BASE = ("https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/"
        "working/20201028_3202_raw_GT_with_annot")
NAME = "20201028_CCDG_14151_B01_GRM_WGS_2020-08-05_{chrom}.recalibrated_variants.vcf.gz"
RANGE_BYTES = 6_000_000
HEADER_BYTES = 65_536
PROBE_BYTES = 262_144


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-sSfL", "--retry", "5", "--max-time", "300", *args],
                          check=True, capture_output=True).stdout


def head_len(url: str) -> int:
    h = curl(["-I", url]).decode("latin-1").replace("\r", "")
    v = [ln.split(":", 1)[1].strip() for ln in h.split("\n") if ln.lower().startswith("content-length:")]
    return int(v[-1])


def main() -> None:
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    chroms, wins = [], []
    chrom_sha = None
    for c in range(1, 23):
        chrom = f"chr{c}"
        url = f"{BASE}/{NAME.format(chrom=chrom)}"
        L = head_len(url)
        hdr = curl(["-r", f"0-{HEADER_BYTES - 1}", url])
        assert len(hdr) == HEADER_BYTES
        info = P.check_header(hdr, chrom, pinned_sha="")
        chrom_sha = chrom_sha or info["chrom_line_sha256"]
        assert info["chrom_line_sha256"] == chrom_sha, f"{chrom}: sample column order differs"
        chroms.append((chrom, L, HEADER_BYTES, hashlib.sha256(hdr).hexdigest()))
        for k in (1, 2):
            target = L * k // 3
            probe = curl(["-r", f"{target}-{target + PROBE_BYTES - 1}", url])
            rel = P.bgzf_resync(probe)
            lines = P.window_lines(probe[rel:])
            first_pos = int(lines[0].split(b"\t", 2)[1])
            n_bi, nvals = 0, []
            for ln in lines:
                meta, arr, skip, cnt = P.parse_record(ln, chrom)
                if arr is not None:
                    n_bi += 1
                    nvals.append(len(arr))
            med = statistics.median(nvals) if nvals else 0
            wins.append((chrom, k, target, target + rel, RANGE_BYTES, first_pos, "-"))
            print(f"{chrom} k={k} L={L} target={target} block_off={target + rel} first_pos={first_pos} "
                  f"probe_records={len(lines)} kept={n_bi} median_values={med}", flush=True)
    with open(os.path.join(out, "chromosomes.tsv"), "w") as fh:
        fh.write("chrom\tvcf_bytes\theader_range_bytes\theader_range_sha256\n")
        for r in chroms:
            fh.write("\t".join(map(str, r)) + "\n")
    with open(os.path.join(out, "windows.tsv"), "w") as fh:
        fh.write("chrom\tk\ttarget_offset\tblock_offset\trange_bytes\tfirst_pos\tsha256\n")
        for r in wins:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"chrom_line_sha256={chrom_sha}")


if __name__ == "__main__":
    main()
