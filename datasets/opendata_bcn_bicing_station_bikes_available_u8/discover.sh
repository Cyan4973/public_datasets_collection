#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Metadata-only: CKAN package_show plus
# two small HTTP range reads per archive (32-byte 7z start header and the
# plain end header, ~150 bytes). Not part of the acceptance path.
#
# Usage: bash discover.sh > sources.tsv.new   (then review and replace sources.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${TMPDIR:-/tmp}/bicing_discover.$$"
mkdir -p "$WORK"
trap 'rm -rf "$WORK"' EXIT
UA="openzl-public-datasets-bicing-discover/1.0"
API="https://opendata-ajuntament.barcelona.cat/data/api/3/action/package_show?id=estat-estacions-bicing"

curl -fsS --max-time 120 -A "$UA" -o "$WORK/pkg.json" "$API"

python3 -I -B - "$WORK/pkg.json" > "$WORK/list.tsv" <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1]))["result"]
assert d["license_id"] == "CC-BY-4.0", d["license_id"]
rows = []
for r in d["resources"]:
    m = re.fullmatch(r"(2024)_(\d\d)_[A-Za-z]+_BicingNou_ESTACIONS\.7z", r.get("name", ""))
    if m:
        rows.append((m.group(1) + "_" + m.group(2), r["name"], r["id"], int(r["size"]), r["url"]))
rows.sort()
assert [x[0] for x in rows] == [f"2024_{i:02d}" for i in range(1, 13)], rows
for row in rows:
    print("\t".join(map(str, row)))
PY

printf 'month\tfilename\tresource_id\tsize_bytes\tmember_name\tunpack_size\tmember_crc32\tpack_size\turl\n'
while IFS=$'\t' read -r month name rid size url; do
  curl -fsSL --max-time 60 -A "$UA" -r 0-31 -o "$WORK/head.bin" "$url"
  python3 -I -B - "$RECIPE_DIR/scripts" "$WORK/head.bin" > "$WORK/range.txt" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import sevenz
sh = sevenz.parse_start_header(open(sys.argv[2], "rb").read())
print(32 + sh["next_header_offset"], 32 + sh["next_header_offset"] + sh["next_header_size"] - 1)
PY
  read -r start end < "$WORK/range.txt"
  [[ "$((end + 1))" == "$size" ]] || { echo "end header does not end at CKAN size for $name" >&2; exit 1; }
  curl -fsSL --max-time 60 -A "$UA" -r "$start-$end" -o "$WORK/tail.bin" "$url"
  python3 -I -B - "$RECIPE_DIR/scripts" "$WORK/head.bin" "$WORK/tail.bin" "$month" "$name" "$rid" "$size" "$url" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import sevenz
sh = sevenz.parse_start_header(open(sys.argv[2], "rb").read())
info = sevenz.parse_next_header(open(sys.argv[3], "rb").read(), sh["next_header_crc"])
month, name, rid, size, url = sys.argv[4:9]
print("\t".join([month, name, rid, size, info["member_name"], str(info["unpack_size"]),
                 f"{info['crc32']:08x}", str(info["pack_size"]), url]))
PY
done < "$WORK/list.tsv"
