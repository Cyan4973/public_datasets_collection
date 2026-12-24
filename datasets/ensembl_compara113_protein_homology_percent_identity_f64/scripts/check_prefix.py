#!/usr/bin/env python3
"""Semantic check of one downloaded 8 MiB Compara homology TSV prefix.

Usage: check_prefix.py PREFIX_FILE SPECIES_DIR

Fails (exit 1) unless: the first line is exactly the 15-column release-113
Compara homology header; every complete row (up to the last newline) has 15
TAB-separated fields with species == SPECIES_DIR; there are >= 1000 complete
rows; and the identity field of every complete row parses as a number in
[0, 100].
"""
import sys

EXPECTED_HEADER = (
    "gene_stable_id\tprotein_stable_id\tspecies\tidentity\thomology_type\t"
    "homology_gene_stable_id\thomology_protein_stable_id\thomology_species\t"
    "homology_identity\tdn\tds\tgoc_score\twga_coverage\tis_high_confidence\t"
    "homology_id"
)
MIN_ROWS = 1000


def main() -> int:
    path, species = sys.argv[1], sys.argv[2]
    data = open(path, "rb").read()
    cut = data.rfind(b"\n")
    if cut < 0:
        print(f"{path}: no complete line", file=sys.stderr)
        return 1
    lines = data[: cut + 1].decode("ascii").split("\n")[:-1]
    if lines[0] != EXPECTED_HEADER:
        print(f"{path}: unexpected header {lines[0][:200]!r}", file=sys.stderr)
        return 1
    rows = 0
    for n, line in enumerate(lines[1:], start=2):
        f = line.split("\t")
        if len(f) != 15:
            print(f"{path}: line {n} has {len(f)} fields", file=sys.stderr)
            return 1
        if f[2] != species:
            print(f"{path}: line {n} species {f[2]!r} != {species!r}", file=sys.stderr)
            return 1
        try:
            v = float(f[3])
        except ValueError:
            print(f"{path}: line {n} identity {f[3]!r} is not numeric", file=sys.stderr)
            return 1
        if not (0.0 <= v <= 100.0):
            print(f"{path}: line {n} identity {v} outside [0,100]", file=sys.stderr)
            return 1
        rows += 1
    if rows < MIN_ROWS:
        print(f"{path}: only {rows} complete rows", file=sys.stderr)
        return 1
    print(f"prefix ok {species}: rows={rows} trailing_partial_bytes={len(data) - cut - 1}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
