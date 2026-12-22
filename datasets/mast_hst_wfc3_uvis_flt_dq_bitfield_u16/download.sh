#!/usr/bin/env bash
# Range-read, from the anonymous MAST public bucket (stpubdata, version-pinned objects), only the
# bytes needed to decode the two DQ extensions of the pinned HST WFC3/UVIS *_flt.fits files listed
# in sources.tsv, and best-effort the MAST data-use policy page as rights evidence.
#
# Per file six byte ranges are fetched (offsets pinned in sources.tsv by discover.sh, re-derived
# here by an HDU walk over the cards before the pieces are accepted):
#   a.bin   = [0, sci1_data_offset)                        PRIMARY header + SCI,1 header
#   b.bin   = ERR,1 header                                 (proves the DQ,1 offset)
#   dq1.bin = [dq1_header_offset, dq1_data_offset + 16,801,792)   DQ,1 header + data (EXT 3, CCDCHIP 2)
#   d.bin   = SCI,2 header, e.bin = ERR,2 header           (prove the DQ,2 offset)
#   dq2.bin = [dq2_header_offset, dq2_data_offset + 16,801,792)   DQ,2 header + data (EXT 6, CCDCHIP 1)
# DQ pieces are fetched in 4 MiB sub-ranges appended to a .part file (resumable at sub-range
# granularity). Every response must be HTTP 206 with the exact Content-Range, the pinned ETag and
# the pinned x-amz-version-id; --max-filesize forbids any whole-file fallback (~168 MB per file).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_hst_wfc3_uvis_flt_dq_bitfield_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PIECE_ROOT="$DOWNLOAD_DIR/pieces"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_FILES=24
CHUNK=4194304
EVIDENCE_URL="https://archive.stsci.edu/publishing/data-use"
UA="openzl-public-datasets-hst-wfc3-uvis-flt-dq/1.0"

mkdir -p "$PIECE_ROOT" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# Rights evidence (best effort: a transport failure warns, a changed page is fatal).
evidence="$DOWNLOAD_DIR/evidence/mast_data_use.html"
if curl --fail --silent --show-error --location --retry 3 --retry-delay 3 \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$evidence.part" "$EVIDENCE_URL"; then
  mv "$evidence.part" "$evidence"
  python3 -I "$CHECK" evidence "$evidence"
else
  rm -f "$evidence.part"
  echo "WARNING evidence_unavailable url=$EVIDENCE_URL (transport failure); rights rest on the README citation"
fi

# Liveness: one-byte range GET on the first pinned (version-specific) object.
first_url="$(awk -F'\t' 'NR==1 {for (i = 1; i <= NF; i++) c[$i] = i; next} NR==2 {print $c["url"]}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# get_range <filename> <url> <start> <end> <out>: one validated 206 range response into <out>.
get_range() {
  local filename="$1" url="$2" start="$3" end="$4" out="$5" try
  local want=$((end - start + 1))
  for try in 1 2 3 4 5; do
    rm -f "$out.hdr" "$out.body"
    if curl --fail --silent --show-error --location \
      --retry 8 --retry-delay 10 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((want + 65536)) \
      --range "$start-$end" --user-agent "$UA" \
      --dump-header "$out.hdr" --output "$out.body" "$url" </dev/null \
      && python3 -I "$CHECK" response "$out.hdr" "$out.body" "$SOURCES" "$filename" "$start" "$end"; then
      mv "$out.body" "$out"
      rm -f "$out.hdr"
      return 0
    fi
    echo "retrying range $start-$end of $filename (attempt $try)"
    sleep $((try * 10))
  done
  rm -f "$out.hdr" "$out.body"
  echo "FATAL range $start-$end of $filename failed" >&2
  return 1
}

# get_piece <filename> <url> <start> <length> <out>: chunked, resumable fetch of one byte range.
get_piece() {
  local filename="$1" url="$2" start="$3" total="$4" out="$5" have s e
  [[ -s "$out" ]] && return 0
  have=0
  [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
  if (( have % CHUNK != 0 || have > total )); then
    rm -f "$out.part"
    have=0
  fi
  while (( have < total )); do
    s=$((start + have))
    e=$((s + CHUNK - 1))
    (( e > start + total - 1 )) && e=$((start + total - 1))
    get_range "$filename" "$url" "$s" "$e" "$out.chunk"
    cat "$out.chunk" >> "$out.part"
    rm -f "$out.chunk"
    have="$(stat -c %s "$out.part")"
  done
  mv "$out.part" "$out"
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tversion_id\tetag\tsize_bytes\tcal_ver\tpiece_bytes\tdq1_sha256\tdq2_sha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r filename url version etag size calver; do
  dir="$PIECE_ROOT/${filename%.fits}"
  shas=""
  if [[ -s "$dir/dq2.bin" ]]; then
    if shas="$(python3 -I "$CHECK" file "$dir" "$SOURCES" "$filename" </dev/null)"; then
      echo "cached file=$filename dq_sha256=$shas"
    else
      echo "invalid cached pieces for $filename; refetching"
      rm -rf "$dir"
      shas=""
    fi
  fi
  if [[ -z "$shas" ]]; then
    mkdir -p "$dir"
    while IFS=' ' read -r name start length; do
      get_piece "$filename" "$url" "$start" "$length" "$dir/$name.bin"
    done < <(python3 -I -c '
import sys; sys.path.insert(0, sys.argv[1])
import hst_dq as hd
src = [r for r in hd.read_sources(__import__("pathlib").Path(sys.argv[2])) if r["filename"] == sys.argv[3]][0]
for name, start, length in hd.piece_plan(src):
    print(name, start, length)' "$RECIPE_DIR/scripts" "$SOURCES" "$filename")
    if ! shas="$(python3 -I "$CHECK" file "$dir" "$SOURCES" "$filename" </dev/null)"; then
      echo "FATAL semantic validation failed for $filename" >&2
      rm -rf "$dir"
      exit 1
    fi
    fetched=$((fetched + 1))
    echo "fetched file=$filename dq_sha256=$shas"
  fi
  pbytes="$(cat "$dir"/*.bin | wc -c)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$filename" "$version" "$etag" "$size" "$calver" "$pbytes" \
    "${shas%% *}" "${shas##* }" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + pbytes))
done < <(awk -F'\t' 'NR == 1 {for (i = 1; i <= NF; i++) c[$i] = i; next}
  {print $c["filename"] "|" $c["url"] "|" $c["version_id"] "|" $c["etag"] "|" $c["size_bytes"] "|" $c["cal_ver"]}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_FILES" ]]; then
  echo "FATAL unexpected selection count files=$count (expected $EXPECTED_FILES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
