#!/usr/bin/env bash
# Documentation of how scripts/pinger_files.tsv was resolved (2026-12-24). Not
# part of the acquisition path. Lists the public imos-data S3 prefix
# IMOS/AATAMS/acoustic_tagging/ (3,779 objects, 5,809,574,105 bytes; four
# ListObjectsV2 pages), fetches TagMetadata.txt, and prints the
# pinger_files.tsv derived by `imos_pinger.py plan` (every per-tag CSV whose
# tag's TagMetadata rows are all sensor_type PINGER: 2,786 files) to stdout for
# diffing against the pinned copy.
# Usage: bash scripts/discover.sh <scratch_dir>   (scratch outside the repo)
set -euo pipefail
SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?scratch directory required}"
mkdir -p "$OUT"
B="https://imos-data.s3-ap-southeast-2.amazonaws.com"
tok=""; i=0
while :; do
  i=$((i + 1))
  url="$B/?list-type=2&prefix=IMOS/AATAMS/acoustic_tagging/"
  if [ -n "$tok" ]; then
    url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$tok")"
  fi
  curl -fsS --max-time 120 -o "$OUT/list$i.xml" "$url"
  tok="$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$OUT/list$i.xml")"
  [ -z "$tok" ] && break
done
curl -fsS --max-time 120 -o "$OUT/TagMetadata.txt" "$B/IMOS/AATAMS/acoustic_tagging/TagMetadata.txt"
python3 -I "$SCRIPTS/imos_pinger.py" plan "$OUT/TagMetadata.txt" "$OUT"/list*.xml
