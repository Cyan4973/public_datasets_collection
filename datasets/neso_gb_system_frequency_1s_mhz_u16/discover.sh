#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-16).  Print-only: it
# never writes into the recipe or downloads a payload.  It fetches the CKAN
# package_show JSON, selects the January and July monthly resources, and issues
# one-byte range GETs to read each file's total size (Content-Range), ETag
# (= MD5 on NESO's Cloudflare R2 bucket for single-part objects) and
# Last-Modified.  ZIP member name/size/CRC32 were read from the local file
# header in a 64 KiB range GET.  Months on the 2.5 mHz lattice (excluded_months.tsv)
# were identified from three 100 KB mid-file range probes per month.
set -euo pipefail
UA="openzl-public-datasets-neso-frequency/1.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsS --max-time 120 --user-agent "$UA" -o "$TMP/pkg.json" \
  "https://api.neso.energy/api/3/action/package_show?id=system-frequency-data"
python3 -I - "$TMP/pkg.json" > "$TMP/list.tsv" <<'EOF'
import json, re, sys
res = json.load(open(sys.argv[1]))["result"]
print(f"# license_title={res['license_title']} resources={len(res['resources'])}", file=sys.stderr)
for r in res["resources"]:
    m = re.match(r"f(?:new)?-(\d{4})-(\d+)\.(csv|zip)$", r["url"].rsplit("/", 1)[-1])
    if m and m.group(2) in ("1", "7"):
        print(f"{m.group(1)}-{int(m.group(2)):02d}\t{r['id']}\t{r['url']}")
EOF
sort "$TMP/list.tsv" | while IFS=$'\t' read -r month rid url; do
  hdr="$(curl -sS -L --max-time 60 --user-agent "$UA" -r 0-0 -D - -o /dev/null "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | grep -i '^content-range' | tail -1 | sed 's#.*/##')"
  etag="$(printf '%s\n' "$hdr" | grep -i '^etag' | tail -1 | sed 's/^[^:]*: *//; s/"//g')"
  lm="$(printf '%s\n' "$hdr" | grep -i '^last-modified' | tail -1 | sed 's/^[^:]*: *//')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$rid" "${url##*/}" "$size" "$etag" "$lm"
done
