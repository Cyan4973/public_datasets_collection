#!/usr/bin/env python3
"""Document how the 24 pinned PubChem3D shards were chosen (authoring aid).

Not used by download/build/verify. Given a saved copy of the directory listing
https://ftp.ncbi.nlm.nih.gov/pubchem/Compound_3D/01_conf_per_cmpd/SDF/
(fetched with curl, see discover.sh), print the selection:

* parse all `<start>_<end>.sdf.gz` entries (8- or 9-digit CIDs) and sort them by
  start CID (the listing is lexicographic, so 9-digit names are out of order);
* for k = 0..23 take the target position p = int((k + 0.5) * n / 24) and pick
  the nearest shard (p, p+1, p-1, p+2, ...) whose listed size is >= 15 MB and
  that is not already chosen.

The listed sizes are rounded (e.g. "23M"); exact Content-Length and
Last-Modified come from HEAD requests and are pinned in shards.tsv.
"""
import re
import sys

N_PICK = 24
MIN_BYTES = 15e6


def size_of(text: str) -> float:
    mult = {"K": 1e3, "M": 1e6, "G": 1e9}
    return float(text[:-1]) * mult[text[-1]] if text[-1] in mult else float(text)


def main() -> None:
    listing = open(sys.argv[1], encoding="utf-8", errors="replace").read()
    rows = re.findall(r'href="((\d+)_(\d+)\.sdf\.gz)">[^<]*</a>\s+(\S+ \S+)\s+(\S+)', listing)
    rows.sort(key=lambda r: int(r[1]))
    n = len(rows)
    print(f"# shards_listed={n} first={rows[0][0]} last={rows[-1][0]}", file=sys.stderr)
    chosen = []
    for k in range(N_PICK):
        p = int((k + 0.5) * n / N_PICK)
        for d in range(n):
            hit = None
            for q in (p + d, p - d):
                if 0 <= q < n and size_of(rows[q][4]) >= MIN_BYTES and rows[q] not in chosen:
                    hit = rows[q]
                    break
            if hit:
                chosen.append(hit)
                break
    for r in chosen:
        print(r[0])


if __name__ == "__main__":
    main()
