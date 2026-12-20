#!/usr/bin/env bash
# Fetch the dataset card, data dictionary, sampling notes and run catalog
# (license, schema, instrument and selection evidence) of
# huggingface.co/datasets/jacobmorrison/olmo-training-power-telemetry at the
# pinned revision, then, for the 31 kept ai2/holmes runs, only the Parquet
# footer and the node, gpu, t_mono_ns and sm_clock_mhz column chunks of
# runs/<run>/gpu_telemetry_20hz.parquet via HTTP range GETs (171.9 MB instead
# of the 0.94 GB files). Every piece is checked against pins.tsv/chunks.tsv and
# every run is decode-checked (integer MHz, contiguous per-GPU blocks, strictly
# increasing ~50 ms t_mono_ns, footer statistics) before the script succeeds.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_olmo_power_telemetry_nvml_sm_clock_mhz_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/pins.tsv"
CHUNKS="$RECIPE_DIR/chunks.tsv"

HF_REPO="https://huggingface.co/datasets/jacobmorrison/olmo-training-power-telemetry"
HF_REV="2059a97dfd04d855797ea50be0387cc35021c947"
README_BYTES=27426
README_SHA256="5ce9d2921cdc56d05f605bb90a43496bf15eebf4a89cf89d505f760ec89e5289"
DICT_BYTES=18667
DICT_SHA256="ff5bf2086b35f564a010c7118e91950f82ff85258ac72e9a927d1d0df125e134"
SAMPLING_BYTES=11820
SAMPLING_SHA256="b623d390d9c747fe5d7c3b5ce35f489c3a46748a935e518955b0eb971aebd6ba"
CATALOG_BYTES=44454
CATALOG_SHA256="7a772643c4af792e0183e7113823ffa299a94ad442a91c14e21dda79d39eeefd"
EXPECTED_RUNS=31
UA="openzl-public-datasets-olmo-sm-clock/1.0"

mkdir -p "$DOWNLOAD_DIR/runs" "$DOWNLOAD_DIR/catalog" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$HF_REV"

python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py" < /dev/null

small_get() {  # url output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 180 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}

check_pinned() {  # file bytes sha256 label
  [[ "$(stat -c %s "$1")" == "$2" ]] || { echo "FATAL: $4 size $(stat -c %s "$1") != $2" >&2; exit 1; }
  printf '%s  %s\n' "$3" "$1" | sha256sum --check --status \
    || { echo "FATAL: $4 sha256 mismatch" >&2; exit 1; }
}

# 1. Evidence files: card (license), data dictionary (schema), sampling notes
#    (instrument), run catalog (selection).
readme="$DOWNLOAD_DIR/README.md"
small_get "$HF_REPO/resolve/$HF_REV/README.md" "$readme" 200000
check_pinned "$readme" "$README_BYTES" "$README_SHA256" "README.md"
grep -q '^license: odc-by$' "$readme" || { echo "FATAL: README lacks 'license: odc-by'" >&2; exit 1; }
grep -q 'data_files: runs/\*/gpu_telemetry_20hz.parquet' "$readme" || { echo "FATAL: README lacks the gpu_telemetry_20hz config" >&2; exit 1; }
echo "readme_ok bytes=$README_BYTES sha256=$README_SHA256 license=odc-by"

dict="$DOWNLOAD_DIR/DATA_DICTIONARY.md"
small_get "$HF_REPO/resolve/$HF_REV/DATA_DICTIONARY.md" "$dict" 200000
check_pinned "$dict" "$DICT_BYTES" "$DICT_SHA256" "DATA_DICTIONARY.md"
grep -q '`hbm_power_w`, `sm_clock_mhz`, `pstate`' "$dict" || { echo "FATAL: data dictionary lacks the gpu_telemetry_20hz column list" >&2; exit 1; }
echo "data_dictionary_ok bytes=$DICT_BYTES sha256=$DICT_SHA256"

sampling="$DOWNLOAD_DIR/SAMPLING.md"
small_get "$HF_REPO/resolve/$HF_REV/SAMPLING.md" "$sampling" 200000
check_pinned "$sampling" "$SAMPLING_BYTES" "$SAMPLING_SHA256" "SAMPLING.md"
grep -q 'Dedicated `mid` thread captures SM clock drops' "$sampling" || { echo "FATAL: SAMPLING.md lacks the 20 Hz SM-clock sampler description" >&2; exit 1; }
echo "sampling_ok bytes=$SAMPLING_BYTES sha256=$SAMPLING_SHA256"

catalog="$DOWNLOAD_DIR/catalog/runs.parquet"
small_get "$HF_REPO/resolve/$HF_REV/catalog/runs.parquet" "$catalog" 1000000
check_pinned "$catalog" "$CATALOG_BYTES" "$CATALOG_SHA256" "catalog/runs.parquet"
echo "catalog_ok bytes=$CATALOG_BYTES sha256=$CATALOG_SHA256"

# 2. Byte-range pieces of runs/<run>/gpu_telemetry_20hz.parquet. A piece is
#    fetched into <piece>.part with stall-bounded curl range GETs; an
#    interrupted transfer resumes from the bytes already present (the next GET
#    asks for offset+have..end). The server must answer 206 with exactly the
#    requested length. --max-filesize (requested length + 64 KiB) stops a
#    200 full-file answer; the margin is needed because curl also applies the
#    limit to the HF 302 redirect, whose ~1 KB body is larger than the
#    smallest chunks. A 206 segment longer than requested is discarded.
fetch_range() {  # run piece_path offset length
  local run="$1" out="$2" off="$3" len="$4"
  local url="$HF_REPO/resolve/$HF_REV/runs/$run/gpu_telemetry_20hz.parquet"
  if [[ "${FORCE_DOWNLOAD:-0}" == "1" ]]; then rm -f "$out" "$out.part"; fi
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$len" ]]; then
    return 0
  fi
  rm -f "$out"
  local attempt=0 have code
  while :; do
    have=0
    [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
    if (( have > len )); then
      echo "partial $out larger than expected ($have > $len); restarting"
      rm -f "$out.part"; have=0
    fi
    (( have == len )) && break
    attempt=$((attempt + 1))
    if (( attempt > 8 )); then
      echo "FATAL: giving up on $out after $((attempt - 1)) attempts at $have/$len bytes" >&2
      exit 1
    fi
    rm -f "$out.seg"
    code="$(curl --fail --location --silent --show-error \
      --range "$((off + have))-$((off + len - 1))" --max-filesize "$((len - have + 65536))" \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
      --user-agent "$UA" --write-out '%{http_code}' --output "$out.seg" "$url" < /dev/null)" \
      || { echo "curl exit=$? for $out (attempt $attempt, have $have/$len); retrying"; code=""; }
    if [[ -f "$out.seg" ]]; then
      seg_bytes="$(stat -c %s "$out.seg")"
      if [[ "$code" == "206" && "$seg_bytes" -le "$((len - have))" ]]; then
        cat "$out.seg" >> "$out.part"
      elif [[ "$code" == "206" ]]; then
        echo "range GET for $out returned $seg_bytes bytes > requested $((len - have)); discarding segment"
      else
        echo "range GET for $out answered HTTP '$code'; discarding segment"
      fi
      rm -f "$out.seg"
    fi
  done
  mv "$out.part" "$out"
}

n=0
bytes=0
sha_log="$DOWNLOAD_DIR/chunk_sha256.tsv.part"
printf 'run\trow_group\tcolumn\toffset\tlength\tsha256\n' > "$sha_log"
unpinned=0
while IFS=$'\t' read -r run decision size sha footer_bytes footer_sha rest; do
  [[ "$run" == "run" || -z "$run" ]] && continue
  [[ "$decision" == "keep" ]] || { echo "skip $run ($decision)"; continue; }
  d="$DOWNLOAD_DIR/runs/$run"
  mkdir -p "$d"
  fetch_range "$run" "$d/footer.bin" "$((size - footer_bytes))" "$footer_bytes"
  if ! printf '%s  %s\n' "$footer_sha" "$d/footer.bin" | sha256sum --check --status; then
    echo "FATAL: $run footer sha256 mismatch; removing" >&2
    rm -f "$d/footer.bin"
    exit 1
  fi
  run_bytes="$footer_bytes"
  while IFS=$'\t' read -r crun rg col off len csha; do
    [[ "$crun" == "$run" ]] || continue
    [[ "$csha" == "-" ]] && csha=""  # "-" = not pinned yet
    piece="$d/rg$rg.$col.chunk"
    fetch_range "$run" "$piece" "$off" "$len"
    got="$(sha256sum "$piece" | cut -d' ' -f1)"
    if [[ -n "$csha" && "$got" != "$csha" ]]; then
      echo "FATAL: $run rg$rg $col chunk sha256 $got != pinned $csha; removing" >&2
      rm -f "$piece"
      exit 1
    fi
    [[ -z "$csha" ]] && unpinned=$((unpinned + 1))
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$run" "$rg" "$col" "$off" "$len" "$got" >> "$sha_log"
    run_bytes=$((run_bytes + len))
  done < "$CHUNKS"
  # Semantic validation: schema, writer, pinned rows/row groups/offsets,
  # decoded sm_clock_mhz/gpu/t_mono_ns min/max equal to footer statistics,
  # decoded null counts equal to footer null_count, integer MHz in
  # [100, 2100], contiguous (node, gpu) blocks with GPUs 0..7 on each of the
  # catalog's num_nodes nodes, strictly increasing ~50 ms t_mono_ns.
  python3 -I -B "$RECIPE_DIR/scripts/olmo_sm_clock.py" preflight --data-root "$DATA_ROOT" \
    --pins "$PINS" --chunks "$CHUNKS" --run "$run" < /dev/null
  echo "run_ok $run bytes=$run_bytes"
  n=$((n + 1))
  bytes=$((bytes + run_bytes))
done < "$PINS"
mv "$sha_log" "$DOWNLOAD_DIR/chunk_sha256.tsv"

[[ "$n" == "$EXPECTED_RUNS" ]] || { echo "FATAL: expected $EXPECTED_RUNS kept runs, fetched $n" >&2; exit 1; }
if (( unpinned > 0 )); then
  echo "note: $unpinned chunks had no pinned sha256 in chunks.tsv; their observed hashes are in $DOWNLOAD_DIR/chunk_sha256.tsv"
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID runs=$n range_bytes=$bytes"
