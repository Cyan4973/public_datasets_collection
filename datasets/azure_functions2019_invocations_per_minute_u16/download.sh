#!/usr/bin/env bash
# Download the pinned Azure Functions Trace 2019 archive (one single-stream
# tar.xz, 142,968,140 bytes) plus the repository LICENSE and the dataset
# description page used as license / schema evidence. Network I/O is curl
# only; Python only inspects what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_functions2019_invocations_per_minute_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-azure-functions-2019/1.0"

REPO="Azure/AzurePublicDataset"
TAG="dataset-functions-2019"
TRACE_NAME="azurefunctions_dataset2019_azurefunctions-dataset2019.tar.xz"
TRACE_URL="https://github.com/$REPO/releases/download/$TAG/$TRACE_NAME"
TRACE_BYTES=142968140
TRACE_SHA256="aff8b3ca7240a41a109e4ee598e0a96e45fcb92e7b8395ac19cb3748cd260d89"
LICENSE_URL="https://raw.githubusercontent.com/$REPO/master/LICENSE"
DOC_URL="https://raw.githubusercontent.com/$REPO/master/AzureFunctionsDataset2019.md"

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

# 2. Dataset description page: license sentence, download URL and schema.
doc_file="$DOWNLOAD_DIR/AzureFunctionsDataset2019.md"
small_get "$DOC_URL" "$doc_file" --max-filesize 200000
for needle in \
    "The data is made available and licensed under a [CC-BY Attribution License]" \
    "$TRACE_URL" \
    'invocations_per_function_md.anon.d[01-14].csv' \
    "|1 .. 1440 | 1440 fields, with the number of invocations of the function per each minute of the 24h period in the file" \
    "|Trigger | trigger for the function" \
    "The number of invocations is recorded after the functions execute"; do
  grep -qF "$needle" "$doc_file" || { echo "FATAL: description page lacks: $needle" >&2; exit 1; }
done
echo "doc_validation=ok bytes=$(stat -c %s "$doc_file")"

# 3. The archive. Always re-invoke curl on the stable github.com URL (the
#    release-assets redirect is signed and expires) and resume the .part.
#    The old Azure blob-storage URL answers 409 and is not used.
target="$DOWNLOAD_DIR/$TRACE_NAME"
if sha_ok "$target" "$TRACE_BYTES" "$TRACE_SHA256"; then
  echo "cache_hit $TRACE_NAME"
else
  rm -f "$target"
  attempt=0
  while :; do
    if [[ -f "$target.part" ]] && [[ "$(stat -c %s "$target.part")" -ge "$TRACE_BYTES" ]]; then
      if sha_ok "$target.part" "$TRACE_BYTES" "$TRACE_SHA256"; then
        break
      fi
      echo "discarding full-size or oversized .part with wrong sha256"
      rm -f "$target.part"
    fi
    attempt=$((attempt + 1))
    if (( attempt > 20 )); then
      echo "FATAL: giving up on $TRACE_NAME after 20 attempts" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetch attempt=$attempt have=$(stat -c %s "$target.part" 2>/dev/null || echo 0)/$TRACE_BYTES"
    curl --fail --silent --show-error --location \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$TRACE_URL" \
      || { echo "curl exit $? ; retrying"; sleep 10; }
  done
  mv "$target.part" "$target"
fi
sha_ok "$target" "$TRACE_BYTES" "$TRACE_SHA256" || { echo "FATAL: sha256 mismatch for $TRACE_NAME" >&2; exit 1; }

# 4. Semantic check: xz header/footer magic and a valid first tar member
#    (app_memory_percentiles.anon.d01.csv with the documented CSV header).
python3 -I - "$target" <<'PY'
import lzma
import sys

path = sys.argv[1]
with open(path, "rb") as handle:
    head = handle.read(1 << 20)
    handle.seek(-2, 2)
    tail = handle.read(2)
if head[:6] != b"\xfd7zXZ\x00" or tail != b"YZ":
    raise SystemExit("FATAL: not a complete xz stream")
dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
out = dec.decompress(head, max_length=1 << 20)
block = out[:512]
chk = int(block[148:156].rstrip(b"\0 ").strip() or b"0", 8)
if chk != sum(block[:148]) + 8 * 32 + sum(block[156:]):
    raise SystemExit("FATAL: first tar header checksum mismatch")
name = block[:100].split(b"\0", 1)[0]
if name != b"app_memory_percentiles.anon.d01.csv":
    raise SystemExit(f"FATAL: unexpected first tar member {name!r}")
first_line = out[512:512 + 400].split(b"\n", 1)[0]
if not first_line.startswith(b"HashOwner,HashApp,SampleCount,AverageAllocatedMb"):
    raise SystemExit(f"FATAL: unexpected first member header {first_line[:120]!r}")
print(f"archive_head_validation=ok first_member={name.decode()}")
PY
echo "file_validation=ok $TRACE_NAME bytes=$TRACE_BYTES sha256=$TRACE_SHA256"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
