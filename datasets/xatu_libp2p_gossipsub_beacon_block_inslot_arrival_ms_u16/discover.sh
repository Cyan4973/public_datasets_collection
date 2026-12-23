#!/usr/bin/env bash
# Documentation of how the window in dates.tsv was resolved (not part of download/build).
# Prints date, HTTP status, content-length, ETag and Last-Modified for every daily
# libp2p_gossipsub_beacon_block object from 2024-04-18 to 2025-04-12 (HEAD requests only), so the
# empty placeholder exports before 2024-04-26 (6,269 B, one shared ETag), the empty day
# 2024-06-30 and the size step on 2025-04-08 (1.17 -> 1.86 MB, fleet 4 -> 14 sentries) can be
# re-checked. Row counts and the schema/fleet were resolved from the range-fetched footers and
# meta_client_name chunks (see README.md, "Window").
# Usage: bash discover.sh > /tmp/heads.tsv
set -euo pipefail
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/libp2p_gossipsub_beacon_block"
python3 -I -c '
import datetime
d = datetime.date(2024, 4, 18)
while d <= datetime.date(2025, 4, 12):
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
