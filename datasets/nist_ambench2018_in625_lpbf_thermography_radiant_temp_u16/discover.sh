#!/usr/bin/env bash
# Discovery helper (not part of the download/build/verify path). Documents how
# scripts/members.tsv was produced:
#   1. fetch the RMM record of mds11dn8h01j (license, components, sizes);
#   2. for every layer zip, a 1-byte range GET checks that the server honours
#      Range (data.nist.gov redirects cached files to nist-oar-cache S3, which
#      does; 4 uncached zips are served whole with HTTP 200 and are skipped);
#   3. range-fetch the zip tail (EOCD + central directory) and pin, for the
#      selected .mat member of each zip (layer number ending in 5), its local
#      header offset, the byte range up to the next local header, compressed
#      and uncompressed sizes and CRC32.
# Usage: bash discover.sh /tmp/scratch_dir   (writes scripts/members.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:?scratch dir}"
mkdir -p "$WORK/tails"
UA="openzl-public-datasets-nist-ambench2018/1.0"
BASE="https://data.nist.gov/od/ds/6F0C74FF99CC53D5E05324570681FA761935"
[ "${OFFLINE:-0}" = 1 ] || curl -fsSL --max-time 120 --max-filesize 5000000 -A "$UA" -o "$WORK/rmm.json" \
  "https://data.nist.gov/rmm/records?@id=ark:/88434/mds11dn8h01j"
python3 -I - "$WORK/rmm.json" > "$WORK/zips.tsv" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))["ResultData"][0]
for c in r["components"]:
    fp = c.get("filepath") or ""
    if fp.startswith("NIST_AMBench_625_Build") and fp.endswith(".zip"):
        print(fp, c.get("size") or 0, (c.get("checksum") or {}).get("hash", ""))
PY
: "${OFFLINE:=0}"   # OFFLINE=1 re-parses already fetched tails without network
[ "$OFFLINE" = 1 ] || : > "$WORK/ranges.tsv"
[ "$OFFLINE" = 1 ] || while read -r z size sha; do
  url="$BASE/$z"
  # Range probe; --max-filesize aborts if the server ignores Range (HTTP 200 full body).
  code="$(curl -sSL --max-time 60 --max-filesize 100000 -A "$UA" -r 0-0 -o /dev/null -w '%{http_code}' "$url" 2>/dev/null || true)"
  if [ "$code" != "206" ]; then
    echo "$z norange $code" >> "$WORK/ranges.tsv"; continue
  fi
  # true size from Content-Range
  total="$(curl -sSL --max-time 60 -A "$UA" -r 0-0 -D - -o /dev/null "$url" | tr -d '\r' | awk -F/ 'tolower($0) ~ /^content-range:/ {print $2}' | tail -1)"
  if [ "$size" != "0" ] && [ "$size" != "$total" ]; then
    echo "FATAL: $z size $total != RMM $size" >&2; exit 1
  fi
  start=$(( total > 70000 ? total - 70000 : 0 ))
  curl -fsSL --max-time 120 --max-filesize 80000 -A "$UA" -r "$start-$((total - 1))" \
    -o "$WORK/tails/$z.tail" "$url"
  echo "$z ok $total $start $sha" >> "$WORK/ranges.tsv"
done < "$WORK/zips.tsv"
python3 -I - "$WORK" "$RECIPE_DIR/scripts/members.tsv" <<'PY'
import re, struct, sys
from pathlib import Path
work = Path(sys.argv[1]); out = Path(sys.argv[2])
rows = []
for line in (work / "ranges.tsv").read_text().splitlines():
    f = line.split()
    if f[1] != "ok":
        print("skip", f[0], f[1:], file=sys.stderr); continue
    z, total, start = f[0], int(f[2]), int(f[3])
    sha = f[4] if len(f) > 4 else ""
    if not sha:
        # 5 zips (Build1 581-600, Build2 231-250 and 271-280) have no size or
        # sha256 in the RMM record, and their central-directory offsets do not
        # match the served bytes (the pinned .mat offset lands 1 byte before a
        # different member, the layer's MP4). Only published, checksummed
        # components are used.
        print("skip", z, "no RMM size/sha256", file=sys.stderr); continue
    t =(work / "tails" / (z + ".tail")).read_bytes()
    e = t.rfind(b"PK\x05\x06")
    _s, d, cdd, nd, nt, cs, co, _cl = struct.unpack_from("<IHHHHIIH", t, e)
    assert d == 0 and cdd == 0 and nd == nt and co != 0xFFFFFFFF and t.rfind(b"PK\x06\x07") < 0
    assert co + cs == start + e and co >= start, (z, co, cs, start, e)
    cd = t[co - start:co - start + cs]
    ents, p = [], 0
    for _ in range(nt):
        h = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        assert h[0] == 0x02014B50
        name = cd[p + 46:p + 46 + h[10]].decode("cp437")
        ents.append(dict(name=name, flags=h[3], method=h[4], crc=h[7], csize=h[8], usize=h[9], off=h[16]))
        p += 46 + h[10] + h[11] + h[12]
    assert p == cs
    ents.sort(key=lambda x: x["off"])
    m = re.match(r"NIST_AMBench_625_Build(\d)_Layers_(\d{3})-(\d{3})_([A-Z]+)\.zip$", z)
    build, lo, hi, region = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
    for i, en in enumerate(ents):
        mm = re.match(r"AMB(?:ench|2018)_625_Build(\d)_Layer(\d+)\.mat$", en["name"])
        if not mm:
            assert en["name"].endswith("_RadiantTemp.mp4"), en["name"]
            continue
        layer = int(mm.group(2))
        assert int(mm.group(1)) == build and lo <= layer <= hi, (z, en["name"])
        if layer % 10 != 5:
            continue
        nxt = ents[i + 1]["off"] if i + 1 < len(ents) else co
        assert en["method"] == 8 and en["flags"] & 0x9 == 0, en
        rows.append((build, layer, region, z, total, sha, en["name"], en["off"], nxt - 1,
                     en["csize"], en["usize"], f"{en['crc']:08x}"))
rows.sort()
with out.open("w") as fh:
    fh.write("build\tlayer\tregion\tzip\tzip_size\tzip_sha256\tmember\trange_start\trange_end\tcsize\tusize\tcrc32\n")
    for r in rows:
        fh.write("\t".join(map(str, r)) + "\n")
print(f"members={len(rows)} range_bytes={sum(r[8]-r[7]+1 for r in rows)} usize={sum(r[10] for r in rows)}", file=sys.stderr)
PY
