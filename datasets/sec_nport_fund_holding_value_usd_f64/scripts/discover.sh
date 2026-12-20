#!/usr/bin/env bash
# Documents how resources.tsv was resolved (metadata probes only; not part of
# the download/build path). For each selected N-PORT data set: HEAD for size
# and Last-Modified, a 128 KiB tail range for the central directory, and a
# 256-byte range at the FUND_REPORTED_HOLDING.tsv local header offset for the
# exact local header length. Writes resources.tsv to stdout.
#
# Selection rule: every Q2 and Q4 data set from the first one (2019q4)
# through 2026q2 (14 of the 28 listed on 2026-12-20).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UA="${SEC_USER_AGENT:-openzl-public-datasets-collection/1.0 (research dataset recipe; contact: openzl-datasets@example.org)}"
BASE="https://www.sec.gov/files/dera/data/form-n-port-data-sets"
LABELS="2019q4 2020q2 2020q4 2021q2 2021q4 2022q2 2022q4 2023q2 2023q4 2024q2 2024q4 2025q2 2025q4 2026q2"
WORK="${WORK:-$(mktemp -d /tmp/nport_discover.XXXXXX)}"
printf 'label\turl\tsize_bytes\tlast_modified\tcd_offset\tcd_size\tholding_lho\tholding_local_header_bytes\tholding_compressed_bytes\tholding_uncompressed_bytes\tholding_crc32\n'
for q in $LABELS; do
  url="$BASE/${q}_nport.zip"
  curl -fsSL -I --max-time 60 -A "$UA" "$url" | tr -d '\r' > "$WORK/$q.head"; sleep 1
  size="$(awk 'tolower($1)=="content-length:"{v=$2} END{print v}' "$WORK/$q.head")"
  lm="$(awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); v=$0} END{print v}' "$WORK/$q.head")"
  curl -fsSL --max-time 120 -A "$UA" -r "$((size - 131072))-$((size - 1))" -o "$WORK/$q.tail" "$url"; sleep 1
  lho="$(python3 -I - "$WORK/$q.tail" "$size" <<'PY'
import struct, sys
t = open(sys.argv[1], "rb").read(); size = int(sys.argv[2])
_, _, _, _, n, cs, co, _ = struct.unpack("<IHHHHIIH", t[-22:])
p = co - (size - len(t))
for _ in range(n):
    f = struct.unpack("<IHHHHHHIIIHHHHHII", t[p:p + 46])
    name = t[p + 46:p + 46 + f[10]].decode()
    if name == "FUND_REPORTED_HOLDING.tsv":
        print(f[16]); break
    p += 46 + f[10] + f[11] + f[12]
PY
)"
  curl -fsSL --max-time 60 -A "$UA" -r "$lho-$((lho + 255))" -o "$WORK/$q.lh" "$url"; sleep 1
  python3 -I "$RECIPE_DIR/scripts/nport_value.py" discover-parse --tail "$WORK/$q.tail" --size "$size" \
    --local-header "$WORK/$q.lh" --label "$q" --url "$url" --last-modified "$lm"
done
