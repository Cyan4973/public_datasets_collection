#!/usr/bin/env bash
# Documentation / re-pinning helper (NOT run by download/build/verify).
# Re-runs the ustar header walk that produced scripts/members.tsv: lists the
# zzb28c512n* tars from the ModelScope API tree and, for each, walks 512-byte
# tar headers with range GETs (offset += 512 + ceil(size/512)*512, skipping
# directory entries, honouring GNU 'L' long names and ustar prefixes) until
# the first N regular-file members are found. Prints
#   tar  tar_size  tar_lfs_sha256  member  header_offset  data_offset  size
# Per-member sha256 and row counts in members.tsv were then computed from the
# range-fetched npz bytes (see README.md).
set -euo pipefail
N="${1:-4}"
API="https://www.modelscope.cn/api/v1/datasets/sigmoid/KataGo_ZhiziGo_selfplay/repo?Revision=master&FilePath=data/"
TREE="https://www.modelscope.cn/api/v1/datasets/sigmoid/KataGo_ZhiziGo_selfplay/repo/tree?Revision=master&Root=data&PageNumber=1&PageSize=50"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsS --max-time 60 "$TREE" -o "$TMP/tree.json"
python3 -I -c '
import json, sys
for f in json.load(open(sys.argv[1]))["Data"]["Files"]:
    n = f["Path"].split("/")[-1]
    if n.startswith("zzb28c512n"):
        print(n, f["Size"], f["Sha256"])
' "$TMP/tree.json" | sort > "$TMP/tars.txt"

while read -r tar size sha; do
  url="$(curl -sS --max-time 60 -o /dev/null -w '%{redirect_url}' "$API$tar")"
  off=0; found=0; longname=""
  while [ "$found" -lt "$N" ] && [ "$off" -lt "$size" ]; do
    curl -fsS --max-time 60 -r "$off-$((off + 511))" "$url" -o "$TMP/h"
    read -r typ msize mname < <(python3 -I -c '
import sys
h = open(sys.argv[1], "rb").read()
if h == bytes(512):
    print("END 0 -"); sys.exit()
name = h[0:100].rstrip(b"\0").decode()
pre = h[345:500].rstrip(b"\0").decode() if h[257:263] == b"ustar\x00" else ""
size = int(h[124:136].rstrip(b"\0 ").decode() or "0", 8)
t = chr(h[156]) if h[156] else "0"
print(t, size, (pre + "/" + name) if pre else name)
' "$TMP/h")
    [ "$typ" = "END" ] && break
    data=$((off + 512))
    if [ "$typ" = "L" ]; then
      curl -fsS --max-time 60 -r "$data-$((data + msize - 1))" "$url" -o "$TMP/ln"
      longname="$(tr -d '\0' < "$TMP/ln")"
    elif [ "$typ" = "0" ]; then
      [ -n "$longname" ] && mname="$longname"
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$tar" "$size" "$sha" "$mname" "$off" "$data" "$msize"
      found=$((found + 1)); longname=""
    else
      longname=""
    fi
    off=$((data + (msize + 511) / 512 * 512))
  done
done < "$TMP/tars.txt"
