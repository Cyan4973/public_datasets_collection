#!/usr/bin/env bash
# Download the pinned Azure Functions Blob Access Trace 2020 (one single-stream
# bzip2 CSV, 900,450,549 bytes) plus the repository LICENSE and the dataset
# description page used as license / schema evidence. Network I/O is curl
# only; Python only inspects what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_functions_blob2020_blob_bytes_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-azure-functions-blob2020/1.0"

REPO="Azure/AzurePublicDataset"
TAG="dataset-functions-blob-2020"
TRACE_NAME="azurefunctions_dataset2020_azurefunctions-accesses-2020.csv.bz2"
TRACE_URL="https://github.com/$REPO/releases/download/$TAG/$TRACE_NAME"
TRACE_BYTES=900450549
TRACE_SHA256="5f8fc581d14d55f114b3f7bdc159bc7a22294e8053ad9d871f188cf4f146454b"
LICENSE_URL="https://raw.githubusercontent.com/$REPO/master/LICENSE"
DOC_URL="https://raw.githubusercontent.com/$REPO/master/AzureFunctionsBlobDataset2020.md"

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
doc_file="$DOWNLOAD_DIR/AzureFunctionsBlobDataset2020.md"
small_get "$DOC_URL" "$doc_file" --max-filesize 200000
for needle in \
    "The data is made available and licensed under a [CC-BY Attribution License]" \
    "$TRACE_URL" \
    "| BlobBytes | Number of bytes of the blob |" \
    "| Timestamp | Access time in milliseconds since 1970 |" \
    "| AnonRegion | Unique id for the region"; do
  grep -qF "$needle" "$doc_file" || { echo "FATAL: description page lacks: $needle" >&2; exit 1; }
done
echo "doc_validation=ok bytes=$(stat -c %s "$doc_file")"

# 3. The trace itself. Always re-invoke curl on the stable github.com URL (the
#    release-assets redirect is signed and expires) and resume the .part.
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

# 4. Semantic check: bzip2 magic, exact CSV header, and well-formed first rows.
python3 -I - "$target" <<'PY'
import bz2
import sys

EXPECTED = (b"Timestamp,AnonRegion,AnonUserId,AnonAppName,AnonFunctionInvocationId,"
            b"AnonBlobName,BlobType,AnonBlobETag,BlobBytes,Read,Write")
with open(sys.argv[1], "rb") as handle:
    raw = handle.read(1 << 20)
if raw[:3] != b"BZh":
    raise SystemExit("FATAL: not a bzip2 stream")
text = bz2.BZ2Decompressor().decompress(raw)
lines = text.split(b"\n")
if lines[0].rstrip(b"\r") != EXPECTED:
    raise SystemExit(f"FATAL: unexpected CSV header {lines[0][:200]!r}")
rows = 0
for line in lines[1:-1]:
    fields = line.rstrip(b"\r").split(b",")
    if len(fields) < 11 or fields[-2] not in (b"True", b"False") or fields[-1] not in (b"True", b"False"):
        raise SystemExit(f"FATAL: malformed row {line[:200]!r}")
    ts = int(fields[0])
    if not 1606089600000 <= ts < 1607299200000:
        raise SystemExit(f"FATAL: timestamp outside 2020-11-23..2020-12-06: {ts}")
    value = float(fields[-3])
    if value < 0 or value != int(value):
        raise SystemExit(f"FATAL: BlobBytes not a non-negative integer: {fields[-3]!r}")
    rows += 1
if rows < 10000:
    raise SystemExit(f"FATAL: only {rows} rows in the first MiB")
print(f"trace_header_validation=ok head_rows={rows}")
PY
echo "file_validation=ok $TRACE_NAME bytes=$TRACE_BYTES sha256=$TRACE_SHA256"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
