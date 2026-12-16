#!/usr/bin/env bash
# Download the 7 pinned GitHub Copilot coding-agent trace archives (one per UTC
# date partition, 2026-06-01..07) from the Azure Public Dataset GitHub release,
# plus the schema and dataset description used as license/schema evidence.
# Resumable: partial files are kept as *.part and continued with curl -C -.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_ghcp_agent_llm_prompt_tokens_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RELEASE_BASE="https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026"
RAW_BASE="https://raw.githubusercontent.com/Azure/AzurePublicDataset/master"
UA="openzl-public-datasets-ghcp-agent-tokens/1.0"

# date size sha256 (GitHub release asset digests, checked 2026-12-15)
ARCHIVES=(
  "2026-06-01 594479134 cacad69f23d3c87ac54d788fec3f8e9c84df82c0cc9638d693340423c14e68e9"
  "2026-06-02 621345734 95b0450041095dbe88181b88841c64b1e42f55a0127aa7abe91c1c9d3b424240"
  "2026-06-03 618403924 622a5b0742eeb196d69d9a5ee5f6457cf82d432ddc435b9eb76eb5bb4363f1d0"
  "2026-06-04 572771629 fd81d45e0149cae10aa193f2c2536ae709a5eba61b5aa886e534587e80473028"
  "2026-06-05 548375182 ababba256966dc8bb005c98fbb4b72faea5301e17dcd949fd5b69e71b8239c50"
  "2026-06-06 124247983 9546e3fd156d379e2420b8a0ada496ff507cf74aab32b9fc97bd1b6b353fa182"
  "2026-06-07 139262550 8b6da125b486aea3eb37c752adf6be14d61dd1e6a584f5967bca7077fafe8c3c"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

# Small documents: schema (field types) and dataset description (license text).
fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}
fetch_small "$RAW_BASE/analysis/GitHubCopilotCodingAgents/schema.json" "$DOWNLOAD_DIR/schema.json"
fetch_small "$RAW_BASE/GitHubCopilotCodingAgentDataset2026.md" "$DOWNLOAD_DIR/GitHubCopilotCodingAgentDataset2026.md"
python3 "$RECIPE_DIR/scripts/ghcp_validate_download.py" docs \
  "$DOWNLOAD_DIR/schema.json" "$DOWNLOAD_DIR/GitHubCopilotCodingAgentDataset2026.md"

check_sha() {
  local file="$1" sha="$2"
  printf '%s  %s\n' "$sha" "$file" | sha256sum --check --status
}

for entry in "${ARCHIVES[@]}"; do
  read -r day size sha <<<"$entry"
  name="date.$day.tar.gz"
  out="$DOWNLOAD_DIR/$name"
  part="$out.part"
  listing="$DOWNLOAD_DIR/members.$day.tsv"

  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ -s "$listing" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if check_sha "$out" "$sha"; then
      echo "cache_hit $name bytes=$size sha256=ok"
      continue
    fi
    echo "cached $name fails sha256; re-downloading"
    rm -f "$out"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$part"
  if [ -f "$out" ]; then mv "$out" "$part"; fi
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi

  attempt=0
  while :; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" = "$size" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 8 ]; then
      echo "FATAL: $name still incomplete ($have/$size bytes) after $((attempt - 1)) attempts" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetching $name attempt=$attempt have=$have/$size"
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$RELEASE_BASE/$name" || {
        echo "curl exited $? for $name; will resume"
        sleep 10
      }
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then
      echo "FATAL: $name grew beyond pinned size $size" >&2
      rm -f "$part"
      exit 1
    fi
  done
  if ! check_sha "$part" "$sha"; then
    echo "FATAL: sha256 mismatch for $name (expected $sha); removing partial file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$out"
  python3 "$RECIPE_DIR/scripts/ghcp_validate_download.py" archive "$day" "$out" "$listing.part"
  mv "$listing.part" "$listing"
  echo "[$(date -Is)] ok $name bytes=$size sha256=$sha"
done

total=0
for entry in "${ARCHIVES[@]}"; do
  read -r day size sha <<<"$entry"
  total=$((total + size))
done
echo "[$(date -Is)] download done dataset=$DATASET_ID archives=${#ARCHIVES[@]} archive_bytes=$total"
