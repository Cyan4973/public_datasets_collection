#!/usr/bin/env bash
# Fetch only the graph/HCLr.fst member (plus the small README member, when the
# zip has one) of every pinned Vosk model zip, by HTTP byte range.
#
# Per model:
#   1. range-GET the last 256 KiB of the zip, require 206 with the pinned total
#      size, parse the central directory and require the HCLr entry (local
#      header offset, compressed size, uncompressed size, CRC32) to equal the
#      pinned values in sources.tsv;
#   2. range-GET the local header and re-read its own name/extra lengths (the
#      local extra field can differ from the central directory's);
#   3. resumable range-GET of exactly the compressed member bytes into a .part
#      file (manual resume: every retry asks for the remaining range and must be
#      answered 206 with the expected Content-Range start);
#   4. raw-inflate (zlib wbits=-15) and require CRC32 and uncompressed size to
#      match; only then rename to <model>.HCLr.fst.deflate.
# The models page is fetched once and every pinned model must still be listed
# with the same zip URL and an Apache 2.0 / MIT licence cell.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="alphacephei_vosk_kaldi_hclr_fst_arc_nextstate_u32"
MODELS_URL="https://alphacephei.com/vosk/models"
SOURCES="$RECIPE_DIR/sources.tsv"
ZIPTOOL="$RECIPE_DIR/scripts/vosk_zip.py"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-vosk-hclr/1.0"
TAIL_BYTES=262144

mkdir -p "$DL/tails" "$DL/members" "$DL/readme" "$DL/tmp" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# ---------------------------------------------------------------- licence page
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --user-agent "$UA" --output "$DL/models.html.part" "$MODELS_URL"
mv "$DL/models.html.part" "$DL/models.html"
python3 -I "$ZIPTOOL" models-page "$DL/models.html" > "$DL/models_page_rows.tsv"
python3 -I - "$SOURCES" "$DL/models_page_rows.tsv" <<'PY'
import sys
allowed = {"Apache 2.0", "MIT", "MIT license"}
page = {}
for line in open(sys.argv[2], encoding="utf-8"):
    name, lic, url = line.rstrip("\n").split("\t")
    page[name] = (lic, url)
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1], encoding="utf-8")][1:]
for r in rows:
    name, lic, url = r[0], r[1], r[2]
    if name not in page:
        raise SystemExit(f"FATAL: {name} no longer listed on the models page")
    plic, purl = page[name]
    if purl != url:
        raise SystemExit(f"FATAL: {name} url changed {purl} != {url}")
    if plic != lic or plic not in allowed:
        raise SystemExit(f"FATAL: {name} licence cell {plic!r} (pinned {lic!r}) not permissive/pinned")
print(f"licence_check_ok models={len(rows)}")
PY

# ---------------------------------------------------------------- helpers
# range_fetch URL START END OUT : resumable exact byte-range fetch into OUT
range_fetch() {
  local url="$1" start="$2" end="$3" out="$4"
  local want=$((end - start + 1))
  local part="$out.part" chunk="$out.chunk" hdr="$out.hdr"
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$want" ]; then
    return 0
  fi
  touch "$part"
  local attempt=0
  while :; do
    local have
    have="$(stat -c %s "$part")"
    if [ "$have" = "$want" ]; then break; fi
    if [ "$have" -gt "$want" ]; then
      echo "FATAL: $part larger than requested range ($have > $want)" >&2
      rm -f "$part"; exit 1
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then
      echo "FATAL: giving up on $url range $start-$end after $attempt attempts" >&2
      exit 1
    fi
    rm -f "$chunk" "$hdr"
    local rs=$((start + have))
    set +e
    curl --fail --silent --show-error --location \
      --range "$rs-$end" --speed-limit 1024 --speed-time 120 \
      --connect-timeout 60 --user-agent "$UA" \
      --dump-header "$hdr" --output "$chunk" "$url"
    local rc=$?
    set -e
    if [ -s "$chunk" ]; then
      # Only accept bytes from a 206 whose Content-Range starts where we asked.
      local status crs
      status="$(tr -d '\r' < "$hdr" | awk '/^HTTP\//{s=$2} END{print s}')"
      crs="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{v=$3} END{print v}' | sed -E 's/^([0-9]+)-.*/\1/')"
      if [ "$status" != "206" ] || [ "$crs" != "$rs" ]; then
        echo "FATAL: server did not honour range $rs-$end for $url (status=$status content-range-start=$crs)" >&2
        rm -f "$chunk"; exit 1
      fi
      cat "$chunk" >> "$part"
    fi
    rm -f "$chunk"
    if [ "$rc" != 0 ]; then
      echo "warn: curl rc=$rc for $url range $rs-$end; retrying in 5 s" >&2
      sleep 5
    fi
  done
  rm -f "$hdr"
  mv "$part" "$out"
}

# fetch_member URL ZIP_BYTES MODEL KIND MEMBER LH_OFFSET CSIZE USIZE CRC METHOD CD_EXTRA OUTDIR
fetch_member() {
  local url="$1" zip_bytes="$2" model="$3" kind="$4" member="$5" off="$6" csize="$7" usize="$8" crc="$9" method="${10}" cdx="${11}" outdir="${12}"
  local final="$outdir/$model.$kind.deflate"
  [ "$method" = 0 ] && final="$outdir/$model.$kind.stored"
  local ok="$final.ok"
  if [ -s "$final" ] && [ -s "$ok" ] && [ "$(cat "$ok")" = "$crc $usize" ]; then
    echo "cache_hit $model $kind"
    return 0
  fi
  rm -f "$ok"
  local lh="$DL/tmp/$model.$kind.lh"
  local namelen=${#member}
  rm -f "$lh"
  local lh_end=$((off + 30 + namelen + cdx + 1023))
  [ "$lh_end" -ge "$zip_bytes" ] && lh_end=$((zip_bytes - 1))
  range_fetch "$url" "$off" "$lh_end" "$lh"
  local ds
  ds="$(python3 -I "$ZIPTOOL" local-header "$lh" "$member" "$off" "$method")"
  rm -f "$lh"
  range_fetch "$url" "$ds" $((ds + csize - 1)) "$final"
  if [ "$method" = 8 ]; then
    python3 -I "$ZIPTOOL" inflate-check "$final" "$crc" "$usize" >/dev/null || {
      echo "FATAL: $final failed inflate/CRC/size validation; removed" >&2
      rm -f "$final"; exit 1; }
  else
    python3 -I - "$final" "$crc" "$usize" <<'PY' || { rm -f "$final"; exit 1; }
import sys, zlib
b = open(sys.argv[1], "rb").read()
if len(b) != int(sys.argv[3]) or zlib.crc32(b) != int(sys.argv[2]):
    raise SystemExit(f"FATAL: stored member {sys.argv[1]} size/CRC mismatch")
PY
  fi
  printf '%s %s\n' "$crc" "$usize" > "$ok"
  echo "member_ok $model $kind bytes=$csize inflated=$usize crc32=$crc"
}

# ---------------------------------------------------------------- per model
n=0
while IFS=$'\t' read -r model lic url zip_bytes hm hoff hcs hus hcrc hcdx rdm roff rcs rus rcrc rmeth fns fna; do
  [ "$model" = "model" ] && continue
  n=$((n + 1))
  echo "[$(date -Is)] model $n $model licence=\"$lic\" zip_bytes=$zip_bytes hclr_csize=$hcs"
  tail="$DL/tails/$model.tail"
  if [ ! -s "$tail" ] || [ "$(stat -c %s "$tail")" != "$TAIL_BYTES" ]; then
    rm -f "$tail"
    range_fetch "$url" $((zip_bytes - TAIL_BYTES)) $((zip_bytes - 1)) "$tail"
  fi
  python3 -I "$ZIPTOOL" check-entry "$tail" "$zip_bytes" "$hm" "$hoff" "$hcs" "$hus" "$hcrc" >/dev/null
  fetch_member "$url" "$zip_bytes" "$model" HCLr.fst "$hm" "$hoff" "$hcs" "$hus" "$hcrc" 8 "$hcdx" "$DL/members"
  if [ "$rdm" != "-" ]; then
    python3 -I "$ZIPTOOL" check-entry "$tail" "$zip_bytes" "$rdm" "$roff" "$rcs" "$rus" "$rcrc" >/dev/null
    fetch_member "$url" "$zip_bytes" "$model" README "$rdm" "$roff" "$rcs" "$rus" "$rcrc" "$rmeth" 64 "$DL/readme"
  fi
done < "$SOURCES"

rmdir "$DL/tmp" 2>/dev/null || true
echo "models_done=$n"
du -sb "$DL" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
