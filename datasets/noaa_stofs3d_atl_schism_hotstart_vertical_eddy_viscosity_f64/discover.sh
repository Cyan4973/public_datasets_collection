#!/usr/bin/env bash
# Documentation of how sources.tsv was produced (2026-12-25).  Not part of the
# download path; prints a regenerated sources table to stdout so it can be
# diffed against the pinned sources.tsv.
#
# Mesh era: daily t12z rerun restarts of exactly 24,962,763,195 bytes exist
# from 2024-05-14 to 2026-08-16 (about 816 files; an earlier mesh is
# 22,659,046,771 bytes up to 2024-05-13, a later one 26,034,852,385 bytes from
# 2026-08-17).  Days without a restart were observed on 2025-11-04..2025-11-11.
# Selection rule: nominal date 2024-06-01 + 17*k (k = 0..47); if that day has
# no era-sized restart, take the next day that has one (at most 3 days later).
# Slab slot = (5*k) mod 24, node_start = 24,000 + 20,000*slot, 20,000 nodes.
set -euo pipefail
BASE_URL="https://noaa-nos-stofs3d-pds.s3.amazonaws.com"
ERA_SIZE=24962763195
TMP="$(mktemp -d /tmp/stofs3d_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

printf 'k\tdate\tkey\tsize\tetag\tslot\tnode_start\tnode_count\n'
for k in $(seq 0 47); do
  found=0
  for slip in 0 1 2 3; do
    day="$(date -u -d "2024-06-01 + $((17 * k + slip)) days" +%Y%m%d)"
    key="STOFS-3D-Atl/stofs_3d_atl.$day/rerun/stofs_3d_atl.t12z.restart.nc"
    curl --fail --silent --show-error --max-time 60 -o "$TMP/l.xml" "$BASE_URL/?list-type=2&prefix=$key"
    line="$(python3 -I -c '
import re, sys
t = open(sys.argv[1]).read()
for c in re.findall(r"<Contents>(.*?)</Contents>", t, re.S):
    k = re.search(r"<Key>([^<]+)", c).group(1)
    s = re.search(r"<Size>(\d+)", c).group(1)
    e = re.search(r"<ETag>(?:&quot;|\")([^&\"]+)", c).group(1)
    print(f"{k}\t{s}\t{e}")
' "$TMP/l.xml")"
    size="$(printf '%s' "$line" | cut -f2)"
    if [ "$size" = "$ERA_SIZE" ]; then
      slot=$(((5 * k) % 24))
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$k" "$(date -u -d "$day" +%F)" "$key" "$size" \
        "$(printf '%s' "$line" | cut -f3)" "$slot" "$((24000 + 20000 * slot))" 20000
      found=1
      break
    fi
  done
  [ "$found" = 1 ] || { echo "no era restart near k=$k" >&2; exit 1; }
done
