#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (not part of the
# download/build path; re-run only to re-derive the pinned selection).
#
# 1. Anonymous S3 ListObjectsV2 of s3://capella-open-data/data/ (paginated).
# 2. Keep keys matching CAPELLA_Cnn_SM_SLC_VV_*.tif (Stripmap, VV, SLC).
# 3. For each, fetch the 8-byte TIFF header, then only the IFD region:
#    offset..EOF when the IFD sits at the file tail (<= 4 MB), or bytes
#    0..1048575 when the IFD follows the header.  No pixel data is requested
#    beyond that first MiB.
# 4. scripts/discover.py parses every IFD + Capella JSON and writes
#    discovery_probes.tsv (all candidates and why excluded) and sources.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/capella_sm_vv_slc_cint16_real_component_i16/discover}"
BASE="https://capella-open-data.s3.amazonaws.com"
mkdir -p "$WORK/list" "$WORK/probe"

tok=""; i=0
while :; do
  i=$((i + 1))
  if [[ -z "$tok" ]]; then
    curl -fsS --max-time 120 -G "$BASE/" --data-urlencode "list-type=2" --data-urlencode "prefix=data/" -o "$WORK/list/page_$i.xml"
  else
    curl -fsS --max-time 120 -G "$BASE/" --data-urlencode "list-type=2" --data-urlencode "prefix=data/" \
      --data-urlencode "continuation-token=$tok" -o "$WORK/list/page_$i.xml"
  fi
  tok="$(grep -o '<NextContinuationToken>[^<]*' "$WORK/list/page_$i.xml" | sed 's/<NextContinuationToken>//' || true)"
  [[ -z "$tok" ]] && break
done
echo "listing pages: $i"

python3 -I "$RECIPE_DIR/scripts/discover.py" list --list-dir "$WORK/list" > "$WORK/candidates.tsv"
echo "SM VV SLC tif candidates: $(wc -l < "$WORK/candidates.tsv")"

while IFS=$'\t' read -r key lastmod etag size; do
  name="$(basename "$key" .tif)"
  hdr="$WORK/probe/$name.hdr"; ifd="$WORK/probe/$name.ifd"
  [[ -s "$ifd" ]] && continue
  curl -fsS --max-time 60 -r 0-7 -o "$hdr" "$BASE/$key"
  off="$(python3 -I -c 'import struct,sys; d=open(sys.argv[1],"rb").read(); assert d[:4]==b"II*\0"; print(struct.unpack("<I",d[4:8])[0])' "$hdr")"
  if (( off == 8 )); then
    curl -fsS --max-time 120 -r 0-1048575 -o "$ifd.part" "$BASE/$key"
    echo 0 > "$WORK/probe/$name.base"
  elif (( size - off <= 4194304 )); then
    curl -fsS --max-time 120 -r "$off-" -o "$ifd.part" "$BASE/$key"
    echo "$off" > "$WORK/probe/$name.base"
  else
    echo "skip $name: IFD offset $off neither at head nor within 4 MB of EOF" >&2
    continue
  fi
  mv "$ifd.part" "$ifd"
done < "$WORK/candidates.tsv"

python3 -I "$RECIPE_DIR/scripts/discover.py" select --candidates "$WORK/candidates.tsv" --probe-dir "$WORK/probe" \
  --probes-out "$RECIPE_DIR/discovery_probes.tsv" --sources-out "$RECIPE_DIR/sources.tsv"
