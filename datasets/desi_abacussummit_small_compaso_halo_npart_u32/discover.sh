#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not run by download.sh.
#
# Lists the AbacusSummit 'small' boxes on the DESI public cosmosim portal,
# takes NBOX boxes evenly spaced over the sorted list (all are
# AbacusSummit_small_c000_phNNNN), and for each box at z0.500:
#   - lists halos/z0.500/halo_info/ and requires exactly halo_info_000.asdf
#     (no halo_info_001+), plus checksums.crc32 (whole-file CRC32, recorded
#     for reference only since range reads cannot check it)
#   - HEADs the file for Content-Length / Last-Modified
#   - range-GETs the last 8 KiB to read the '#ASDF BLOCK INDEX'
#   - range-GETs the YAML tree [0, first block) and reads data.N
#     (source, uint32, little, shape) and MinL1HaloNP / Redshift / SimName
#   - range-GETs the 54-byte ASDF block header of the N block
# and writes one row per box to sources.tsv. If a box fails a check it is
# replaced by the next box in the sorted list.
# Usage: bash discover.sh [OUT_TSV]   (scratch goes to /tmp/autocollect/...)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/abacus_asdf.py"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
NBOX="${NBOX:-30}"
BASE="https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/small"
UA="openzl-public-datasets-abacussummit/1.0"
TMP="/tmp/autocollect/desi_abacussummit_small_compaso_halo_npart_u32/discover"
mkdir -p "$TMP"

curl -fsS --retry 5 --max-time 120 --user-agent "$UA" "$BASE/" -o "$TMP/listing.html"
grep -o 'href="AbacusSummit_small_c000_ph[0-9]*/"' "$TMP/listing.html" \
  | sed 's/href="//; s/\/"//' | sort -u > "$TMP/boxes.txt"
TOTAL="$(wc -l < "$TMP/boxes.txt")"
echo "boxes_listed=$TOTAL"

printf 'box\turl\tfile_bytes\tlast_modified\tcrc32\ttree_bytes\ttree_sha256\tindex_offset\tindex_bytes\tindex_sha256\tn_source\tn_halos\tblock_offset\tblock_bytes\tused_size\tdata_size\tblock_md5\tmin_l1_halo_np\tparticle_mass_hmsun\n' > "$OUT.tmp"

pick=0
k=0
while [ "$k" -lt "$NBOX" ]; do
  target=$(( k * (TOTAL - 1) / (NBOX - 1) ))
  [ "$target" -lt "$pick" ] && target="$pick"
  box="$(sed -n "$((target + 1))p" "$TMP/boxes.txt")"
  pick=$((target + 1))
  dir="$BASE/$box/halos/z0.500/halo_info"
  url="$dir/halo_info_000.asdf"
  listing="$(curl -fsS --retry 5 --max-time 60 --user-agent "$UA" "$dir/" || true)"
  files="$(printf '%s' "$listing" | grep -o 'href="[^"]*"' | sed 's/href="//; s/"$//' | grep -v '^\.\./$' | sort | tr '\n' ' ' || true)"
  if [ "$files" != "checksums.crc32 halo_info_000.asdf " ]; then
    echo "skip $box: halo_info files = '$files'"; continue
  fi
  crc="$(curl -fsS --retry 5 --max-time 60 --user-agent "$UA" "$dir/checksums.crc32" | awk '$3=="halo_info_000.asdf"{print $1}')"
  head="$(curl -fsSI --retry 5 --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="content-length"{print $2}')"
  lm="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="last-modified"{print $2}')"
  curl -fsS --retry 5 --max-time 120 --user-agent "$UA" -r "$((size - 8192))-$((size - 1))" -o "$TMP/tail.bin" "$url"
  idx_rel="$(python3 -I -c 'import sys; d=open(sys.argv[1],"rb").read(); print(d.rfind(b"#ASDF BLOCK INDEX"))' "$TMP/tail.bin")"
  if [ "$idx_rel" -lt 0 ]; then echo "skip $box: no block index in tail"; continue; fi
  idx_off=$((size - 8192 + idx_rel)); idx_bytes=$((size - idx_off))
  curl -fsS --retry 5 --max-time 120 --user-agent "$UA" -r "$idx_off-$((size - 1))" -o "$TMP/index.bin" "$url"
  first="$(python3 -I "$HELPER" index "$TMP/index.bin" | python3 -I -c 'import json,sys; print(json.load(sys.stdin)[0])')"
  curl -fsS --retry 5 --max-time 120 --user-agent "$UA" -r "0-$((first + 53))" -o "$TMP/tree.bin" "$url"
  head -c "$first" "$TMP/tree.bin" > "$TMP/tree_only.bin"
  info="$(python3 -I "$HELPER" header "$TMP/tree.bin")"
  read -r src nh mnp pm sim z <<<"$(printf '%s' "$info" | python3 -I -c '
import json,sys
d=json.load(sys.stdin); n=d["N"]; h=d["header"]
assert n["datatype"]=="uint32" and n["byteorder"]=="little" and len(n["shape"])==1, n
print(n["source"], n["shape"][0], h["MinL1HaloNP"], h["ParticleMassHMsun"], h["SimName"], h["Redshift"])')"
  if [ "$sim" != "$box" ] || [ "$z" != "0.5" ] || [ "$mnp" != "35" ]; then
    echo "skip $box: sim=$sim z=$z MinL1HaloNP=$mnp"; continue
  fi
  read -r boff bend <<<"$(python3 -I "$HELPER" index "$TMP/index.bin" | python3 -I -c 'import json,sys; o=json.load(sys.stdin); s=int(sys.argv[1]); print(o[s], o[s+1])' "$src")"
  curl -fsS --retry 5 --max-time 60 --user-agent "$UA" -r "$boff-$((boff + 53))" -o "$TMP/bh.bin" "$url"
  read -r comp alloc used dsize md5 <<<"$(python3 -I "$HELPER" blockhdr "$TMP/bh.bin" | python3 -I -c 'import json,sys; b=json.load(sys.stdin); print(b["compression"], b["allocated_size"], b["used_size"], b["data_size"], b["checksum"])')"
  if [ "$comp" != "blsc" ] || [ "$dsize" != "$((4 * nh))" ] || [ "$((bend - boff))" != "$((54 + alloc))" ]; then
    echo "skip $box: block comp=$comp data_size=$dsize n=$nh span=$((bend - boff)) alloc=$alloc"; continue
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$box" "$url" "$size" "$lm" "$crc" "$first" "$(sha256sum "$TMP/tree_only.bin" | cut -d' ' -f1)" \
    "$idx_off" "$idx_bytes" "$(sha256sum "$TMP/index.bin" | cut -d' ' -f1)" \
    "$src" "$nh" "$boff" "$((bend - boff))" "$used" "$dsize" "$md5" "$mnp" "$pm" >> "$OUT.tmp"
  echo "ok $box n_halos=$nh block=$boff+$((bend - boff)) md5=$md5"
  k=$((k + 1))
done
mv "$OUT.tmp" "$OUT"
echo "wrote $OUT"
