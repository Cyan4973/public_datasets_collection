#!/usr/bin/env bash
# Documentation of how scripts/dps310_pins.py was resolved (run once on
# 2026-12-23; NOT called by download/build/verify).
#
# Walks s3://fomo-dataset with anonymous ListObjectsV2 requests:
#   1. data/<deployment>/ prefixes (delimiter '/'),
#   2. data/<deployment>/<trajectory>/ prefixes,
#   3. per trajectory, prefix <trajectory>/metadata/dps310.csv,
# following NextContinuationToken on every level, and prints one line per
# trajectory: "<key> <size> <etag> <last_modified>" or "MISSING <trajectory>".
# Usage: bash scripts/discover.sh > /tmp/autocollect/<id>/pins.txt
set -euo pipefail
BUCKET="https://fomo-dataset.s3.amazonaws.com"

list_all() {   # $1 = prefix, $2 = "delim" or "" ; prints raw XML pages
  local prefix="$1" delim="$2" cont="" url page
  while :; do
    url="$BUCKET/?list-type=2&prefix=$prefix"
    [ -n "$delim" ] && url="$url&delimiter=/"
    [ -n "$cont" ] && url="$url&continuation-token=$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
    page="$(curl -fsS --retry 5 --retry-delay 5 --max-time 120 "$url")"
    printf '%s\n' "$page"
    if printf '%s' "$page" | grep -q '<IsTruncated>true</IsTruncated>'; then
      cont="$(printf '%s' "$page" | sed -n 's/.*<NextContinuationToken>\([^<]*\)<\/NextContinuationToken>.*/\1/p')"
      [ -n "$cont" ] || { echo "FATAL: truncated listing without token" >&2; exit 1; }
    else
      break
    fi
  done
}

prefixes() { grep -o '<Prefix>[^<]*/</Prefix>' | sed 's/<[^>]*>//g' | grep -vx "$1" || true; }

for dep in $(list_all "data/" delim | prefixes "data/"); do
  for traj in $(list_all "$dep" delim | prefixes "$dep"); do
    xml="$(list_all "${traj}metadata/dps310.csv" "")"
    printf '%s' "$xml" | python3 -c '
import re, sys
s = sys.stdin.read(); traj = sys.argv[1]
keys = re.findall(r"<Contents>(.*?)</Contents>", s, re.S)
keys = [c for c in keys if re.search(r"<Key>([^<]*)</Key>", c).group(1) == traj + "metadata/dps310.csv"]
if not keys:
    print("MISSING", traj)
else:
    g = lambda c, t: re.search("<%s>([^<]*)</%s>" % (t, t), c).group(1)
    c = keys[0]
    print(g(c, "Key"), g(c, "Size"), g(c, "ETag").replace("&quot;", "").strip("\""), g(c, "LastModified"))
' "$traj"
  done
done
