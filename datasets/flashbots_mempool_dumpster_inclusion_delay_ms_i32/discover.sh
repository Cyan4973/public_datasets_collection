#!/usr/bin/env bash
# Metadata-only discovery that produced days.tsv: for every UTC day from
# 2023-09-25 to 2023-12-31 (the publisher's per-day inclusion-cutoff regime;
# earlier files were backfilled retroactively, see README), HEAD the daily parquet and fetch only its footer
# tail (<= 64 KiB) to pin size, footer length, footer SHA-256, row count, and
# the byte total of the four projected column chunks. Writes to stdout.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://mempool-dumpster.flashbots.net/ethereum/mainnet"
TMP="$(mktemp -d /tmp/mdpq_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

echo -e "#day\tparquet_bytes\tfooter_len\tfooter_sha256\tnum_rows\trowgroups\tchunk_bytes"
day="2023-09-25"
end="2023-12-31"
while [[ "$day" < "$end" || "$day" == "$end" ]]; do
  month="${day:0:7}"
  url="$BASE/$month/$day.parquet"
  size="$(curl -fsSI --max-time 60 --retry 5 "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  curl -fsS --max-time 120 --retry 5 -r "$((size - 65536))-$((size - 1))" -o "$TMP/tail.bin" "$url"
  info="$(python3 -I "$RECIPE_DIR/scripts/mdpq.py" footer-info "$TMP/tail.bin")"
  python3 -I - "$day" "$size" "$info" <<'PY'
import json, sys
day, size, info = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
print("\t".join([day, size, str(info["footer_len"]), info["footer_sha256"], str(info["num_rows"]),
                 str(info["rowgroups"]), str(info["chunk_bytes"])]))
PY
  day="$(date -u -d "$day + 1 day" +%F)"
done
