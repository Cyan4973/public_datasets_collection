#!/usr/bin/env bash
# Resolve the pinned iDAS file selection (sources.tsv) with anonymous S3
# ListObjectsV2 metadata requests only. Not part of the download/build path;
# kept to document how sources.tsv was produced (run 2026-12-21).
#
# Selection rule: 30 targets at evenly spaced dates between 2022-03-21 and
# 2022-09-07 (the full span of continuous root-level iDAS acquisition),
# alternating 06:00:00 UTC (local midnight at SURF, MDT) and 18:00:00 UTC
# (local noon). For each target, take the first key at or after the target
# time; accept it only if it is on the same UTC date, starts less than 10
# minutes after the target, and is a complete 28,853,248-byte file. Otherwise
# move the target one day later (up to 10 days) to skip acquisition gaps.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUCKET="https://gdr-data-lake.s3.amazonaws.com"
PREFIX="egs_collab/experiment_2/DAS/iDAS/"
FULL_SIZE=28853248
OUT="$RECIPE_DIR/sources.tsv"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

printf 'target_utc\tkey\tsize_bytes\tetag\tlast_modified\n' > "$TMP"
N=30
SPAN_DAYS=170  # 2022-03-21 .. 2022-09-07 inclusive
for ((i = 0; i < N; i++)); do
  offset=$(( (i * (SPAN_DAYS - 1) + (N - 1) / 2) / (N - 1) ))
  if (( i % 2 == 0 )); then hhmmss="060000"; else hhmmss="180000"; fi
  found=""
  for ((shift = 0; shift <= 10; shift++)); do
    day="$(date -u -d "2022-03-21 + $((offset + shift)) days" +%Y%m%d)"
    start_after="${PREFIX}SURF4100__UTC_${day}_${hhmmss}"
    xml="$(curl -fsS --max-time 60 --retry 3 \
      "$BUCKET/?list-type=2&max-keys=1&prefix=${PREFIX}SURF4100__UTC_&start-after=${start_after}")"
    key="$(printf '%s' "$xml" | grep -o '<Key>[^<]*</Key>' | head -1 | sed 's/<[^>]*>//g')"
    size="$(printf '%s' "$xml" | grep -o '<Size>[0-9]*</Size>' | head -1 | sed 's/<[^>]*>//g')"
    etag="$(printf '%s' "$xml" | grep -o '<ETag>[^<]*</ETag>' | head -1 | sed 's/<[^>]*>//g; s/&quot;//g')"
    lm="$(printf '%s' "$xml" | grep -o '<LastModified>[^<]*</LastModified>' | head -1 | sed 's/<[^>]*>//g')"
    [[ -n "$key" ]] || continue
    stamp="$(printf '%s' "$key" | sed -n 's/.*SURF4100__UTC_\([0-9]\{8\}\)_\([0-9]\{6\}\)\..*/\1 \2/p')"
    kday="${stamp% *}"; ktime="${stamp#* }"
    [[ "$kday" == "$day" ]] || continue
    delta=$(( (10#${ktime:0:2} * 3600 + 10#${ktime:2:2} * 60 + 10#${ktime:4:2}) \
            - (10#${hhmmss:0:2} * 3600 + 10#${hhmmss:2:2} * 60) ))
    (( delta >= 0 && delta < 600 )) || continue
    [[ "$size" == "$FULL_SIZE" ]] || continue
    found="${day}T${hhmmss}Z\t${key}\t${size}\t${etag}\t${lm}"
    break
  done
  [[ -n "$found" ]] || { echo "no acceptable key for target $i" >&2; exit 1; }
  printf '%b\n' "$found" >> "$TMP"
  printf '%b\n' "$found" >&2
done
mv "$TMP" "$OUT"
trap - EXIT
echo "wrote $OUT ($(($(wc -l < "$OUT") - 1)) files)" >&2
