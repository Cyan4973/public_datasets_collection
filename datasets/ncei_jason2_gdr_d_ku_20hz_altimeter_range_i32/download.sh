#!/usr/bin/env bash
# Fetch, for each of the 762 pinned Jason-2 GDR-D pass files in sources.tsv
# (NOAA NCEI, anonymous HTTPS, Apache static files with Range support), only
#   (a) the netCDF-3 header, and
#   (b) the contiguous big-endian int32 block of variable range_20hz_ku,
# using HTTP range requests.  Whole files (~6.4 MB each) are never fetched.
#
# Per file:
#   1. Range GET bytes 0..131071 (falls back to 0..1048575, then 0..4194303,
#      if the header is longer).  The response must be HTTP 206 and its
#      Content-Range total must equal the pinned file size.  A Last-Modified
#      or ETag differing from the pin is reported (content checks stay
#      authoritative).
#   2. scripts/jason2_range.py check-header parses the header (pure-stdlib
#      netCDF-3 parser), requires magic CDF\x01/\x02, the pinned global
#      attributes (OSTM/Jason-2, Poseidon-3, "GDR - Standard dataset", CNES,
#      cycle/pass numbers), range_20hz_ku as non-record int (time, meas_ind=20)
#      with the pinned attributes and vsize = time*20*4, and stores exactly the
#      header bytes as hdr/<stem>.hdr.  begin and vsize are taken from each
#      file's own header, never hard-coded.
#   3. Range GET exactly [begin, begin+vsize): HTTP 206 and exactly vsize bytes.
#   4. check-range decodes the block and rejects implausible values; SHA-256
#      of header and block must match the pins in sources.tsv when pinned.
#   Observed digests and per-pass fill fractions go to observed.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ncei_jason2_gdr_d_ku_20hz_altimeter_range_i32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://www.ncei.noaa.gov/data/oceans/jason2/gdr_d/gdr"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/jason2_range.py"
MAX_TRIES=6
UA="openzl-public-datasets-jason2/1.0"
CURL_OPTS=(-fsS -L --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
           --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$DL/hdr" "$DL/ku20" "$DL/tmp" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

OBS="$DL/observed.tsv"
printf 'filename\tsha256_header\tsha256_range\tn_time\tfill_fraction\tdecision\treferences\n' > "$OBS.tmp"

# record "<present|fetched>" "<check-range line>" "<pinned hdr sha>" "<pinned range sha>"
record_ok() {
  local line="$2" sh sr
  sh="$(echo "$line" | sed -n 's/.*sha256_header=\([0-9a-f]\{64\}\).*/\1/p')"
  sr="$(echo "$line" | sed -n 's/.*sha256_range=\([0-9a-f]\{64\}\).*/\1/p')"
  if [ "$3" != "-" ] && [ "$sh" != "$3" ]; then echo "pin mismatch (header sha256)"; return 1; fi
  if [ "$4" != "-" ] && [ "$sr" != "$4" ]; then echo "pin mismatch (range sha256)"; return 1; fi
  echo "$1 $line"
  echo "$line" | awk -v OFS='\t' '{
      n=$2; nt=""; ff=""; ref="";
      for(i=3;i<=NF;i++){ split($i,kv,"="); if(kv[1]=="n_time")nt=kv[2]; else if(kv[1]=="fill_fraction")ff=kv[2]; else if(kv[1]=="references")ref=substr($i,12) }
      print n, "'"$sh"'", "'"$sr"'", nt, ff, $(NF-1), ref }' >> "$OBS.tmp"
}

http_total() {  # parse Content-Range total from a dumped header file (last response)
  tr -d '\r' < "$1" | awk 'tolower($1)=="content-range:"{v=$3} END{sub(/.*\//,"",v); print v}'
}
http_field() {
  tr -d '\r' < "$1" | awk -v k="$2" 'tolower($1)==k{ $1=""; v=substr($0,2) } END{print v}'
}

n_present=0; n_fetched=0
while IFS=$'\t' read -r cycle pass name size etag lm pin_h pin_r; do
  s="${name%.nc}"
  hdr="$DL/hdr/$s.hdr"
  dat="$DL/ku20/$s.range_20hz_ku.be"
  url="$BASE/cycle$cycle/$name"
  if [ -f "$hdr" ] && [ -f "$dat" ]; then
    if line="$(python3 -I "$PY" check-range --hdr "$hdr" --data "$dat" --name "$name" --cycle "$cycle" --pass "$pass")" \
       && record_ok present "$line" "$pin_h" "$pin_r"; then
      n_present=$((n_present + 1)); continue
    fi
    echo "discarding invalid local copy of $name"
    rm -f "$hdr" "$dat"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    [ "$try" -gt 1 ] && sleep $((try * 10))
    meta=""
    for plen in 131072 1048576 4194304; do
      rm -f "$DL/tmp/prefix.bin" "$DL/tmp/prefix.h"
      code="$(curl "${CURL_OPTS[@]}" -r "0-$((plen - 1))" -D "$DL/tmp/prefix.h" -o "$DL/tmp/prefix.bin" -w '%{http_code}' "$url")" \
        || { echo "header GET failed for $name (try $try)"; meta="retry"; break; }
      if [ "$code" != "206" ]; then echo "header GET for $name returned HTTP $code, expected 206"; meta="retry"; break; fi
      total="$(http_total "$DL/tmp/prefix.h")"
      if [ "$total" != "$size" ]; then
        echo "FATAL: $name upstream size $total != pinned $size (object changed upstream)" >&2; exit 1
      fi
      rlm="$(http_field "$DL/tmp/prefix.h" last-modified:)"
      retag="$(http_field "$DL/tmp/prefix.h" etag: | tr -d '"')"
      [ "$rlm" = "$lm" ] || echo "WARNING: $name Last-Modified '$rlm' != pinned '$lm'"
      [ "$retag" = "$etag" ] || echo "WARNING: $name ETag '$retag' != pinned '$etag'"
      want=$(( plen < size ? plen : size ))
      if [ "$(stat -c %s "$DL/tmp/prefix.bin")" != "$want" ]; then echo "short header read for $name"; meta="retry"; break; fi
      set +e
      meta="$(python3 -I "$PY" check-header --prefix "$DL/tmp/prefix.bin" --name "$name" --cycle "$cycle" --pass "$pass" --out-hdr "$DL/tmp/hdr.bin")"
      rc=$?
      set -e
      if [ "$rc" = "3" ]; then meta=""; echo "header of $name longer than $plen bytes; refetching"; continue; fi
      if [ "$rc" != "0" ]; then echo "FATAL: header validation failed for $name" >&2; exit 1; fi
      break
    done
    if [ -z "$meta" ]; then echo "FATAL: could not read a complete header for $name" >&2; exit 1; fi
    [ "$meta" = "retry" ] && continue
    read -r begin vsize _hlen _ntime <<< "$meta"
    rm -f "$DL/tmp/data.part"
    code="$(curl "${CURL_OPTS[@]}" -r "$begin-$((begin + vsize - 1))" -o "$DL/tmp/data.part" -w '%{http_code}' "$url")" \
      || { echo "range GET failed for $name (try $try)"; continue; }
    if [ "$code" != "206" ]; then echo "range GET for $name returned HTTP $code"; continue; fi
    if [ "$(stat -c %s "$DL/tmp/data.part")" != "$vsize" ]; then echo "range block of $name has wrong length"; continue; fi
    if line="$(python3 -I "$PY" check-range --hdr "$DL/tmp/hdr.bin" --data "$DL/tmp/data.part" --name "$name" --cycle "$cycle" --pass "$pass")"; then
      if record_ok fetched "$line" "$pin_h" "$pin_r"; then
        mv "$DL/tmp/hdr.bin" "$hdr"
        mv "$DL/tmp/data.part" "$dat"
        ok=1; n_fetched=$((n_fetched + 1)); break
      fi
    fi
    echo "content validation failed for $name (try $try); refetching"
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid header+range for $name after $MAX_TRIES tries" >&2
    exit 1
  fi
done < <(tail -n +2 "$SOURCES")

mv "$OBS.tmp" "$OBS"
rm -rf "$DL/tmp"
expected="$(tail -n +2 "$SOURCES" | grep -c .)"
nh="$(find "$DL/hdr" -maxdepth 1 -name '*.hdr' | wc -l)"
nd="$(find "$DL/ku20" -maxdepth 1 -name '*.be' | wc -l)"
if [ "$nh" != "$expected" ] || [ "$nd" != "$expected" ]; then
  echo "FATAL: expected $expected header and range files, found $nh / $nd" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$expected present=$n_present fetched=$n_fetched bytes=$(du -sb "$DL" | cut -f1)"
