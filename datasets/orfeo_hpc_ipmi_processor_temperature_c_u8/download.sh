#!/usr/bin/env bash
# Fetch the nine pinned ORFEO HPC ipmi_sensor day files (Hugging Face mirror of
# Zenodo record 10.5281/zenodo.19454147, pinned revision), the mirror README at
# that revision, and the DataCite license record; validate identity, license
# and Parquet structure.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="orfeo_hpc_ipmi_processor_temperature_c_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

HF_REPO="https://huggingface.co/datasets/Zenodo-ML/HPC-Infrastructure-Measures-IPMI-Sensor-Table"
HF_REV="8a0d205bec09c992d48d345e81e1f143021fe015"
README_SHA256="973012971b9caaf4dc7e6890e1e648f917a32ab09388c7e05f173c350a8daa14"
README_BYTES=5689
DATACITE_URL="https://api.datacite.org/dois/10.5281/zenodo.19454147"
UA="openzl-public-datasets-orfeo-ipmi/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # url output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 180 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License evidence: DataCite record of the original Zenodo deposit.
datacite="$DOWNLOAD_DIR/datacite_10.5281_zenodo.19454147.json"
small_get "$DATACITE_URL" "$datacite" 2000000
python3 -I - "$datacite" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["data"]["attributes"]
assert a["doi"].lower() == "10.5281/zenodo.19454147", a["doi"]
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])]
assert "cc-by-4.0" in rights, f"license not CC-BY-4.0: {a.get('rightsList')}"
title = a["titles"][0]["title"]
assert "ipmi_sensor table" in title.lower(), title
print(f"datacite_ok doi={a['doi']} rights={rights} title={title!r}")
PY

# 2. Mirror README at the pinned revision (immutable; hash-pinned). Its YAML
#    header says 'license: other'; the body records the original CC BY 4.0.
readme="$DOWNLOAD_DIR/README.hf.md"
small_get "$HF_REPO/resolve/$HF_REV/README.md" "$readme" 100000
[[ "$(stat -c %s "$readme")" == "$README_BYTES" ]] || { echo "FATAL: README size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$README_SHA256" "$readme" | sha256sum --check --status \
  || { echo "FATAL: README sha256 mismatch" >&2; exit 1; }
grep -q 'Original License:\*\* cc-by-4.0' "$readme" || { echo "FATAL: README lacks original cc-by-4.0" >&2; exit 1; }
grep -q '10.5281/zenodo.19454147' "$readme" || { echo "FATAL: README lacks the Zenodo DOI" >&2; exit 1; }
echo "readme_ok sha256=$README_SHA256"

# 3. Day files: resumable, stall-bounded transfers into .part, then rename.
fetch_big() {  # name size sha256
  local name="$1" size="$2" sha="$3"
  local out="$DOWNLOAD_DIR/$name" url="$HF_REPO/resolve/$HF_REV/$name"
  if [[ "${FORCE_DOWNLOAD:-0}" == "1" ]]; then rm -f "$out" "$out.part"; fi
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$size" ]]; then
    echo "cache_hit $name"
  else
    rm -f "$out"
    local attempt=0 have
    while :; do
      have=0
      [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
      if (( have > size )); then
        echo "partial $name larger than expected ($have > $size); restarting"
        rm -f "$out.part"; have=0
      fi
      (( have == size )) && break
      attempt=$((attempt + 1))
      if (( attempt > 8 )); then
        echo "FATAL: giving up on $name after $((attempt - 1)) attempts at $have/$size bytes" >&2
        exit 1
      fi
      echo "[$(date -Is)] curl $name attempt=$attempt resume_from=$have expected=$size"
      curl --fail --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
        --no-progress-meter --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null \
        || echo "curl exit=$? for $name at $(stat -c %s "$out.part" 2>/dev/null || echo 0) bytes; resuming"
    done
    mv "$out.part" "$out"
  fi
  if ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "FATAL: $name sha256 mismatch; removing corrupt file" >&2
    rm -f "$out"
    exit 1
  fi
  echo "file_ok $name bytes=$size sha256=$sha"
}

while IFS=$'\t' read -r day name size sha; do
  [[ "$day" == "day" || -z "$day" ]] && continue
  fetch_big "$name" "$size" "$sha"
  # Semantic validation: Parquet footer, exact schema, TIMESTAMP(MICROS),
  # ZSTD/uncompressed codecs, timestamp statistics inside the UTC day.
  python3 -I -B "$RECIPE_DIR/scripts/orfeo_ipmi.py" preflight --file "$DOWNLOAD_DIR/$name" --day "$day" < /dev/null
done < "$RECIPE_DIR/resources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
