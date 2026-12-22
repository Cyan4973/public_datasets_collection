#!/usr/bin/env bash
# Re-derive resources.tsv for oedi_tts_pv_system_size_dc_kw_f64 (documentation
# of how the pins were resolved; download.sh never calls this).
#
#   1. anonymous S3 ListObjectsV2 of s3://oedi-data-lake/tracking-the-sun/2024/
#      (the 2024 release; the 2018-2023 releases under sibling prefixes are
#      not used) -> 27 state partition keys with size and ETag
#   2. for each key, an HTTP range GET of the last 131,072 bytes (whole file
#      when smaller), which always holds the ~18 KB Parquet footer
#   3. scripts/tts.py pin parses the footer, checks the pv_system_size_dc
#      schema (flat OPTIONAL DOUBLE) and prints one resources.tsv row:
#      footer length + sha256, file rows, row groups, column-chunk bytes
#
# Output goes to stdout; scratch to ${TMPDIR:-/tmp}.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUCKET_URL="https://oedi-data-lake.s3.amazonaws.com"
PREFIX="tracking-the-sun/2024/"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/tts_discover.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

curl -fsS --retry 5 --max-time 120 -o "$WORK/list.xml" "$BUCKET_URL/?list-type=2&prefix=$PREFIX"
python3 -I - "$WORK/list.xml" > "$WORK/keys.txt" <<'PY'
import re, sys
x = open(sys.argv[1], encoding="utf-8").read()
if "<IsTruncated>false</IsTruncated>" not in x:
    raise SystemExit("listing truncated")
for m in re.finditer(r"<Contents>(.*?)</Contents>", x):
    c = m.group(1)
    g = lambda t: re.search(f"<{t}>(.*?)</{t}>", c).group(1)
    key = g("Key")
    if key.endswith(".snappy.parquet"):
        print(key, g("Size"), g("ETag").replace("&quot;", "").replace('"', ""))
PY

printf '# state\tkey\tsize\tetag\tfooter_len\tfooter_sha256\tnum_rows\tnum_row_groups\tchunk_bytes\n'
while read -r key size etag; do
  state="$(printf '%s' "$key" | sed -n 's#.*/state=\([A-Z][A-Z]\)/.*#\1#p')"
  [ -n "$state" ] || { echo "ERROR: cannot parse state from $key" >&2; exit 1; }
  curl -fsS --retry 5 --max-time 120 -r -131072 -o "$WORK/tail.bin" "$BUCKET_URL/$key"
  python3 -I -B "$RECIPE_DIR/scripts/tts.py" pin "$WORK/tail.bin" "$state" "$key" "$size" "$etag"
done < "$WORK/keys.txt"
