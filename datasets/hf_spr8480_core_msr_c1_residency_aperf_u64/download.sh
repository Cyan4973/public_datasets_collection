#!/usr/bin/env bash
# Fetch the two pinned per-core MSR Parquet files that hold 0.5 s-cadence
# rounds (waves_core, idle_core) from the Zenodo-ML Hugging Face mirror of
# Zenodo record 10.5281/zenodo.24162262 at a pinned revision, plus the mirror
# README and the DataCite license record; validate identity, license, SHA-256
# and Parquet structure. prbs_core.parquet (4.94 GB) is never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_spr8480_core_msr_c1_residency_aperf_u64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

HF_REPO="https://huggingface.co/datasets/Zenodo-ML/Compact-Thermal-Power-Models-Manycore-Multichiplet-Intel-Sapphire-Rapids"
HF_REV="6e9c26532109ceb028289a80291133fb43e7938b"
README_SHA256="bfff7c29ef5f40329d53f4678c9eccc10162ffa2cd4b8a2871c2452a133a7c02"
README_BYTES=6098
DATACITE_URL="https://api.datacite.org/dois/10.5281/zenodo.24162262"
UA="openzl-public-datasets-spr8480-msr/1.0"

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
datacite="$DOWNLOAD_DIR/datacite_10.5281_zenodo.24162262.json"
small_get "$DATACITE_URL" "$datacite" 2000000
python3 -I - "$datacite" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["data"]["attributes"]
assert a["doi"].lower() == "10.5281/zenodo.24162262", a["doi"]
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])]
assert "cc-by-4.0" in rights, f"license not CC-BY-4.0: {a.get('rightsList')}"
title = a["titles"][0]["title"]
assert "sapphire rapids" in title.lower(), title
print(f"datacite_ok doi={a['doi']} rights={rights} title={title!r}")
PY

# 2. Mirror README at the pinned revision (immutable; hash-pinned).
readme="$DOWNLOAD_DIR/README.hf.md"
small_get "$HF_REPO/resolve/$HF_REV/README.md" "$readme" 100000
[[ "$(stat -c %s "$readme")" == "$README_BYTES" ]] || { echo "FATAL: README size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$README_SHA256" "$readme" | sha256sum --check --status \
  || { echo "FATAL: README sha256 mismatch" >&2; exit 1; }
grep -q '^\*\*Original License:\*\* cc-by-4.0' "$readme" || { echo "FATAL: README lacks cc-by-4.0" >&2; exit 1; }
grep -q '10.5281/zenodo.24162262' "$readme" || { echo "FATAL: README lacks the Zenodo DOI" >&2; exit 1; }
echo "readme_ok sha256=$README_SHA256"

# 3. Parquet files: resumable, stall-bounded transfers into .part, then rename.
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

while IFS=$'\t' read -r family name size sha rows row_groups; do
  [[ "$family" == "family" || -z "$family" ]] && continue
  fetch_big "$name" "$size" "$sha"
  # Semantic validation: Parquet footer, exact column types (UINT64 counters),
  # codecs, row and row-group counts, no nulls in round_id/t/core, round order.
  python3 -I -B "$RECIPE_DIR/scripts/spr_msr.py" preflight \
    --file "$DOWNLOAD_DIR/$name" --rows "$rows" --row-groups "$row_groups" < /dev/null
done < "$RECIPE_DIR/resources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
