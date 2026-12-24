#!/usr/bin/env bash
# Fetch the 31 pinned public-domain R2R raw Sea-Bird SBE 911plus CTD BagIt
# bags (sources.tsv; disjoint from the fluorometer recipe's bags) and
# validate them: license gate on bag-info.txt before each fetch (retried when
# Globus answers with a non-gzip staging/HTML body), exact Content-Length,
# then pinned tagmanifest md5, every tag file and payload member md5 (BagIt
# manifests), Payload-Oxum and SBE 9 .hex presence.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_sbe911plus_ctd_sbe3_temperature_frequency_x256_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BAG_DIR="$DOWNLOAD_DIR/bags"
HEAD_DIR="$DOWNLOAD_DIR/heads"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-r2r-ctd-download/1.0"
EXPECTED_BAGS=31
EXPECTED_BYTES=1302212482

mkdir -p "$BAG_DIR" "$HEAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

head_gate() {
  # $1 cruise $2 fileset $3 url $4 tagmanifest md5
  local head_file="$HEAD_DIR/$2.head.gz" attempt
  for attempt in 1 2 3 4 5; do
    rm -f "$head_file"
    if curl --fail --silent --show-error --location --max-time 120 \
         --retry 5 --retry-delay 5 --retry-all-errors \
         --user-agent "$UA" --range 0-65535 --output "$head_file" "$3" \
       && python3 -I "$RECIPE_DIR/scripts/download_check.py" head \
         --head "$head_file" --cruise "$1" --fileset "$2" --tagmanifest-md5 "$4"; then
      return 0
    fi
    # A non-gzip body is Globus staging; a license/md5 mismatch fails the same
    # way every time, so the retries only cost a few small requests.
    echo "head attempt $attempt failed bag=$1/$2; retrying in $((attempt * 30)) s"
    sleep $((attempt * 30))
  done
  echo "head gate failed bag=$1/$2" >&2
  return 1
}

bag_count=0
bag_bytes=0
while IFS=$'\t' read -r cruise fileset _vessel _depart service_url _resolved tar_bytes _oxum tagman_md5 _license; do
  [[ "$cruise" != "cruise_id" ]] || continue
  target="$BAG_DIR/${cruise}_${fileset}_ctd.tar.gz"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$tar_bytes" ]]; then
    echo "cache_hit bag=$cruise/$fileset bytes=$tar_bytes"
  else
    # License/identity gate before the full fetch: bag-info.txt and the BagIt
    # tag files are the first tar members, so a 64 KB range GET reads them.
    head_gate "$cruise" "$fileset" "$service_url" "$tagman_md5"
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$tar_bytes" ]]; then
      echo "oversized partial removed bag=$cruise/$fileset"
      rm -f "$part"
    fi
    if [[ -f "$part" && "$(stat -c %s "$part")" == "$tar_bytes" ]]; then
      echo "complete partial bag=$cruise/$fileset"
    else
      echo "fetch bag=$cruise/$fileset bytes=$tar_bytes url=$service_url"
      curl --fail --silent --show-error --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$service_url"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$tar_bytes" ]]; then
      echo "size mismatch bag=$cruise/$fileset expected=$tar_bytes actual=$actual" >&2
      exit 1
    fi
    if [[ "$(head -c 2 "$part" | od -An -tx1 | tr -d ' \n')" != "1f8b" ]]; then
      echo "not a gzip body bag=$cruise/$fileset; removing" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
  fi
  bag_count=$((bag_count + 1))
  bag_bytes=$((bag_bytes + tar_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$bag_count" == "$EXPECTED_BAGS" ]] || { echo "unexpected bag count $bag_count" >&2; exit 1; }
[[ "$bag_bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected bag bytes $bag_bytes" >&2; exit 1; }

# Full semantic validation: stream every bag (no extraction): gzip + tar
# integrity, BagIt md5 manifests, Payload-Oxum, SBE 9 .hex presence.
python3 -I "$RECIPE_DIR/scripts/download_check.py" bags \
  --bag-dir "$BAG_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --report "$DOWNLOAD_DIR/validation.tsv" --jobs 4

echo "[$(date -Is)] download done dataset=$DATASET_ID bags=$bag_count bytes=$bag_bytes"
