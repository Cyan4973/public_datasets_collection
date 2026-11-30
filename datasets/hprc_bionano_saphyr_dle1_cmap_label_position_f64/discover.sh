#!/usr/bin/env bash
# Documents how scripts/cmaps.tsv was resolved (not run by download/build).
# 1. List every sample prefix under working/HPRC/ (S3 ListObjectsV2, delimiter '/').
# 2. For each sample, list raw_data/bionano/ and keep *_Saphyr_DLE1_*.cmap keys.
# Output (stdout): sample<TAB>key<TAB>size<TAB>etag<TAB>last_modified
set -euo pipefail
BUCKET="https://human-pangenomics.s3.amazonaws.com"
list() { # list PREFIX [DELIM] -> raw XML pages concatenated
  local prefix="$1" delim="${2:-}" cont="" out
  while :; do
    local q="list-type=2&prefix=${prefix}"
    [[ -n "$delim" ]] && q="$q&delimiter=$delim"
    [[ -n "$cont" ]] && q="$q&continuation-token=$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
    out="$(curl -fsS --retry 5 --max-time 120 "$BUCKET/?$q")"
    printf '%s\n' "$out"
    cont="$(printf '%s' "$out" | grep -o '<NextContinuationToken>[^<]*' | sed 's/<NextContinuationToken>//' || true)"
    [[ -z "$cont" ]] && break
  done
}
list "working/HPRC/" "/" | grep -o '<Prefix>working/HPRC/[^<]*/</Prefix>' | sed 's/<Prefix>working\/HPRC\///; s/\/<\/Prefix>//' | sort -u > /tmp/hprc_samples.$$
while read -r s; do
  list "working/HPRC/$s/raw_data/bionano/" | sed 's/<Contents>/\n/g' \
    | grep -E '<Key>[^<]*_Saphyr_DLE1_[0-9]+\.cmap</Key>' \
    | sed -E 's/.*<Key>([^<]*)<\/Key><LastModified>([^<]*)<\/LastModified><ETag>&quot;([^&]*)&quot;<\/ETag><Size>([0-9]+)<\/Size>.*/\1\t\4\t\3\t\2/' \
    | while IFS=$'\t' read -r key size etag lm; do printf '%s\t%s\t%s\t%s\t%s\n' "$s" "$key" "$size" "$etag" "$lm"; done \
    || true
done < /tmp/hprc_samples.$$
rm -f /tmp/hprc_samples.$$
