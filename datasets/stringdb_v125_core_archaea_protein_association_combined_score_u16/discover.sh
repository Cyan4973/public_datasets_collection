#!/usr/bin/env bash
# Documents how organisms_pinned.tsv was resolved (run 2026-12-22). Not part of
# the acceptance path. Writes only to the scratch directory given as $1.
#   1. species.v12.5.txt rows with STRING_type == core and domain == Archaea (77 taxids)
#   2. byte sizes of {taxid}.protein.links.v12.5.txt.gz from the nginx listing
#      of protein.links.v12.5/ (all dated 01-Aug-2026; total 117,380,541 bytes)
set -euo pipefail
OUT="${1:?usage: discover.sh <scratch-dir>}"
mkdir -p "$OUT"
curl -fsS -o "$OUT/species.v12.5.txt" https://stringdb-downloads.org/download/species.v12.5.txt
curl -fsS -o "$OUT/listing.html" https://stringdb-downloads.org/download/protein.links.v12.5/
python3 -I - "$OUT/species.v12.5.txt" "$OUT/listing.html" > "$OUT/organisms_pinned.tsv" <<'PY'
import re, sys
listing = open(sys.argv[2], encoding="utf-8").read()
sizes = {m.group(1): int(m.group(2)) for m in re.finditer(
    r'<a href="(\d+)\.protein\.links\.v12\.5\.txt\.gz">[^<]*</a>\s+\S+ \S+\s+(\d+)', listing)}
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1], encoding="utf-8") if not l.startswith("#")]
sel = sorted((r for r in rows if r[1] == "core" and r[4] == "Archaea"), key=lambda r: int(r[0]))
print("taxid\tsize_bytes\tstring_name_compact")
for r in sel:
    print(f"{r[0]}\t{sizes[r[0]]}\t{r[2]}")
PY
echo "wrote $OUT/organisms_pinned.tsv ($(($(wc -l < "$OUT/organisms_pinned.tsv") - 1)) organisms)"
