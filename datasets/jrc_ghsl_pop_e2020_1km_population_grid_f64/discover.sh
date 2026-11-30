#!/usr/bin/env bash
# Provenance helper: regenerate the pinned tile table (sources.tsv) from
# metadata-only requests. Not part of download/build/verify.
#   1. Apache listing of tiles/ (375 zips)
#   2. HEAD each zip -> exact Content-Length, ETag, Last-Modified
#   3. keep zips with Content-Length >= 2,621,440 bytes (2.5 MiB) -> 80 tiles
#   4. 4 KiB tail range of each kept zip -> central directory: first member
#      (the .tif) deflate/inflated sizes + CRC32, and the local-header offset
#      of the second member (the PDF) = range_bytes
# Usage: bash discover.sh OUT_DIR   (writes OUT_DIR/sources.tsv; default /tmp)
set -euo pipefail

OUT_DIR="${1:-/tmp/ghsl_pop_discover}"
BASE="https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_POP_GLOBE_R2023A/GHS_POP_E2020_GLOBE_R2023A_54009_1000/V1-0/tiles/"
THRESHOLD=2621440
mkdir -p "$OUT_DIR/tails"
cd "$OUT_DIR"

curl -fsS --max-time 120 "$BASE" -o tiles.html
grep -o 'href="GHS_POP[^"]*\.zip"' tiles.html | sed 's/href="//;s/"$//' > names.txt
echo "listed $(wc -l < names.txt) tile zips"

: > heads.tsv
while read -r name; do
  h="$(curl -fsSI --retry 5 --max-time 60 "$BASE$name" | tr -d '\r')"
  printf '%s\t%s\t%s\t%s\n' "$name" \
    "$(grep -i '^content-length:' <<<"$h" | tail -1 | cut -d' ' -f2)" \
    "$(grep -i '^etag:' <<<"$h" | tail -1 | cut -d' ' -f2- | tr -d '"')" \
    "$(grep -i '^last-modified:' <<<"$h" | tail -1 | cut -d' ' -f2-)" >> heads.tsv
done < names.txt

awk -F'\t' -v t="$THRESHOLD" '$2 >= t {print $1}' heads.tsv > selected.txt
echo "selected $(wc -l < selected.txt) zips >= $THRESHOLD bytes"
while read -r name; do
  curl -fsS --retry 5 --max-time 60 -r -4096 "$BASE$name" -o "tails/$name.tail"
done < selected.txt

BASE="$BASE" python3 -I - <<'PY'
import csv, os, re, struct
base = os.environ["BASE"]
heads = {r[0]: r for r in csv.reader(open("heads.tsv"), delimiter="\t")}
rows = []
for name in open("selected.txt").read().split():
    size = int(heads[name][1])
    d = open(f"tails/{name}.tail", "rb").read()
    start = size - len(d)
    e = d.rfind(b"PK\x05\x06")
    count, cdoff = struct.unpack_from("<H", d, e + 10)[0], struct.unpack_from("<I", d, e + 16)[0]
    p = cdoff - start
    members = []
    for _ in range(count):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", d, p)
        fnl, exl, cml = f[10], f[11], f[12]
        members.append((d[p + 46:p + 46 + fnl].decode(), f[4], f[7], f[8], f[9], f[16]))
        p += 46 + fnl + exl + cml
    tif = members[0]
    assert tif[0] == name[:-4] + ".tif" and tif[5] == 0 and tif[1] == 8, members
    tile = re.search(r"_(R\d+_C\d+)\.zip$", name)[1]
    rows.append((tile, name, base + name, size, heads[name][2], heads[name][3], tif[0], members[1][5], tif[3], tif[4], f"{tif[2]:08x}", "-"))
rows.sort(key=lambda r: tuple(int(x) for x in re.findall(r"\d+", r[0])))
with open("sources.tsv", "w") as fh:
    fh.write("tile\tzip_name\turl\tzip_bytes\tetag\tlast_modified\ttif_member\trange_bytes\ttif_compressed_bytes\ttif_bytes\ttif_crc32\trange_sha256\n")
    for r in rows:
        fh.write("\t".join(map(str, r)) + "\n")
print(f"wrote sources.tsv: {len(rows)} tiles, range bytes {sum(r[7] for r in rows)}")
PY
