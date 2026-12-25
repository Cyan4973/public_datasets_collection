#!/usr/bin/env bash
# fetch_chunk.sh BASE_URL CHUNK_DIR KEY SIZE MD5
# Fetch one chunk object of white1986/n2u/em/1_1_50, resumable.
# Primary path: "Accept-Encoding: gzip" is sent explicitly and curl runs WITHOUT
# --compressed, so the stored gzip bytes are written as <key>.gz and must match
# the pinned stored size and MD5 (= single-part S3 ETag).
# Fallback: if an intercepting proxy still hands back the decoded payload
# (exactly w*h bytes for the key's x/y range, no gzip magic), it is kept as
# <key>.raw and accepted by decoded size only; download.sh then records a
# SHA-256 of every decoded chunk that verify.sh re-checks.
set -euo pipefail
base="$1" dir="$2" key="$3" size="$4" md5="$5"
IFS='_' read -r xr yr _zr <<< "$key"
DECODED=$(( (${xr#*-} - ${xr%-*}) * (${yr#*-} - ${yr%-*}) ))
out="$dir/$key.gz"
raw="$dir/$key.raw"
ok() { [ -s "$1" ] && [ "$(wc -c < "$1" | tr -d ' ')" = "$size" ] && printf '%s  %s\n' "$md5" "$1" | md5sum --check --status; }
is_decoded() { [ -s "$1" ] && [ "$(wc -c < "$1" | tr -d ' ')" = "$DECODED" ] && [ "$(head -c 2 "$1" | od -An -tx1 | tr -d ' \n')" != "1f8b" ]; }
if ok "$out"; then rm -f "$raw"; exit 0; fi
if is_decoded "$raw" && [ ! -e "$out" ]; then exit 0; fi
rm -f "$out" "$raw"
for attempt in 1 2 3; do
  if curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --header 'Accept-Encoding: gzip' \
      --user-agent "openzl-public-datasets-white1986-n2u/1.0" \
      --output "$out.part" "$base/$key"; then
    if ok "$out.part"; then mv "$out.part" "$out"; exit 0; fi
    if is_decoded "$out.part"; then
      echo "WARN: $key came back decoded ($DECODED bytes, no gzip magic); kept as .raw, stored MD5 not verifiable" >&2
      mv "$out.part" "$raw"; exit 0
    fi
    got="$(wc -c < "$out.part" | tr -d ' ')"
    echo "WARN: $key attempt $attempt: size $got (want stored $size or decoded $DECODED) or MD5 mismatch; refetching" >&2
    rm -f "$out.part"
  else
    echo "WARN: $key attempt $attempt: curl failed" >&2
    # keep .part for resume unless it is already at least the stored size
    if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -ge "$size" ]; then rm -f "$out.part"; fi
  fi
done
echo "FATAL: $key could not be fetched with the pinned size/MD5" >&2
exit 1
