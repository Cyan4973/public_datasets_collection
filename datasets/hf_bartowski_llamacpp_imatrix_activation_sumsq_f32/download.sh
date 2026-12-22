#!/usr/bin/env bash
# Fetch the 50 pinned legacy llama.cpp .imatrix files (307,927,473 B total) from
# bartowski/*-GGUF Hugging Face repositories at pinned commits, plus the pinned
# bartowski model card and the pinned upstream base-model card of each (license
# evidence). Every file is checked against its pinned size and SHA-256; card
# front matter must declare the pinned license; every imatrix must be the legacy
# binary format (not GGUF), dense (no MoE expert tensors), walk exactly to its
# trailer, and contain only finite, non-negative float32 values.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_bartowski_llamacpp_imatrix_activation_sumsq_f32"
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-imatrix-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/imatrix.py"

mkdir -p "$DOWNLOAD_DIR/imatrix" "$DOWNLOAD_DIR/cards" "$DOWNLOAD_DIR/base_cards" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Self-test the legacy imatrix parser before touching the network.
$PY selftest

# --max-filesize applies to every hop of the -L chain (huggingface.co answers
# with a small redirect body first), so floor it at 1 MiB.
cap_bytes() {
  local n="$1" floor=1048576
  if (( n < floor )); then echo "$floor"; else echo "$n"; fi
}

file_ok() {
  local f="$1" bytes="$2" sha="$3"
  [[ -f "$f" ]] && [[ "$(stat -c %s "$f")" == "$bytes" ]] \
    && [[ "$(sha256sum "$f" | awk '{print $1}')" == "$sha" ]]
}

# fetch_pinned <url> <dest> <bytes> <sha256>: resumable into <dest>.part; the
# result must match the pinned size and SHA-256. Always the huggingface.co
# resolve URL with -L (the signed CDN redirect target is never cached).
fetch_pinned() {
  local url="$1" dest="$2" bytes="$3" sha="$4" attempt have
  if file_ok "$dest" "$bytes" "$sha"; then
    echo "cache_hit $(basename "$dest")"
    return 0
  fi
  rm -f "$dest"
  for attempt in 1 2 3 4; do
    if [[ -f "$dest.part" ]]; then
      have=$(stat -c %s "$dest.part")
      if (( have >= bytes )); then rm -f "$dest.part"; fi
    fi
    curl --fail --silent --show-error --location --continue-at - \
      --retry 8 --retry-delay 20 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$(cap_bytes $((bytes + 1)))" \
      --user-agent "$UA" --output "$dest.part" "$url" || true
    if file_ok "$dest.part" "$bytes" "$sha"; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "size/hash mismatch for $url (attempt $attempt)" >&2
    if [[ -f "$dest.part" ]] && (( $(stat -c %s "$dest.part") >= bytes )); then rm -f "$dest.part"; fi
    sleep 30
  done
  echo "FATAL: pinned resource changed or unreachable: $url" >&2
  exit 1
}

check_license() {
  local f="$1" lic="$2" what="$3"
  if ! head -c 20000 "$f" | grep -Eq "^license:[[:space:]]*${lic}[[:space:]]*$"; then
    echo "FATAL: $what $f does not declare 'license: $lic' in its front matter" >&2
    exit 1
  fi
}

n=0
total=0
{
  read -r _header
  while IFS=$'\t' read -r sample_id repo revision imatrix_file imatrix_bytes imatrix_sha256 \
      card_bytes card_sha256 license base_repo base_revision base_card_bytes base_card_sha256 base_license; do
    [[ -z "$sample_id" ]] && continue
    case "$license" in apache-2.0|mit) ;; *) echo "FATAL: non-permissive license $license" >&2; exit 1 ;; esac
    if [[ "$license" != "$base_license" ]]; then
      echo "FATAL: $sample_id license $license != base license $base_license" >&2; exit 1
    fi
    echo "[$(date -Is)] $sample_id repo=$repo@$revision base=$base_repo@$base_revision license=$license"

    card="$DOWNLOAD_DIR/cards/$sample_id.README.md"
    fetch_pinned "https://huggingface.co/$repo/resolve/$revision/README.md" "$card" "$card_bytes" "$card_sha256"
    check_license "$card" "$license" "bartowski model card"

    bcard="$DOWNLOAD_DIR/base_cards/$sample_id.README.md"
    fetch_pinned "https://huggingface.co/$base_repo/resolve/$base_revision/README.md" "$bcard" \
      "$base_card_bytes" "$base_card_sha256"
    check_license "$bcard" "$base_license" "base model card"

    imx="$DOWNLOAD_DIR/imatrix/$imatrix_file"
    fetch_pinned "https://huggingface.co/$repo/resolve/$revision/$imatrix_file" "$imx" \
      "$imatrix_bytes" "$imatrix_sha256"
    if ! $PY validate "$imx" --expect-bytes "$imatrix_bytes"; then
      echo "FATAL: semantically invalid imatrix $imx" >&2
      exit 1
    fi
    n=$((n + 1))
    total=$((total + imatrix_bytes))
    sleep 1
  done
} < "$RESOURCES"

if [[ "$n" != 50 || "$total" != 307927473 ]]; then
  echo "FATAL: expected 50 imatrix files / 307927473 B, got $n / $total" >&2
  exit 1
fi
echo "download_validation=ok files=$n imatrix_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
