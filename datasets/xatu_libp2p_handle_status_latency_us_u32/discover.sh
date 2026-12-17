#!/usr/bin/env bash
# Documentation of how the window in dates.tsv was resolved (not part of download/build).
# Prints date, HTTP status, content-length, ETag and Last-Modified for every daily
# libp2p_handle_status object from 2024-04-20 to 2025-09-05 (HEAD requests only), so the
# start of the export (2024-04-24), the empty days and the volume steps (2025-04-08: 1.2 -> 2.1 MB,
# 2025-08-08: 0.93 -> 12.5 MB) can be re-checked. The fleet behind each step was resolved
# from the meta_client_name column chunks (see README.md, "Window").
# Usage: bash discover.sh > /tmp/heads.tsv
set -euo pipefail
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/libp2p_handle_status"
python3 -I -c '
import datetime
d = datetime.date(2024, 4, 20)
while d <= datetime.date(2025, 9, 5):
    print(d.isoformat(), f"{d.year}/{d.month}/{d.day}.parquet")
    d += datetime.timedelta(days=1)
' | while read -r day rpath; do
  h="$(curl --silent --head --max-time 30 "$BASE_URL/$rpath" | tr -d '\r')"
  code="$(awk 'toupper($1) ~ /^HTTP\// {c=$2} END{print c}' <<<"$h")"
  len="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$h")"
  etag="$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$h" | tr -d '"')"
  lm="$(awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' <<<"$h")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$day" "$rpath" "$code" "$len" "$etag" "$lm"
done
