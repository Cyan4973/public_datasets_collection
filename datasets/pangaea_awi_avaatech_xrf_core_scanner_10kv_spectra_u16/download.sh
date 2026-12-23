#!/usr/bin/env bash
# Fetch, for every core pinned in cores.tsv, only what the build needs from
# the PANGAEA "X-ray fluorescence on sediment core <core> (raw data from
# XRF-core scanner)" ZIP archive (Kuhn, G 2015, AWI Avaatech XRF core scanner):
#
#   PANGAEA.<id>/jsonld.json  dataset JSON-LD (license / access re-check)
#   PANGAEA.<id>/cd.bin       the ZIP central directory (byte range, sha256-pinned)
#   PANGAEA.<id>/span.bin     the contiguous byte range holding the selected
#                             12 s / 10 kV / 1200 uA / F1 run folder
#
# The 30 kV and 50 kV runs and everything else in the ZIP are never fetched.
# * Byte ranges come from hs.pangaea.de (the JSON-LD contentUrl that
#   doi.pangaea.de/...?format=textfile redirects to). Each range is fetched
#   resumably: a partial span.part is continued from its current length.
# * hs.pangaea.de answers 503 ("loading from tape ...") for archived ZIPs until
#   the file is staged (about a minute or more) and also 503 under bursts:
#   503/429/transport errors are retried with a 60 s+ wait (up to 45 tries).
# * Semantic validation (scripts/xrfzip.py): JSON-LD identifier, license
#   CC BY 3.0 and conditionsOfAccess=unrestricted; contentUrl and ZIP size
#   (Content-Range total) equal the pinned values; central directory sha256
#   equals the pinned digest; every ZIP member inside the span has a valid
#   local header matching the central directory, method 0/8, and its CRC32
#   verifies after inflation; the run's .spe count equals the pinned count and
#   every spectrum parses as 2048 non-negative integer channels (counts
#   > 65535 are logged; the build then drops that core whole).
# * Accepted files are recorded with size and sha256 in downloads/<id>/sha256.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_awi_avaatech_xrf_core_scanner_10kv_spectra_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINNED="$RECIPE_DIR/cores.tsv"
CHECK="$RECIPE_DIR/scripts/xrfzip.py"
UA="openzl-public-datasets-acquisition/1.0"
EXPECTED_CORES="$(awk -F'\t' 'NR > 1' "$PINNED" | wc -l)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$CHECK" selftest
PIN_EXPECT="$(python3 -I -c 'import sys,tomllib;print(tomllib.load(open(sys.argv[1],"rb"))["resources"][0]["core_count"])' "$RECIPE_DIR/manifest.toml")"
if [ "$EXPECTED_CORES" != "$PIN_EXPECT" ]; then
  echo "FATAL: cores.tsv lists $EXPECTED_CORES cores, manifest pins $PIN_EXPECT" >&2
  exit 1
fi

# Only pinned cores may live in the download directory.
shopt -s nullglob
for d in "$DOWNLOAD_DIR"/PANGAEA.*; do
  pid="${d##*/PANGAEA.}"
  if ! awk -F'\t' -v p="$pid" 'NR > 1 && $1 == p { f = 1 } END { exit !f }' "$PINNED"; then
    echo "removing unpinned $(basename "$d")"
    rm -rf "$d"
  fi
done
shopt -u nullglob

# wait_retry ATTEMPT CODE HDRFILE: sleep before the next try, or give up.
wait_retry() {
  local attempt="$1" code="$2" hdr="$3" ra=""
  if [ "$attempt" -ge 45 ]; then
    echo "FATAL: giving up after $attempt attempts (last http=$code)" >&2
    exit 1
  fi
  if [ -f "$hdr" ]; then
    ra="$(grep -i '^retry-after:' "$hdr" 2>/dev/null | tail -n 1 | tr -dc '0-9' || true)"
  fi
  [ -n "$ra" ] || ra=$((attempt < 5 ? attempt * 20 : 60))
  [ "$ra" -ge 20 ] || ra=20
  [ "$ra" -le 300 ] || ra=300
  echo "  http=$code (attempt $attempt); waiting ${ra}s (503 = tape staging or burst limit)"
  sleep "$ra"
}

# fetch_small URL OUT: whole small GET (JSON-LD) with retries.
fetch_small() {
  local url="$1" out="$2" attempt=0 rc code
  while :; do
    rc=0
    code="$(curl --silent --show-error --location --connect-timeout 60 --max-time 300 \
      --user-agent "$UA" --dump-header "$out.hdr" --output "$out.part" \
      --write-out '%{http_code}' "$url")" || rc=$?
    if [ "$rc" = 0 ] && [ "$code" = 200 ]; then
      mv "$out.part" "$out"; rm -f "$out.hdr"; return 0
    fi
    attempt=$((attempt + 1))
    echo "GET $url failed: curl rc=$rc"
    wait_retry "$attempt" "$code" "$out.hdr"
  done
}

# fetch_range URL START END ZIPSIZE OUT: resumable byte-range GET into OUT.
# Appends only 206 bodies whose Content-Range starts at the resume offset and
# whose total equals the pinned ZIP size.
fetch_range() {
  local url="$1" start="$2" end="$3" zsize="$4" out="$5"
  local want=$((end - start + 1)) attempt=0 have rc code from cr
  while :; do
    have=0
    [ -f "$out" ] && have="$(stat -c %s "$out")"
    if [ "$have" -gt "$want" ]; then rm -f "$out"; have=0; fi
    [ "$have" -lt "$want" ] || return 0
    from=$((start + have))
    rc=0
    code="$(curl --silent --show-error --location --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --range "$from-$end" --dump-header "$out.hdr" --output "$out.chunk" \
      --write-out '%{http_code}' "$url")" || rc=$?
    cr="$(grep -i '^content-range:' "$out.hdr" 2>/dev/null | tail -n 1 | tr -d '\r' || true)"
    if [ "$code" = 206 ] && [ -n "$cr" ]; then
      case "$cr" in
        *" bytes $from-"*"/$zsize") ;;
        *) echo "FATAL: unexpected Content-Range '$cr' for $url (want $from-$end/$zsize)" >&2; exit 1 ;;
      esac
      cat "$out.chunk" >> "$out"
      rm -f "$out.chunk" "$out.hdr"
      if [ "$rc" != 0 ]; then
        attempt=$((attempt + 1))
        echo "  transfer interrupted (curl rc=$rc) after resuming at byte $from; continuing"
        sleep 10
      fi
      sleep 1
      continue
    fi
    rm -f "$out.chunk"
    attempt=$((attempt + 1))
    echo "GET $url range $from-$end failed: curl rc=$rc"
    wait_retry "$attempt" "$code" "$out.hdr"
  done
}

# Pre-staging pass: one 1-byte range request per pinned ZIP that is not yet
# complete locally, 2 s apart, so that hs.pangaea.de starts recalling archived
# ZIPs from tape in parallel instead of one at a time during the main loop.
# The response (206 or 503 'loading from tape') is only logged.
staged=0
while IFS=$'\t' read -r -u 3 pid core zip_url rest; do
  [ "$pid" = "pangaea_id" ] && continue
  [ -s "$DOWNLOAD_DIR/PANGAEA.$pid/span.bin" ] && continue
  code="$(curl --silent --location --connect-timeout 30 --max-time 60 --user-agent "$UA" \
    --range 0-0 --output /dev/null --write-out '%{http_code}' "$zip_url" || true)"
  echo "prestage PANGAEA.$pid: http=$code"
  [ "$code" = 206 ] || staged=$((staged + 1))
  sleep 2
done 3< "$PINNED"
echo "prestage: $staged ZIPs not immediately available (tape recall triggered)"

LEDGER_TMP="$DOWNLOAD_DIR/sha256.tsv.part"
printf 'pangaea_id\tfile\tsize_bytes\tsha256\n' > "$LEDGER_TMP"
n=0
fetched=0
cached=0
while IFS=$'\t' read -r -u 3 pid core zip_url zip_size last_mod cd_off cd_size cd_n cd_sha run_folder n_spec n_mem span_start span_end tube_ua; do
  [ "$pid" = "pangaea_id" ] && continue
  n=$((n + 1))
  dir="$DOWNLOAD_DIR/PANGAEA.$pid"
  mkdir -p "$dir"
  echo "[$n/$EXPECTED_CORES] PANGAEA.$pid $core: run '$run_folder' ($n_spec spectra), span $span_start-$span_end"

  fetch_small "https://doi.pangaea.de/10.1594/PANGAEA.$pid?format=metadata_jsonld" "$dir/jsonld.json"
  python3 -I "$CHECK" check-jsonld "$dir/jsonld.json" "$pid"
  got_url="$(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]))["distribution"];d=d[0] if isinstance(d,list) else d;print(d["contentUrl"])' "$dir/jsonld.json")"
  if [ "$got_url" != "$zip_url" ]; then
    echo "FATAL: PANGAEA.$pid contentUrl $got_url != pinned $zip_url" >&2
    exit 1
  fi
  sleep 1

  if [ -s "$dir/cd.bin" ] && python3 -I "$CHECK" check-cd "$dir/cd.bin" "$cd_n" "$cd_sha" >/dev/null 2>&1; then
    :
  else
    rm -f "$dir/cd.bin" "$dir/cd.part"
    fetch_range "$zip_url" "$cd_off" $((cd_off + cd_size - 1)) "$zip_size" "$dir/cd.part"
    python3 -I "$CHECK" check-cd "$dir/cd.part" "$cd_n" "$cd_sha"
    mv "$dir/cd.part" "$dir/cd.bin"
  fi

  if [ -s "$dir/span.bin" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
    && python3 -I "$CHECK" check-span "$dir/cd.bin" "$cd_n" "$dir/span.bin" "$span_start" "$span_end" "$run_folder" "$n_spec" >/dev/null 2>&1; then
    cached=$((cached + 1))
  else
    rm -f "$dir/span.bin"
    ok=0
    for attempt in 1 2 3; do
      fetch_range "$zip_url" "$span_start" "$span_end" "$zip_size" "$dir/span.part"
      if python3 -I "$CHECK" check-span "$dir/cd.bin" "$cd_n" "$dir/span.part" "$span_start" "$span_end" "$run_folder" "$n_spec"; then
        mv "$dir/span.part" "$dir/span.bin"
        ok=1
        break
      fi
      echo "PANGAEA.$pid span failed validation (attempt $attempt); refetching"
      rm -f "$dir/span.part"
      sleep 30
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: no valid span for PANGAEA.$pid ($core)" >&2
      exit 1
    fi
    fetched=$((fetched + 1))
  fi
  for f in jsonld.json cd.bin span.bin; do
    printf '%s\t%s\t%s\t%s\n' "$pid" "PANGAEA.$pid/$f" "$(stat -c %s "$dir/$f")" "$(sha256sum "$dir/$f" | cut -d' ' -f1)" >> "$LEDGER_TMP"
  done
  sleep 1
done 3< "$PINNED"

if [ "$n" != "$EXPECTED_CORES" ]; then
  echo "FATAL: processed $n cores, expected $EXPECTED_CORES" >&2
  exit 1
fi
mv "$LEDGER_TMP" "$DOWNLOAD_DIR/sha256.tsv"
echo "cores=$n fetched=$fetched cached=$cached"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
