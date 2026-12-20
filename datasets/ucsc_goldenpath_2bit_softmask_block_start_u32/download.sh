#!/usr/bin/env bash
# Fetch ONLY the metadata byte ranges of 12 pinned UCSC .2bit assemblies:
# the file header + sequence index, and for every main chromosome its record
# header (dnaSize, N blocks, maskBlockCount) and its mask-block arrays
# (maskBlockStarts, maskBlockSizes, reserved word). The packed DNA payload is
# never requested. Also fetches the rights texts (UCSC conditions + credits
# pages and each assembly's bigZips/README.txt) and checks them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_goldenpath_2bit_softmask_block_start_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ASSEMBLIES="$RECIPE_DIR/scripts/assemblies.tsv"
TWOBIT="$RECIPE_DIR/scripts/twobit.py"
UA="openzl-public-datasets-ucsc-2bit-softmask/1.0"
BASE="https://hgdownload.soe.ucsc.edu/goldenPath"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TWOBIT" selftest

fetch_small() {
  local url="$1" out="$2"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $out"
    return
  fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# Fetch bytes [start, start+length) of url into out, resuming manually
# (curl -C - does not combine with --range). Each attempt requests only the
# missing tail; anything but HTTP 206 is rejected, and --max-filesize stops a
# server that ignores Range from streaming the whole multi-hundred-MB file.
fetch_range() {
  local url="$1" start="$2" length="$3" out="$4"
  local part="$out.part" piece="$out.piece"
  local end=$((start + length - 1))
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$length" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    return 0
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$part"
  rm -f "$out"
  touch "$part"
  local attempt=0 have code rc
  while :; do
    have="$(wc -c < "$part" | tr -d ' ')"
    if [ "$have" -eq "$length" ]; then break; fi
    if [ "$have" -gt "$length" ]; then
      echo "FATAL: $part grew past expected length ($have > $length)" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 40 ]; then
      echo "FATAL: range $start+$length of $url incomplete after 40 attempts ($have/$length)" >&2
      exit 1
    fi
    rm -f "$piece"
    rc=0
    code="$(curl --silent --show-error --location \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((length - have + 65536)) \
      --range "$((start + have))-$end" \
      --user-agent "$UA" --output "$piece" --write-out '%{http_code}' "$url" < /dev/null)" || rc=$?
    if [ "$code" != "206" ]; then
      echo "WARN: $(basename "$out") attempt $attempt http=$code rc=$rc; retrying" >&2
      rm -f "$piece"
      sleep 5
      continue
    fi
    if [ -s "$piece" ]; then
      cat "$piece" >> "$part"
    fi
    rm -f "$piece"
    if [ "$rc" != "0" ]; then
      echo "WARN: $(basename "$out") attempt $attempt curl rc=$rc after partial transfer; resuming" >&2
      sleep 5
    fi
  done
  mv "$part" "$out"
}

# --- rights texts -------------------------------------------------------------
fetch_small "https://genome.ucsc.edu/conditions.html" "$DOWNLOAD_DIR/ucsc_conditions.html"
fetch_small "https://genome.ucsc.edu/goldenPath/credits.html" "$DOWNLOAD_DIR/ucsc_credits.html"
while IFS=$'\t' read -r asm _rest; do
  case "$asm" in ''|'#'*|assembly) continue ;; esac
  mkdir -p "$DOWNLOAD_DIR/$asm"
  fetch_small "$BASE/$asm/bigZips/README.txt" "$DOWNLOAD_DIR/$asm/README.txt"
done < "$ASSEMBLIES"
python3 -I -B "$RECIPE_DIR/scripts/check_license.py" --assemblies "$ASSEMBLIES" --download-dir "$DOWNLOAD_DIR"
sha256sum "$DOWNLOAD_DIR"/ucsc_conditions.html "$DOWNLOAD_DIR"/ucsc_credits.html "$DOWNLOAD_DIR"/*/README.txt

# --- per-assembly metadata ranges ---------------------------------------------
grand=0
while IFS=$'\t' read -r asm clade file_size last_modified seq_count index_bytes kept_chroms mask_blocks main_bp download_bytes _phrase; do
  case "$asm" in ''|'#'*|assembly) continue ;; esac
  url="$BASE/$asm/bigZips/$asm.2bit"
  adir="$DOWNLOAD_DIR/$asm"
  mkdir -p "$adir"

  # identity: Content-Length and Last-Modified must match the pinned values
  head_out="$(curl --fail --silent --show-error --location --head --max-time 120 \
    --retry 5 --retry-delay 3 --retry-all-errors --user-agent "$UA" "$url" < /dev/null | tr -d '\r')"
  remote_len="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
  remote_lm="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="last-modified:" {sub(/^[^:]*: */,""); v=$0} END {print v}')"
  if [ "$remote_len" != "$file_size" ] || [ "$remote_lm" != "$last_modified" ]; then
    echo "FATAL: $asm.2bit drifted: length '$remote_len' (pinned $file_size), last-modified '$remote_lm' (pinned $last_modified)" >&2
    exit 1
  fi
  printf '%s\t%s\n' "$remote_len" "$remote_lm" > "$adir/identity.tsv"

  # header + index (exact pinned length; the plan step asserts it ends where the first record starts)
  fetch_range "$url" 0 "$index_bytes" "$adir/header_index.bin"
  python3 -I "$TWOBIT" plan --header-index "$adir/header_index.bin" --file-size "$file_size" \
    --expect-seq-count "$seq_count" --out "$adir/plan.tsv"
  n_plan="$(wc -l < "$adir/plan.tsv" | tr -d ' ')"
  [ "$n_plan" = "$kept_chroms" ] || { echo "FATAL: $asm plan has $n_plan chromosomes, pinned $kept_chroms" >&2; exit 1; }

  asm_bytes="$index_bytes"
  asm_masks=0
  while IFS=$'\t' read -r chrom offset next_offset; do
    fetch_range "$url" "$offset" 8 "$adir/$chrom.prefix.bin"
    nb="$(python3 -I "$TWOBIT" nblocks --prefix "$adir/$chrom.prefix.bin")"
    hl=$((12 + 8 * nb))
    fetch_range "$url" "$offset" "$hl" "$adir/$chrom.head.bin"
    m="$(python3 -I "$TWOBIT" maskcount --head "$adir/$chrom.head.bin")"
    [ "$m" -gt 0 ] || { echo "FATAL: $asm $chrom maskBlockCount is 0" >&2; exit 1; }
    ml=$((8 * m + 4))
    if [ $((offset + hl + ml)) -gt "$next_offset" ]; then
      echo "FATAL: $asm $chrom mask arrays overrun the next record" >&2
      exit 1
    fi
    fetch_range "$url" $((offset + hl)) "$ml" "$adir/$chrom.mask.bin"
    asm_bytes=$((asm_bytes + 8 + hl + ml))
    asm_masks=$((asm_masks + m))
    echo "range_ok $asm $chrom offset=$offset n_blocks=$nb mask_blocks=$m"
  done < "$adir/plan.tsv"
  [ "$asm_masks" = "$mask_blocks" ] || { echo "FATAL: $asm mask blocks $asm_masks != pinned $mask_blocks" >&2; exit 1; }
  [ "$asm_bytes" = "$download_bytes" ] || { echo "FATAL: $asm fetched bytes $asm_bytes != pinned $download_bytes" >&2; exit 1; }
  echo "assembly_ok $asm chroms=$kept_chroms mask_blocks=$asm_masks range_bytes=$asm_bytes"
  grand=$((grand + asm_bytes))
done < "$ASSEMBLIES"
echo "range_bytes_total=$grand"

# --- semantic validation of every record header ---------------------------------
python3 -I "$TWOBIT" validate --assemblies "$ASSEMBLIES" --download-dir "$DOWNLOAD_DIR" \
  --out "$DOWNLOAD_DIR/validation.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
