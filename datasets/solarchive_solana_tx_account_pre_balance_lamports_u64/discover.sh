#!/usr/bin/env bash
# Documents how files.tsv and chunks.tsv were resolved (metadata only, a few MB).
# Not part of the download/build path. Usage: bash discover.sh [scratch_dir]
#   * for every UTC day 2020-10-07..2020-10-20: txs/<day>/index.json at the pinned
#     Hugging Face commit (file list, size, sha256)
#   * for every part file: a one-byte range GET (CDN ETag + Content-Range total),
#     the last 8 bytes (footer length + PAR1), then the full footer
#   * scripts/discover.py parses the footers, applies the day-selection rule and
#     writes files.tsv / chunks.tsv into this directory
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-/tmp/autocollect/solarchive_solana_tx_account_pre_balance_lamports_u64/discover}"
COMMIT="6588cad2832e62be03972ac80d69c6af11d631c8"
BASE="https://huggingface.co/datasets/solarchive/solarchive/resolve/$COMMIT"
mkdir -p "$SCRATCH/pidx" "$SCRATCH/footers"
: > "$SCRATCH/etags.tsv"
for d in $(seq -w 7 20); do
  day="2020-10-$d"
  curl -fsSL --retry 5 --max-time 60 -o "$SCRATCH/pidx/$day.json" "$BASE/txs/$day/index.json"
  python3 -I -c 'import json,sys
for f in json.load(open(sys.argv[1]))["files"]: print(f["name"], f["size_bytes"])' "$SCRATCH/pidx/$day.json" |
  while read -r name size; do
    stem="${name%.parquet}"
    url="$BASE/txs/$day/$name"
    hdr="$(curl -fsSL --retry 5 --max-time 60 -r 0-0 -D - -o /dev/null "$url" | tr -d '\r')"
    etag="$(awk 'tolower($1)=="etag:"{print $2}' <<< "$hdr" | tail -n 1 | tr -d '"')"
    total="$(awk 'tolower($1)=="content-range:"{print $3}' <<< "$hdr" | tail -n 1 | sed 's#.*/##')"
    printf '%s/%s %s %s\n' "$day" "$stem" "$etag" "$total" >> "$SCRATCH/etags.tsv"
    out="$SCRATCH/footers/$day.$stem"
    curl -fsSL --retry 5 --max-time 60 -r "$((size - 8))-$((size - 1))" -o "$out.last8" "$url"
    flen="$(python3 -I -c 'import struct,sys
b=open(sys.argv[1],"rb").read(); assert b[4:]==b"PAR1"; print(struct.unpack("<I",b[:4])[0])' "$out.last8")"
    curl -fsSL --retry 5 --max-time 120 -r "$((size - flen - 8))-$((size - 1))" -o "$out.tail" "$url"
    echo "$day $name size=$size footer=$flen etag=$etag"
  done
done
python3 -I -B "$RECIPE_DIR/scripts/discover.py" "$SCRATCH" "$RECIPE_DIR"
