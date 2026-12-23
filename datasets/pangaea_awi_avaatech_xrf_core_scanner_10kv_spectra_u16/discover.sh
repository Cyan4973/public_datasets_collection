#!/usr/bin/env bash
# Documentation of how cores.tsv / excluded.tsv were resolved (not part of the
# download/build path; writes fresh tables into a temporary directory and
# prints its path). Only metadata is fetched: search JSON, per-dataset
# JSON-LD, a 1-byte range (ZIP size, Last-Modified), the last 64 KiB of each
# ZIP and, when larger, its central directory. No spectra are read.
# 1. PANGAEA search JSON for keyword:awixrfraw2015 (210 hits on 2026-12-22);
#    keep the 104 whose citation author is exactly 'Kuhn, G (2015)'.
# 2. Per dataset: JSON-LD (license, conditionsOfAccess, contentUrl), ZIP
#    end-of-central-directory, central directory.
# 3. scripts/discover.py applies the selection rule (see its docstring).
# hs.pangaea.de answers 503 'loading from tape' for archived ZIPs: retried.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
P="$TMP/probe"; mkdir -p "$P"
get() {  # get URL OUT [RANGE] -> http code 200/206 or retry
  local t code
  for t in 1 2 3 4 5 6 7 8 9 10; do
    code="$(curl -s --max-time 300 ${3:+-r "$3"} -D "$2.hdr" -o "$2" -w '%{http_code}' "$1" || true)"
    case "$code" in 200|206) return 0 ;; esac
    sleep 60
  done
  return 1
}
curl -fsS --max-time 120 -o "$TMP/search.json" \
  'https://www.pangaea.de/advanced/search.php?q=keyword:awixrfraw2015&count=500'
python3 -I - "$TMP/search.json" > "$P/ids.tsv" <<'PY'
import html, json, re, sys
rows = []
for r in json.load(open(sys.argv[1], encoding="utf-8"))["results"]:
    h = r["html"]
    if html.unescape(re.search(r"<strong>(.*?)</strong>", h, re.S).group(1)) != "Kuhn, G (2015):":
        continue
    t = html.unescape(re.search(r"</strong>\s*(.*?)</a>", h, re.S).group(1)).strip()
    core = re.match(r"X-ray fluorescence on sediment core (\S+) \(raw data from XRF-core scanner\)$", t).group(1)
    rows.append((int(r["URI"].rsplit(".", 1)[1]), core))
for pid, core in sorted(rows):
    print(f"{pid}\t{core}")
PY
while IFS=$'\t' read -r pid core; do
  d="$P/$pid"; mkdir -p "$d"
  get "https://doi.pangaea.de/10.1594/PANGAEA.$pid?format=metadata_jsonld" "$d/jsonld.json" || continue
  url="$(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]))["distribution"];d=d[0] if isinstance(d,list) else d;print(d["contentUrl"])' "$d/jsonld.json")"
  get "$url" "$d/r1" 0-0 || continue
  mv "$d/r1.hdr" "$d/h1.txt"
  size="$(grep -i '^content-range:' "$d/h1.txt" | tail -n 1 | sed 's#.*/##' | tr -dc 0-9)"
  echo "$size" > "$d/size.txt"
  st=$((size > 65536 ? size - 65536 : 0))
  get "$url" "$d/tail.bin" "$st-$((size - 1))" || continue
  read -r cdoff cdsz < <(python3 -I -c 'import sys;sys.path.insert(0,sys.argv[3]);import xrfzip;t=open(sys.argv[1],"rb").read();o,s,n=xrfzip.parse_eocd(t,int(sys.argv[2]));print(o,s)' "$d/tail.bin" "$size" "$RECIPE_DIR/scripts")
  if [ "$cdoff" -lt "$st" ]; then get "$url" "$d/cd.bin" "$cdoff-$((cdoff + cdsz - 1))" || true; fi
  sleep 1
done < "$P/ids.tsv"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$P" "$TMP"
echo "fresh tables in $TMP (compare with cores.tsv / excluded.tsv)"
