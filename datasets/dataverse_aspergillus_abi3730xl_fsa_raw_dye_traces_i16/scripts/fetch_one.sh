#!/usr/bin/env bash
# Fetch one pinned .fsa file by Dataverse datafile id and validate size, MD5
# and the 'ABIF' magic before publishing it under its pinned filename.
# Usage: fetch_one.sh <dest_dir> <filename> <datafile_id> <size> <md5>
# Env: ACCESS_BASE, UA. Each attempt re-resolves the 303 redirect to a fresh
# presigned S3 URL (the redirect target is never cached).
set -uo pipefail
dir="$1"; fn="$2"; id="$3"; size="$4"; md5="$5"
dest="$dir/$fn"

valid() {
  [ -f "$1" ] && [ "$(stat -c %s "$1")" = "$size" ] \
    && [ "$(md5sum "$1" | cut -d' ' -f1)" = "$md5" ] \
    && [ "$(head -c 4 "$1")" = "ABIF" ]
}

if valid "$dest"; then
  exit 0
fi
rm -f "$dest"
for attempt in 1 2 3 4 5; do
  rm -f "$dest.part"
  # Files are ~64 KB, so a whole-file retry is cheaper than a resume; the
  # stall guard plus a generous per-file ceiling keeps one hung request from
  # blocking a worker.
  if curl --fail --silent --show-error --location \
      --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
      --speed-limit 512 --speed-time 60 --max-time 900 \
      --user-agent "$UA" --output "$dest.part" "$ACCESS_BASE/$id"; then
    if valid "$dest.part"; then
      mv "$dest.part" "$dest"
      echo "fetched file=$fn datafile_id=$id bytes=$size"
      exit 0
    fi
    echo "invalid payload for $fn (attempt $attempt): size/MD5/magic mismatch" >&2
  else
    echo "curl failed for $fn (attempt $attempt)" >&2
  fi
  sleep $((attempt * 15))
done
rm -f "$dest.part"
echo "FAILED file=$fn datafile_id=$id" >&2
exit 1
