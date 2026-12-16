#!/usr/bin/env bash
# Documents how sources.tsv was resolved (not part of the acceptance path).
# Lists the IONEX_final year directories, keeps only JPLGddd0.yyI.gz short
# names, and for each file does a 6000-byte range GET: exact size from
# Content-Range, Last-Modified, ETag, and the gzip-decompressed header prefix
# (program line and MAPPING FUNCTION). Writes
# $DATA_DIR/discovery/<id>/sources.discovered.tsv and diffs it with sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="jpl_gim_ionex_final_vtec_maps_i16"
OUT="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
BASE="https://sideshow.jpl.nasa.gov/pub/iono_daily/IONEX_final"
YEARS="${YEARS:-2014 2019 2023}"
mkdir -p "$OUT/heads"

: > "$OUT/files.txt"
for y in $YEARS; do
  curl -fsS --max-time 60 "$BASE/y$y/" -o "$OUT/list_$y.html"
  grep -oE 'href="JPLG[0-9]{3}0\.[0-9]{2}I\.gz"' "$OUT/list_$y.html" \
    | sed -E 's/href="(.*)"/\1/' | sort -u | sed "s|^|$y |" >> "$OUT/files.txt"
done
echo "listed $(wc -l < "$OUT/files.txt") JPLG files for years: $YEARS"

while read -r y f; do
  [[ -s "$OUT/heads/$f.part" ]] && continue
  curl -fsS -L --max-time 60 --retry 3 -r 0-5999 \
    -D "$OUT/heads/$f.hdr" -o "$OUT/heads/$f.part" "$BASE/y$y/$f"
done < "$OUT/files.txt"

python3 -I - "$OUT" "$RECIPE_DIR/sources.tsv" <<'PY'
import collections, re, sys, zlib
from pathlib import Path
out = Path(sys.argv[1]); pinned = Path(sys.argv[2])
rows = []; hdr_counts = collections.Counter()
for line in (out / "files.txt").read_text().split("\n"):
    if not line.strip():
        continue
    y, f = line.split()
    h = (out / "heads" / f"{f}.hdr").read_bytes().decode("latin-1")
    size = re.findall(r"Content-Range: bytes 0-\d+/(\d+)", h, re.I)[-1]
    lm = re.findall(r"Last-Modified: ([^\r\n]*)", h, re.I)[-1]
    etag = re.findall(r"ETag: ([^\r\n]*)", h, re.I)[-1].strip('"')
    txt = zlib.decompressobj(31).decompress((out / "heads" / f"{f}.part").read_bytes()).decode("ascii", "replace")
    for ln in txt.split("\n"):
        lab = ln[60:].strip()
        if lab == "PGM / RUN BY / DATE":
            hdr_counts[("pgm", ln[:40].rstrip())] += 1
        elif lab == "MAPPING FUNCTION":
            hdr_counts[("mapping", ln[:60].strip())] += 1
    rows.append(f"{y}\t{f}\t{size}\t{lm}\t{etag}\t{'https://sideshow.jpl.nasa.gov/pub/iono_daily/IONEX_final/y' + y + '/' + f}")
rows.sort(key=lambda r: (r.split("\t")[0], r.split("\t")[1][9:11], r.split("\t")[1][4:7]))
(out / "sources.discovered.tsv").write_text("year\tfilename\tsize_bytes\tlast_modified\tetag\turl\n" + "\n".join(rows) + "\n")
for k, v in sorted(hdr_counts.items()):
    print(v, k)
pin = ["\t".join(r.split("\t")[:6]) for r in pinned.read_text().split("\n")[1:] if r.strip()]
print("matches_pinned_sources" if pin == rows else "DIFFERS_FROM_PINNED_SOURCES")
PY
