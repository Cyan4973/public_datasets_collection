#!/usr/bin/env bash
# Download the dose_rate byte range of 29 pinned REACH L1C daily all-sensor
# CDF files (UDL_Source = PROVISIONAL, 2022-10-26 .. 2025-04-02) (NASA SPDF/CDAWeb holdings on the public HelioCloud S3 bucket),
# plus the DataCite license records. For each file only bytes
# [0, range_end) are fetched: every CDF header record up to and including the
# dose_rate variable, the Epoch / sensor_ids / dosimeter_flavors data, the
# complete dose_rate VVR and dose_rate's attribute entries. Requests carry
# If-Match on the pinned S3 ETag (the object must be the pinned version);
# every prefix is parsed and validated before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cdaweb_reach_iridium_dosimeter_dose_rate_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
SOURCES_SHA256="9df78f96a9ba0d48b116f492e38de600a4f858c9945c8e1670a41e7096f28eda"
USER_AGENT="openzl-public-datasets-reach/1.0"

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/cdf" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/reach.py")
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv does not match its pinned SHA-256"
python3 -I "$RECIPE_DIR/scripts/selftest.py" > "$LOG_DIR/selftest.download.log"
tail -1 "$LOG_DIR/selftest.download.log"

# 1. License evidence: DataCite records of the Zenodo REACH release named by
#    the files' Rules_of_use (record 6423507) and DOI (concept 5988170)
#    global attributes; both must carry rightsIdentifier cc-by-4.0.
for doi in 6423507 5988170; do
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
    --max-filesize 2000000 --user-agent "$USER_AGENT" \
    --output "$DOWNLOAD_DIR/license/datacite_zenodo.$doi.json" \
    "https://api.datacite.org/dois/10.5281/zenodo.$doi" < /dev/null
done
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/datacite_zenodo.6423507.json" \
  "$DOWNLOAD_DIR/license/datacite_zenodo.5988170.json"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f2)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Pinned prefixes, resumable by explicit byte ranges appended to a .part.
n=0
total=0
while IFS=$'\t' read -r date key size etag range_end nrec vvr sensors udl; do
  [ "$date" = "date" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/cdf/$(basename "$key").prefix"
  part="$out.part"
  chunk="$out.chunk"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$range_end" ]; then
    "${TOOL[@]}" validate "$out" "$date" "$key" "$size" "$etag" "$range_end" "$nrec" "$vvr" "$sensors" "$udl" < /dev/null \
      || die "$out: kept file no longer validates"
    total=$((total + range_end))
    echo "[$n] have $(basename "$out")"
    continue
  fi
  rm -f "$out" "$chunk"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$range_end" ]; then rm -f "$part"; fi
  touch "$part"
  attempt=0
  while [ "$(stat -c %s "$part")" -lt "$range_end" ]; do
    attempt=$((attempt + 1))
    [ "$attempt" -le 12 ] || die "$key: range download did not complete after 12 attempts"
    have="$(stat -c %s "$part")"
    rm -f "$chunk"
    code="$(curl --silent --show-error --location --range "$have-$((range_end - 1))" \
      --header "If-Match: \"$etag\"" --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$chunk" --write-out '%{http_code}' \
      "$BUCKET$key" < /dev/null || true)"
    if [ "$code" = "412" ]; then die "$key: S3 object no longer matches pinned ETag $etag"; fi
    if [ "$code" = "206" ] && [ -f "$chunk" ]; then
      got="$(stat -c %s "$chunk")"
      if [ "$got" -le "$((range_end - have))" ]; then
        cat "$chunk" >> "$part"
      else
        echo "[$n] oversized chunk ($got bytes) discarded"
      fi
    else
      echo "[$n] attempt $attempt: HTTP $code at offset $have; retrying"
      sleep 5
    fi
    rm -f "$chunk"
  done
  [ "$(stat -c %s "$part")" = "$range_end" ] || { rm -f "$part"; die "$key: prefix size mismatch"; }
  "${TOOL[@]}" validate "$part" "$date" "$key" "$size" "$etag" "$range_end" "$nrec" "$vvr" "$sensors" "$udl" < /dev/null \
    || { rm -f "$part"; die "$key: invalid prefix"; }
  mv "$part" "$out"
  total=$((total + range_end))
  echo "[$n] got $(basename "$out") ($range_end of $size bytes)"
done < "$RECIPE_DIR/sources.tsv"

[ "$n" = 29 ] || die "expected 29 pinned files, processed $n"

# 4. Remove prefixes of this recipe that are no longer pinned (e.g. the
#    QUICKLOOK-generation files of an earlier 40-file pin), so the download
#    directory holds exactly the declared resources.
for f in "$DOWNLOAD_DIR"/cdf/reach_all_l1c_prelim_*.cdf.prefix*; do
  [ -e "$f" ] || continue
  b="$(basename "$f")"
  b="${b%.part}"
  b="${b%.chunk}"
  if ! cut -f2 "$RECIPE_DIR/sources.tsv" | sed 's#.*/##; s#$#.prefix#' | grep -qxF "$b"; then
    echo "removing unpinned $(basename "$f")"
    rm -f "$f"
  fi
done
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n prefix_bytes=$total dir_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
