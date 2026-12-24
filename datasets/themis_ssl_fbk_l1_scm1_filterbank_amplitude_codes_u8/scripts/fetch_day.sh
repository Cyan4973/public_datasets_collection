#!/usr/bin/env bash
# Fetch one pinned daily CDF resumably: fetch_day.sh DATE SIZE ETAG
# (environment: FBK_DAYS_DIR destination root, FBK_USER_AGENT).
# The file lands in DAYS_DIR/YYYY/ only after its size, Apache ETag and CDF v3
# magic match the pin; partial transfers stay as .part and resume on re-runs.
set -euo pipefail
date="$1"; size="$2"; etag="$3"; days="$FBK_DAYS_DIR"; ua="$FBK_USER_AGENT"
url="https://themis.ssl.berkeley.edu/data/themis/tha/l1/fbk/${date:0:4}/tha_l1_fbk_${date}_v01.cdf"
out="$days/${date:0:4}/tha_l1_fbk_${date}_v01.cdf"
part="$out.part"
hdr="$out.headers"
if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then exit 0; fi
mkdir -p "$(dirname "$out")"
rm -f "$out"
if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ] || [ ! -f "$hdr" ]; then
  [ -f "$part" ] && [ "$(stat -c %s "$part")" -ge "$size" ] && rm -f "$part"
  curl --fail --silent --show-error --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --user-agent "$ua" --dump-header "$hdr" --output "$part" "$url" < /dev/null
fi
got="$(stat -c %s "$part")"
[ "$got" = "$size" ] || { rm -f "$part" "$hdr"; echo "ERROR: $date size $got != pinned $size" >&2; exit 1; }
seen="$(tr -d '\r"' < "$hdr" | grep -i '^etag:' | tail -n 1 | cut -d' ' -f2-)"
[ "$seen" = "$etag" ] || { rm -f "$part" "$hdr"; echo "ERROR: $date ETag '$seen' != pinned '$etag'" >&2; exit 1; }
[ "$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')" = "cdf300010000ffff" ] \
  || { rm -f "$part" "$hdr"; echo "ERROR: $date is not an uncompressed CDF v3" >&2; exit 1; }
mv "$part" "$out"
