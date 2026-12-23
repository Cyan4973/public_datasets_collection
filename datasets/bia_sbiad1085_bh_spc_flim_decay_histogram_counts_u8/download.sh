#!/usr/bin/env bash
# Download the pinned S-BIAD1085 resources: study JSON (license), the
# submission file list, and for each selected raw .sdt file exactly the prefix
# [0, block0_end) = file header + info + setup + measurement descriptions +
# data block 0 (a deflate PKZIP member). Block 1 (second SPC-160 module) and
# everything after it are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad1085_bh_spc_flim_decay_histogram_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
HELPERS="$RECIPE_DIR/scripts/fetch_helpers.py"
# SELFTEST_* overrides exist only for the offline self-test harness (local range server).
FTP_BASE="${SELFTEST_FTP_BASE:-https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/085/S-BIAD1085/Files}"
STUDY_URL="${SELFTEST_STUDY_URL:-https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD1085}"
FILELIST_SHA256="${SELFTEST_FILELIST_SHA256:-86653e2c796b22388c78c237303f3dcd4dbe75bdb836a3ef0ec21eb4a2baf5a9}"
SELECTION="${SELFTEST_SELECTION:-$SELECTION}"
CHUNK_BYTES="${SELFTEST_CHUNK_BYTES:-$((8 * 1024 * 1024))}"
UA="openzl-public-datasets-bia-sdt/1.0"
MAX_ATTEMPTS="${SELFTEST_MAX_ATTEMPTS:-15}"

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/sdt" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Small objects. The EBI FTP-over-HTTPS front end intermittently answers 503
# (also as 'HTTP 503 from proxy after CONNECT', curl exit 56): retry with backoff.
small_get() {
  local url="$1" out="$2" maxsize="$3"
  local attempt
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 10 --retry-delay 20 --retry-all-errors --max-time 600 \
        --max-filesize "$maxsize" --output "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "retry small_get attempt=$attempt url=$url"
    sleep $((attempt * 10))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

small_get "$STUDY_URL" "$DOWNLOAD_DIR/meta/S-BIAD1085.study.json" 5000000
python3 -I "$HELPERS" study "$DOWNLOAD_DIR/meta/S-BIAD1085.study.json"

FL="$DOWNLOAD_DIR/meta/submission-file.json"
if ! { [ -s "$FL" ] && echo "$FILELIST_SHA256  $FL" | sha256sum --check --status; }; then
  small_get "$FTP_BASE/submission-file.json" "$FL" 5000000
fi
echo "$FILELIST_SHA256  $FL" | sha256sum --check --status || {
  echo "FATAL: submission-file.json SHA-256 differs from pinned $FILELIST_SHA256" >&2; exit 1; }
python3 -I "$HELPERS" filelist "$FL" "$SELECTION"

declare -i n_done=0 n_total=0
while IFS=$'\t' read -r -u 3 name fsize fly sex organ mating dpm acqdate b0end pkoff pkcs pkcrc rsha; do
  case "$name" in ''|'#'*|file_name) continue ;; esac
  n_total+=1
  stem="${name%.sdt}"
  url="$FTP_BASE/sperm_FLIM/in_vivo/NADH/1_raw/$name"
  out="$DOWNLOAD_DIR/sdt/$stem.block0.sdtprefix"
  echo "--- $name (fly $fly, $organ, prefix 0..$((b0end - 1)) of $fsize)"
  file_try=0
  while :; do
  file_try=$((file_try + 1))
  if [ -s "$out" ] && [ -s "$out.sha256" ] && [ "$(stat -c %s "$out")" = "$b0end" ]; then
    echo "cache_hit $out"
  else
    part="$out.part"
    touch "$part"
    have="$(stat -c %s "$part")"
    if [ "$have" -gt "$b0end" ]; then : > "$part"; have=0; fi
    while [ "$have" -lt "$b0end" ]; do
      start=$have
      want=$((b0end - have)); [ "$want" -gt "$CHUNK_BYTES" ] && want=$CHUNK_BYTES
      end=$((start + want - 1))
      chunk="$out.chunk"
      ok=0
      for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
        rm -f "$chunk" "$chunk.headers"
        if curl --fail --silent --show-error --location --user-agent "$UA" \
            --retry 10 --retry-delay 20 --retry-all-errors \
            --speed-limit 1024 --speed-time 120 \
            --range "$start-$end" --dump-header "$chunk.headers" --output "$chunk" "$url" \
          && [ "$(stat -c %s "$chunk")" = "$want" ] \
          && python3 -I "$HELPERS" range "$chunk.headers" "$start" "$end" "$fsize" "$chunk"; then
          ok=1
          break
        fi
        echo "retry chunk $name $start-$end attempt=$attempt"
        sleep $((attempt * 10))
      done
      if [ "$ok" != 1 ]; then
        echo "FATAL: chunk $start-$end of $name failed after $MAX_ATTEMPTS attempts" >&2
        exit 1
      fi
      cat "$chunk" >> "$part"
      rm -f "$chunk" "$chunk.headers"
      have="$(stat -c %s "$part")"
      echo "progress $name $have/$b0end"
    done
    if ! sha="$(python3 -I "$HELPERS" sdt "$part" "$SELECTION" "$name")"; then
      echo "semantic validation failed for $name (try $file_try); discarding the prefix" >&2
      rm -f "$part"
      [ "$file_try" -ge 3 ] && { echo "FATAL: $name failed semantic validation $file_try times" >&2; exit 1; }
      continue
    fi
    mv "$part" "$out"
    printf '%s  %s\n' "$sha" "$(basename "$out")" > "$out.sha256"
    echo "prefix_ok $name bytes=$b0end sha256=$sha pinned=$([ "$rsha" = "-" ] && echo no || echo yes)"
  fi
  # Re-validate cached prefixes too (structure, CRC32 of the inflated block, pinned SHA-256).
  if python3 -I "$HELPERS" sdt "$out" "$SELECTION" "$name" > /dev/null; then
    break
  fi
  echo "cached prefix of $name is invalid (try $file_try); refetching" >&2
  rm -f "$out" "$out.sha256"
  [ "$file_try" -ge 3 ] && { echo "FATAL: $name invalid after $file_try tries" >&2; exit 1; }
  done
  n_done+=1
done 3< "$SELECTION"

if [ "$n_total" -eq 0 ] || [ "$n_done" -ne "$n_total" ]; then
  echo "FATAL: completed $n_done of $n_total selected files" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_done"
