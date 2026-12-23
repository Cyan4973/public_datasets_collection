#!/usr/bin/env bash
# Fetch one inclusive byte range of a pinned 4DN mcool into OUT.
# Usage: fetch_range.sh URL START END OUT ETAG FILESIZE
# Rejects anything but HTTP 206 with Content-Range "bytes START-END/FILESIZE",
# the pinned S3 ETag, and exactly END-START+1 bytes. Complete blocks already
# on disk are kept (re-runs resume). Copied from datasets/fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32 (originally adapted from the cellxgene_kuppe recipe).
set -euo pipefail
url="$1"; start="$2"; end="$3"; out="$4"; etag="$5"; size="$6"
want=$((end - start + 1))
if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$want" ]; then
  exit 0
fi
mkdir -p "$(dirname "$out")"
part="$out.part.$$"
hdr="$out.hdr.$$"
trap 'rm -f "$part" "$hdr"' EXIT
curl --fail --silent --show-error --location --range "$start-$end" \
  --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
  --speed-limit 1024 --speed-time 120 \
  --user-agent "openzl-public-datasets-fourdn-mcool-count/1.0" \
  --dump-header "$hdr" --output "$part" "$url" < /dev/null
status="$(tr -d '\r' < "$hdr" | awk '/^HTTP\//{code=$2} END{print code}')"
range="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{v=$2" "$3} END{print v}')"
seen="$(tr -d '\r"' < "$hdr" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
[ "$status" = "206" ] || { echo "ERROR: $url range $start-$end returned HTTP $status" >&2; exit 1; }
[ "$range" = "bytes $start-$end/$size" ] || { echo "ERROR: $url Content-Range '$range' != 'bytes $start-$end/$size'" >&2; exit 1; }
[ "$seen" = "$etag" ] || { echo "ERROR: $url ETag '$seen' != pinned '$etag'" >&2; exit 1; }
[ "$(stat -c %s "$part")" = "$want" ] || { echo "ERROR: $url range $start-$end short body" >&2; exit 1; }
mv "$part" "$out"
