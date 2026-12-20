#!/usr/bin/env bash
# Re-derive scripts/members.tsv: for each t-less_v2_test_kinect_NN.zip fetch only the last
# 80,000 bytes (EOCD + ~63 KB central directory) with an HTTP Range request, then pin the
# info.yml member and the 14 selected depth members (views 0,36,...,468) per scene:
# local header offset, byte range up to the next member, compressed/uncompressed size, CRC32,
# and the zip Content-Length + ETag. About 1.6 MB of metadata is transferred.
# Usage: bash discover.sh [OUT_TSV]   (default: scripts/members.tsv next to this script)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/scripts/members.tsv}"
WORK="$(mktemp -d /tmp/tless_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
BASE="http://ptak.felk.cvut.cz/darwin/t-less/v2"
for i in $(seq -w 1 20); do
  url="$BASE/t-less_v2_test_kinect_$i.zip"
  code="$(curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -r -80000 \
    -D "$WORK/$i.headers" -o "$WORK/$i.tail" -w '%{http_code}' "$url")"
  [[ "$code" == "206" ]] || { echo "scene $i: HTTP $code, expected 206" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/tless.py" discover --tails "$WORK" --out "$OUT"
