#!/usr/bin/env bash
# Download the pinned Azure LLM Inference Trace 2024 release assets (two CSVs:
# code service 691,989,454 bytes, conversation service 1,135,195,393 bytes)
# plus the repository LICENSE and the dataset description page used as
# license / schema evidence. Network I/O is curl only; Python only inspects
# what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_llm2024_inference_generated_tokens_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-azure-llm2024/1.0"

REPO="Azure/AzurePublicDataset"
TAG="dataset-llm-2024"
BASE_URL="https://github.com/$REPO/releases/download/$TAG"
LICENSE_URL="https://raw.githubusercontent.com/$REPO/master/LICENSE"
DOC_URL="https://raw.githubusercontent.com/$REPO/master/AzureLLMInferenceDataset2024.md"

# name bytes sha256 (GitHub release asset digests, probed 2026-12-19)
ASSETS=(
  "AzureLLMInferenceTrace_code_1week.csv 691989454 71de5c55cbc35f8f1ed0b6b7806b4cd1e9764b0058469725a6aac98023a1448f"
  "AzureLLMInferenceTrace_conv_1week.csv 1135195393 a0cc9b969a9bbf0fd811802cbf4323edd3a209ace791e3799ad4f9207f213941"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

sha_ok() {  # path bytes sha256
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] \
    && printf '%s  %s\n' "$3" "$1" | sha256sum --check --status
}

small_get() {  # url output [extra curl args...]
  local url="$1" out="$2"
  shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --user-agent "$UA" "$@" --output "$out.part" "$url" || return 1
  [[ -s "$out.part" ]] || return 1
  mv "$out.part" "$out" || return 1
}

# 1. Repository LICENSE (CC BY 4.0 legal code), content-checked.
license_file="$DOWNLOAD_DIR/LICENSE"
small_get "$LICENSE_URL" "$license_file" --max-filesize 200000
if ! grep -q "Attribution 4.0 International" "$license_file" \
    || ! grep -q "Creative Commons Attribution 4.0 International Public License" "$license_file"; then
  echo "FATAL: repository LICENSE is no longer CC BY 4.0" >&2
  exit 1
fi
echo "license_validation=ok CC-BY-4.0 bytes=$(stat -c %s "$license_file")"

# 2. Dataset description page: license sentence, download URLs and schema.
doc_file="$DOWNLOAD_DIR/AzureLLMInferenceDataset2024.md"
small_get "$DOC_URL" "$doc_file" --max-filesize 200000
for needle in \
    "The data is made available and licensed under a [CC-BY Attribution License]" \
    "$BASE_URL/AzureLLMInferenceTrace_code_1week.csv" \
    "$BASE_URL/AzureLLMInferenceTrace_conv_1week.csv" \
    "| TIMESTAMP | Invocation time |" \
    "| ContextTokens | Number of context tokens |" \
    "| GeneratedTokens | Number of generated  tokens |"; do
  grep -qF "$needle" "$doc_file" || { echo "FATAL: description page lacks: $needle" >&2; exit 1; }
done
echo "doc_validation=ok bytes=$(stat -c %s "$doc_file")"

# 3. The two traces. Always re-invoke curl on the stable github.com URL (the
#    release-assets redirect is signed and expires) and resume the .part.
for spec in "${ASSETS[@]}"; do
  read -r name bytes sha <<<"$spec"
  url="$BASE_URL/$name"
  target="$DOWNLOAD_DIR/$name"
  if sha_ok "$target" "$bytes" "$sha"; then
    echo "cache_hit $name"
  else
    rm -f "$target"
    attempt=0
    while :; do
      if [[ -f "$target.part" ]] && [[ "$(stat -c %s "$target.part")" -ge "$bytes" ]]; then
        if sha_ok "$target.part" "$bytes" "$sha"; then
          break
        fi
        echo "discarding full-size or oversized .part with wrong sha256 ($name)"
        rm -f "$target.part"
      fi
      attempt=$((attempt + 1))
      if (( attempt > 20 )); then
        echo "FATAL: giving up on $name after 20 attempts" >&2
        exit 1
      fi
      echo "[$(date -Is)] fetch $name attempt=$attempt have=$(stat -c %s "$target.part" 2>/dev/null || echo 0)/$bytes"
      curl --fail --silent --show-error --location \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$url" \
        || { echo "curl exit $? ; retrying"; sleep 10; }
    done
    mv "$target.part" "$target"
  fi
  sha_ok "$target" "$bytes" "$sha" || { echo "FATAL: size/sha256 mismatch for $name" >&2; exit 1; }

  # 4. Semantic check: exact CSV header and well-formed first rows.
  python3 -I - "$target" <<'PY'
import datetime
import sys

with open(sys.argv[1], "rb") as handle:
    raw = handle.read(1 << 20)
lines = raw.split(b"\n")
if lines[0].rstrip(b"\r") != b"TIMESTAMP,ContextTokens,GeneratedTokens":
    raise SystemExit(f"FATAL: unexpected CSV header {lines[0][:200]!r}")
rows = 0
for line in lines[1:-1]:
    fields = line.rstrip(b"\r").decode("ascii").split(",")
    if len(fields) != 3:
        raise SystemExit(f"FATAL: malformed row {line[:200]!r}")
    ts = datetime.datetime.fromisoformat(fields[0])
    if ts.utcoffset() is None or not (datetime.datetime(2024, 5, 10, tzinfo=datetime.timezone.utc)
                                      <= ts < datetime.datetime(2024, 5, 20, tzinfo=datetime.timezone.utc)):
        raise SystemExit(f"FATAL: timestamp outside 2024-05-10..2024-05-19 UTC: {fields[0]!r}")
    for token in fields[1:]:
        if not token.isdigit() or int(token) > 65535:
            raise SystemExit(f"FATAL: token count not a u16 integer: {token!r}")
    rows += 1
if rows < 10000:
    raise SystemExit(f"FATAL: only {rows} rows in the first MiB")
print(f"trace_header_validation=ok head_rows={rows}")
PY
  echo "file_validation=ok $name bytes=$bytes sha256=$sha"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
