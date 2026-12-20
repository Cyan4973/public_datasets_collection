#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Metadata-only: one CKAN package_show
# call, one HEAD request per monthly ZIP (following the CKAN 302 redirect) and
# one 64 KiB tail range GET per ZIP to read the ZIP central directory (member
# name, uncompressed size, CRC-32). Not part of the acceptance path.
#
# Usage: bash discover.sh > sources.tsv.new   (then review and replace sources.tsv)
set -euo pipefail

WORK="${TMPDIR:-/tmp}/bcn_xarxasoroll_discover.$$"
mkdir -p "$WORK"
trap 'rm -rf "$WORK"' EXIT
UA="openzl-public-datasets-bcn-xarxasoroll-discover/1.0"
API="https://opendata-ajuntament.barcelona.cat/data/api/3/action/package_show?id=xarxasoroll-equipsmonitor-dades"
YEAR="${YEAR:-2025}"

curl -fsS --max-time 120 -A "$UA" -o "$WORK/pkg.json" "$API"

python3 -I -B - "$WORK/pkg.json" "$YEAR" > "$WORK/list.tsv" <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1]))["result"]
year = sys.argv[2]
assert d["license_id"] == "CC-BY-4.0", d["license_id"]
rows = []
for r in d["resources"]:
    m = re.fullmatch(r"(\d{4})_(\d\d)[A-Za-z]+_XarxaSoroll_EqMonitor_Dades_1Min\.zip", r.get("name", ""))
    if m and m.group(1) == year:
        rows.append((m.group(1) + "_" + m.group(2), r["name"], r["id"], int(r["size"]), r["url"]))
rows.sort()
assert [x[0] for x in rows] == [f"{year}_{i:02d}" for i in range(1, 13)], rows
for row in rows:
    print("\t".join(map(str, row)))
PY

printf 'month\tfilename\tresource_id\tsize_bytes\tmember\tmember_size\tmember_crc32\tlast_modified\turl\n'
while IFS=$'\t' read -r month name rid size url; do
  curl -fsSIL --max-time 60 -A "$UA" "$url" | tr -d '\r' > "$WORK/head.txt"
  clen="$(grep -i '^content-length:' "$WORK/head.txt" | tail -n 1 | awk '{print $2}')"
  lmod="$(grep -i '^last-modified:' "$WORK/head.txt" | tail -n 1 | cut -d' ' -f2- )"
  [[ "$clen" == "$size" ]] || { echo "content-length $clen != CKAN size $size for $name" >&2; exit 1; }
  curl -fsSL --max-time 60 -A "$UA" -r "$((size - 65536))-$((size - 1))" -o "$WORK/tail.bin" "$url"
  cd_info="$(python3 -I -B - "$WORK/tail.bin" <<'PY'
import struct, sys
t = open(sys.argv[1], "rb").read()
e = t[t.rfind(b"PK\x05\x06"):]
assert struct.unpack("<H", e[10:12])[0] == 1, "expected exactly one ZIP member"
j = t.find(b"PK\x01\x02")
c = struct.unpack("<IHHHHHHIIIHHHHHII", t[j:j + 46])
print(f"{t[j + 46:j + 46 + c[10]].decode()}\t{c[9]}\t{c[7]:08x}")
PY
  )"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$name" "$rid" "$size" "$cd_info" "$lmod" "$url"
done < "$WORK/list.tsv"
