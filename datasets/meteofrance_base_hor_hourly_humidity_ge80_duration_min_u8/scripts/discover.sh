#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run by the author on 2026-12-25; not
# needed for download/build). Metadata only: one data.gouv.fr API page plus one
# HEAD request per selected object.
#
# Selection rule: data.gouv.fr dataset 'donnees-climatologiques-de-base-horaires',
# resources titled 'HOR_departement_<dep>_periode_2010-2019' whose <dep> is a
# two-digit metropolitan code with an odd number (01, 03, ..., 95; Corsica is
# file 20 and therefore not selected). Overseas files (971..988) are excluded.
# For each object: S3 Content-Length, S3 ETag (single-part MD5 of the object)
# and Last-Modified are pinned. The API 'filesize' is recorded for information
# only: on 2026-12-25 it lagged the bucket for some objects (re-uploaded files
# differing by a few dozen bytes), so the bucket is authoritative.
#
# usage: scripts/discover.sh <out_sources.tsv> [<api_json_out>]
set -euo pipefail
OUT="$1"
API_JSON="${2:-$(mktemp)}"
API="https://www.data.gouv.fr/api/1/datasets/donnees-climatologiques-de-base-horaires/"
curl -fsSL --retry 3 --max-time 120 -o "$API_JSON" "$API"
TMP="$(mktemp)"
python3 -I - "$API_JSON" > "$TMP" <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assert d["license"] == "lov2", d["license"]
rows = []
for r in d["resources"]:
    m = re.fullmatch(r"HOR_departement_(\d+)_periode_2010-2019", r["title"])
    if not m:
        continue
    dep = m.group(1)
    if len(dep) != 2 or int(dep) % 2 != 1:
        continue
    url = r["url"]
    prefix = "https://meteofrance.s3.sbg.io.cloud.ovh.net/"
    assert url.startswith(prefix) and url.endswith(f"/H_{dep}_2010-2019.csv.gz"), url
    rows.append((dep, url[len(prefix):], int(r["filesize"])))
rows.sort()
assert len(rows) == 48, len(rows)
for dep, key, size in rows:
    print(f"{dep}\t{key}\t{size}")
PY
printf 'dep\tkey\tsize_bytes\tetag\tlast_modified\tapi_filesize\n' > "$OUT"
while IFS=$'\t' read -r dep key apisize; do
  hdr="$(curl -fsSI --retry 3 --max-time 60 "https://meteofrance.s3.sbg.io.cloud.ovh.net/$key" | tr -d '\r')"
  len="$(awk 'tolower($1)=="content-length:"{print $2}' <<<"$hdr" | tail -1)"
  etag="$(awk 'tolower($1)=="etag:"{gsub(/"/,"",$2); print $2}' <<<"$hdr" | tail -1)"
  lm="$(grep -i '^last-modified:' <<<"$hdr" | tail -1 | cut -d' ' -f2-)"
  [[ "$len" =~ ^[0-9]+$ ]] || { echo "no Content-Length for $key" >&2; exit 1; }
  [[ "$etag" =~ ^[0-9a-f]{32}$ ]] || { echo "multipart or odd ETag for $key: $etag" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$dep" "$key" "$len" "$etag" "$lm" "$apisize" >> "$OUT"
done < "$TMP"
rm -f "$TMP"
echo "wrote $OUT: $(($(wc -l < "$OUT") - 1)) objects, $(awk -F'\t' 'NR>1{s+=$3} END{printf "%d", s}' "$OUT") bytes"
