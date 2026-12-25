#!/usr/bin/env bash
# Documents how scripts/pinned_files.tsv was resolved (2026-12-25). Not part of
# the download/build/verify contract. Prints the TSV to stdout; diff it against
# scripts/pinned_files.tsv to detect upstream changes.
#   selection: months 1968-01 + 7k (k = 0..54), i.e. every 7th month of
#   1968-01..1999-12, which rotates through all 12 calendar months.
set -euo pipefail
BASE_URL="https://www.ncei.noaa.gov/data/international-comprehensive-ocean-atmosphere/v3/archive/final-untrim/"
TMP="$(mktemp -d /tmp/icoads_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --max-time 120 -o "$TMP/listing.html" "$BASE_URL"
python3 -I - "$TMP/listing.html" <<'EOF'
import re, sys
t = open(sys.argv[1]).read()
rows = re.findall(r'<a href="(IMMA1_R3\.1\.0_(\d{4})-(\d\d)\.gz)">.*?</td>\s*<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>', t, re.S)
info = {(int(y), int(m)): (f, d.strip(), int(s)) for f, y, m, d, s in rows}
months = [(y, m) for y in range(1968, 2000) for m in range(1, 13)][::7]
print("file\tsize_bytes\tlisting_mtime")
for k in months:
    f, d, s = info[k]
    print(f"{f}\t{s}\t{d}")
print(f"# listed IMMA1 files: {len(rows)}; selected {len(months)}; bytes {sum(info[k][2] for k in months)}", file=sys.stderr)
EOF
