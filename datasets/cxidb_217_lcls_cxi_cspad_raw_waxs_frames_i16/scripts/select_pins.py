#!/usr/bin/env python3
"""Apply the fixed selection rule to discover.sh's heads.tsv and print pins.tsv.

Rule (deterministic, documented in README/manifest):
  * candidates: every published R0xxStageN.h5 with 61 <= xx <= 92 (pure water)
  * keep every candidate whose Content-Length <= 20 MiB (20,971,520 bytes)
  * for each freezing stage 1..7 that then has no kept file, also keep the
    smallest file of that stage (ties broken by file name)
Shots per file are inferred from size (N = round((len - 2048) / 4,593,928));
download.sh re-checks N against the HDF5 dataspace.
"""
import re
import sys

CAP = 20 * 1024 * 1024
rows = []
for line in open(sys.argv[1]):
    name, length, lm, etag = line.rstrip("\n").split("\t")
    m = re.fullmatch(r"R0(\d\d)Stage(\d)\.h5", name)
    run, stage = int(m.group(1)), int(m.group(2))
    rows.append((name, run, stage, int(length), lm, etag))

keep = {r[0]: "size_le_20MiB" for r in rows if r[3] <= CAP}
for stage in range(1, 8):
    if not any(r[2] == stage and r[0] in keep for r in rows):
        cands = sorted((r for r in rows if r[2] == stage), key=lambda r: (r[3], r[0]))
        if cands:
            keep[cands[0][0]] = f"smallest_stage{stage}_file"

print("# file\trun\tstage\tcontent_length\tshots\tlast_modified\tetag\treason")
for name, run, stage, length, lm, etag in sorted(rows):
    if name in keep:
        shots = round((length - 2048) / 4593928)
        print(f"{name}\tR0{run}\t{stage}\t{length}\t{shots}\t{lm}\t{etag}\t{keep[name]}")
