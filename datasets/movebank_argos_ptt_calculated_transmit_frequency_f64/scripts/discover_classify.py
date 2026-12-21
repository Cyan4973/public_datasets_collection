#!/usr/bin/env python3
"""Per-study token-form / lattice classification of the argos:calcul-freq probes (see discover.sh).

For each CSV prints: handle, bitstream, size, token-form counts, and the number of in-band probe values on
the 0.01 Hz lattice ('fine': hundredths digit non-zero) versus the 0.1 Hz lattice ('coarse').
"""
import csv
import io
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

root = Path(sys.argv[1])
items = {l.split("\t")[0]: l.rstrip("\n").split("\t") for l in open(root / "items.tsv") if l.strip()}
for r in csv.reader(open(root / "argos_csvs.tsv"), delimiter="\t"):
    it, u, sz = r[0], r[1], int(r[2])
    hdr = (root / "heads" / u).read_bytes().split(b"\n")[0].decode("utf-8-sig").rstrip("\r")
    cols = next(csv.reader([hdr]))
    ci = cols.index("argos:calcul-freq")
    forms, fine, coarse = Counter(), 0, 0
    for k in range(3):
        lines = (root / "rng" / f"{u}.{k}").read_bytes().split(b"\n")[1:-1]
        for row in csv.reader(io.StringIO(b"\n".join(lines).decode("utf-8", "replace"))):
            if len(row) != len(cols):
                continue
            t = row[ci]
            if not t:
                forms["empty"] += 1
                continue
            if "E" in t:
                forms["hz_e"] += 1
            elif t.startswith("401."):
                forms["mhz"] += 1
            else:
                forms["other"] += 1
                continue
            try:
                d = Decimal(t)
            except InvalidOperation:
                continue
            if d < 1_000_000:
                d *= 1_000_000
            if d == 401_650_000:
                forms["placeholder"] += 1
                continue
            if not 401_620_000 <= d <= 401_680_000:
                forms["out_of_band"] += 1
                continue
            q = d * 100
            if q % 10:
                fine += 1
            elif q % 100:
                coarse += 1
    print(f"{items[it][1]}\t{u}\t{sz}\t{dict(forms)}\tfine_0.01Hz={fine}\tcoarse_0.1Hz={coarse}")
