#!/usr/bin/env bash
# Provenance helper: regenerate the pinned tile table (sources.tsv) from
# metadata-only requests. Not part of download/build/verify.
#   1. Apache listing of tiles/ (375 zips, all last-modified 2024-09-24)
#   2. HEAD each zip -> exact Content-Length, ETag, Last-Modified
#   3. 4 KiB tail range of each zip -> central directory: first member (the
#      .tif) deflate/inflated sizes + CRC32, and the local-header offset of the
#      second member (GHSL_Data_Package_2023_light.pdf) = range_bytes
# Every tile is a candidate (no zip-size preselection); the fill rule is
# applied to decoded values at build time.
# Usage: bash discover.sh OUT_DIR   (writes OUT_DIR/sources.tsv)
set -euo pipefail

OUT_DIR="${1:-/tmp/autocollect/jrc_ghsl_built_v_e2020_1km_volume_u32/discover}"
BASE="https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_V_GLOBE_R2023A/GHS_BUILT_V_E2020_GLOBE_R2023A_54009_1000/V1-0/tiles/"
mkdir -p "$OUT_DIR/heads" "$OUT_DIR/tails"
cd "$OUT_DIR"

curl -fsS --max-time 120 "$BASE" -o tiles.html
grep -o 'href="GHS_BUILT_V_E2020[^"]*\.zip"' tiles.html | sed 's/href="//;s/"$//' > names.txt
echo "listed $(wc -l < names.txt) tile zips"

export BASE
xargs -P 8 -I{} sh -c 'curl -fsSI --retry 5 --max-time 60 "${BASE}{}" | tr -d "\r" > "heads/{}.h" &&
  curl -fsS --retry 5 --max-time 60 -r -4096 "${BASE}{}" -o "tails/{}.tail"' < names.txt

python3 -I - <<'PY'
import os, re, struct
base = os.environ["BASE"]
rows = []
for name in open("names.txt").read().split():
    h = open(f"heads/{name}.h").read()
    def hdr(k):
        return re.findall(rf"(?im)^{k}:\s*(.+)$", h)[-1].strip()
    size = int(hdr("content-length"))
    etag = hdr("etag").strip('"')
    lm = hdr("last-modified")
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
    assert len(members) == 2 and members[1][0] == "GHSL_Data_Package_2023_light.pdf", members
    assert tif[0] == name[:-4] + ".tif" and tif[5] == 0 and tif[1] == 8, members
    tile = re.search(r"_(R\d+_C\d+)\.zip$", name)[1]
    rows.append((tile, name, base + name, size, etag, lm, tif[0], members[1][5], tif[3], tif[4], f"{tif[2]:08x}", "-"))
rows.sort(key=lambda r: tuple(int(x) for x in re.findall(r"\d+", r[0])))
with open("sources.tsv", "w") as fh:
    fh.write("tile\tzip_name\turl\tzip_bytes\tetag\tlast_modified\ttif_member\trange_bytes\ttif_compressed_bytes\ttif_bytes\ttif_crc32\trange_sha256\n")
    for r in rows:
        fh.write("\t".join(map(str, r)) + "\n")
print(f"wrote sources.tsv: {len(rows)} tiles, range bytes {sum(r[7] for r in rows)}, zip bytes {sum(r[3] for r in rows)}")
PY
