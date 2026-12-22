#!/usr/bin/env python3
"""Resolve and pin the window table of the 1kGP phased-panel haplotype recipe.

Documentation of how chromosomes.tsv and windows.tsv were produced
(run once on 2026-12-21; not part of download/build/verify). Network I/O is
done with curl subprocesses; run it from a scratch directory:

  python3 -I scripts/discover.py <out_dir>

Rule, per autosome chr1..chr22 (L = HEAD Content-Length of the VCF):
  target_k   = floor(L * k / 3)  for k = 1, 2
  block_off  = first BGZF block header at or after target_k (its successor
               must also be a BGZF header and the block must inflate), found
               in a probe range starting at target_k
  window     = bytes [block_off, block_off + RANGE_BYTES)
  first_pos  = POS of the first complete record (the text before the first
               newline of the window is discarded)
  sha256     = sha256 of the window bytes
Header range = bytes [0, HEADER_BYTES), must hold the whole VCF header.
The fetched header and window bytes are written under <out_dir>/ in the same
layout download.sh uses, so the recipe can be dry-run against them.
"""
from __future__ import annotations

import collections
import hashlib
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hc_phased as P  # noqa: E402

BASE = ("https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/"
        "working/20220422_3202_phased_SNV_INDEL_SV")
NAME = "1kGP_high_coverage_Illumina.{chrom}.filtered.SNV_INDEL_SV_phased_panel.vcf.gz"
RANGE_BYTES = int(os.environ.get("RANGE_BYTES", "262144"))
HEADER_BYTES = 65_536
PROBE_EXTRA = 65_600  # > one maximal BGZF block, so block_off always falls inside the probe


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-sSfL", "--retry", "5", "--max-time", "300", *args],
                          check=True, capture_output=True).stdout


def head_len(url: str) -> int:
    h = curl(["-I", url]).decode("latin-1").replace("\r", "")
    v = [ln.split(":", 1)[1].strip() for ln in h.split("\n") if ln.lower().startswith("content-length:")]
    return int(v[-1])


def main() -> None:
    out = sys.argv[1]
    os.makedirs(os.path.join(out, "header"), exist_ok=True)
    os.makedirs(os.path.join(out, "ranges"), exist_ok=True)
    chroms, wins = [], []
    chrom_sha = None
    tot_kept = 0
    skips: collections.Counter = collections.Counter()
    for c in range(1, 23):
        chrom = f"chr{c}"
        url = f"{BASE}/{NAME.format(chrom=chrom)}"
        L = head_len(url)
        hdr = curl(["-r", f"0-{HEADER_BYTES - 1}", url])
        assert len(hdr) == HEADER_BYTES
        info = P.check_header(hdr, chrom, pinned_sha="")
        chrom_sha = chrom_sha or info["chrom_line_sha256"]
        assert info["chrom_line_sha256"] == chrom_sha, f"{chrom}: sample column order differs"
        with open(os.path.join(out, "header", f"{chrom}.header_0_{HEADER_BYTES - 1}.bgzf"), "wb") as fh:
            fh.write(hdr)
        chroms.append((chrom, L, HEADER_BYTES, hashlib.sha256(hdr).hexdigest()))
        for k in (1, 2):
            target = L * k // 3
            probe = curl(["-r", f"{target}-{target + RANGE_BYTES + PROBE_EXTRA - 1}", url])
            rel = P.bgzf_resync(probe)
            win = probe[rel:rel + RANGE_BYTES]
            assert len(win) == RANGE_BYTES, (chrom, k, rel)
            boff = target + rel
            lines = P.window_lines(win)
            first_pos = int(lines[0].split(b"\t", 2)[1])
            kept = 0
            for ln in lines:
                _m, hap, skip = P.parse_record(ln, chrom)
                if hap is None:
                    skips[skip] += 1
                else:
                    kept += 1
            tot_kept += kept
            sha = hashlib.sha256(win).hexdigest()
            with open(os.path.join(out, "ranges", f"{chrom}_k{k}_{boff}.bgzf"), "wb") as fh:
                fh.write(win)
            wins.append((chrom, k, target, boff, RANGE_BYTES, first_pos, len(lines), kept, sha))
            print(f"{chrom} k={k} L={L} target={target} block_off={boff} first_pos={first_pos} "
                  f"records={len(lines)} kept={kept}", flush=True)
    with open(os.path.join(out, "chromosomes.tsv"), "w") as fh:
        fh.write("chrom\tvcf_bytes\theader_range_bytes\theader_range_sha256\n")
        for r in chroms:
            fh.write("\t".join(map(str, r)) + "\n")
    with open(os.path.join(out, "windows.tsv"), "w") as fh:
        fh.write("chrom\tk\ttarget_offset\tblock_offset\trange_bytes\tfirst_pos\tcomplete_records\tkept_records\tsha256\n")
        for r in wins:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"chrom_line_sha256={chrom_sha}")
    print(f"kept_records={tot_kept} values={tot_kept * 2 * P.N_SAMPLES} skips={dict(skips)}")


if __name__ == "__main__":
    main()
