#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Metadata-only: one CKAN package_show
# call plus one HEAD request (following the CKAN 302 redirect) per monthly CSV.
# Not part of the acceptance path.
#
# Usage: bash discover.sh > sources.tsv.new   (then review and replace sources.tsv)
set -euo pipefail

WORK="${TMPDIR:-/tmp}/bcn_trams_discover.$$"
mkdir -p "$WORK"
trap 'rm -rf "$WORK"' EXIT
UA="openzl-public-datasets-bcn-trams-discover/1.0"
API="https://opendata-ajuntament.barcelona.cat/data/api/3/action/package_show?id=trams"
YEAR="${YEAR:-2025}"

curl -fsS --max-time 120 -A "$UA" -o "$WORK/pkg.json" "$API"

python3 -I -B - "$WORK/pkg.json" "$YEAR" > "$WORK/list.tsv" <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1]))["result"]
year = sys.argv[2]
assert d["license_id"] == "CC-BY-4.0", d["license_id"]
rows = []
for r in d["resources"]:
    m = re.fullmatch(r"(\d{4})_(\d\d)_[A-Za-z]+_TRAMS_TRAMS\.csv", r.get("name", ""))
    if m and m.group(1) == year:
        rows.append((m.group(1) + "_" + m.group(2), r["name"], r["id"], int(r["size"]), r["url"]))
rows.sort()
assert [x[0] for x in rows] == [f"{year}_{i:02d}" for i in range(1, 13)], rows
for row in rows:
    print("\t".join(map(str, row)))
PY

printf 'month\tfilename\tresource_id\tsize_bytes\tlast_modified\turl\n'
while IFS=$'\t' read -r month name rid size url; do
  curl -fsSIL --max-time 60 -A "$UA" "$url" | tr -d '\r' > "$WORK/head.txt"
  clen="$(grep -i '^content-length:' "$WORK/head.txt" | tail -n 1 | awk '{print $2}')"
  lmod="$(grep -i '^last-modified:' "$WORK/head.txt" | tail -n 1 | cut -d' ' -f2- )"
  [[ "$clen" == "$size" ]] || { echo "content-length $clen != CKAN size $size for $name" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$name" "$rid" "$size" "$lmod" "$url"
done < "$WORK/list.tsv"
