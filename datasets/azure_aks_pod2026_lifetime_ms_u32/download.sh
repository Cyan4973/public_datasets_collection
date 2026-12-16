#!/usr/bin/env bash
# Download the pinned Azure Pod Trace 2026 archive (one 1,756,175,802-byte
# GitHub release asset) plus the small documentation files that carry its
# license, schema and published checksum. Network I/O is curl only; Python
# only parses what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_aks_pod2026_lifetime_ms_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-azure-pods2026/1.0"

REPO="Azure/AzurePublicDataset"
TAG="dataset-pods-2026"
RELEASE_API="https://api.github.com/repos/$REPO/releases/tags/$TAG"
RELEASE_BASE="https://github.com/$REPO/releases/download/$TAG"
RAW="https://raw.githubusercontent.com/$REPO/master"

ARCHIVE_NAME="AzurePodDataset2026.tar.gz"
ARCHIVE_BYTES=1756175802
ARCHIVE_SHA256="950386a6017c8ae855fa6010e13d6fc7e5edf2fde9555e1724f7aeddb4acfe8d"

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

need() {  # file fixed-string description
  grep -qF -- "$2" "$1" || { echo "FATAL: $(basename "$1") lacks $3" >&2; exit 1; }
}

# 1. License and dataset documentation (content-checked, not hash-pinned, so
#    a cosmetic edit upstream does not break the recipe).
small_get "$RAW/LICENSE" "$DOWNLOAD_DIR/LICENSE" --max-filesize 200000
need "$DOWNLOAD_DIR/LICENSE" "Attribution 4.0 International" "the CC BY 4.0 title"
need "$DOWNLOAD_DIR/LICENSE" "Creative Commons Attribution 4.0 International Public License" "the CC BY 4.0 legal code"
echo "license_validation=ok CC-BY-4.0"

small_get "$RAW/AzurePodDataset2026.md" "$DOWNLOAD_DIR/AzurePodDataset2026.md" --max-filesize 500000
need "$DOWNLOAD_DIR/AzurePodDataset2026.md" "Creative Commons Attribution 4.0 license" "the dataset license statement"
need "$DOWNLOAD_DIR/AzurePodDataset2026.md" "85,570,448" "the record count"
need "$DOWNLOAD_DIR/AzurePodDataset2026.md" "19,768,534" "the missing-deletion count"
need "$DOWNLOAD_DIR/AzurePodDataset2026.md" "1,756,175,802" "the archive size"
echo "dataset_page_validation=ok"

small_get "$RAW/analysis/AzurePods2026/SHA256SUMS" "$DOWNLOAD_DIR/SHA256SUMS" --max-filesize 10000
need "$DOWNLOAD_DIR/SHA256SUMS" "$ARCHIVE_SHA256  $ARCHIVE_NAME" "the pinned archive sha256"
echo "published_checksum=ok $ARCHIVE_SHA256"

small_get "$RAW/analysis/AzurePods2026/schema.json" "$DOWNLOAD_DIR/schema.json" --max-filesize 200000
python3 -I - "$DOWNLOAD_DIR/schema.json" <<'PY'
import json
import sys

schema = json.load(open(sys.argv[1], encoding="utf-8"))
cols = {c["name"]: c for c in schema["columns"]}
names = [c["name"] for c in schema["columns"]]
if names[3:5] != ["created_time", "deleted_time"]:
    raise SystemExit(f"FATAL: schema column order changed: {names}")
if cols["created_time"]["type"] != "int64" or cols["created_time"]["nullable"]:
    raise SystemExit("FATAL: created_time is no longer non-null int64")
if cols["deleted_time"]["type"] != "int64" or not cols["deleted_time"]["nullable"]:
    raise SystemExit("FATAL: deleted_time is no longer nullable int64")
if "milliseconds" not in cols["created_time"]["unit"] or "milliseconds" not in cols["deleted_time"]["unit"]:
    raise SystemExit("FATAL: time unit is no longer milliseconds")
if schema.get("shard_window_ms") != 900000 or schema.get("missing_value") != "":
    raise SystemExit("FATAL: shard window / missing-value convention changed")
print(f"schema_validation=ok columns={len(names)}")
PY

# 2. Release metadata, best effort (anonymous GitHub API is rate limited;
#    the pinned size and sha256 are authoritative either way).
if small_get "$RELEASE_API" "$DOWNLOAD_DIR/release_$TAG.json" --max-filesize 5000000 \
    --header "Accept: application/vnd.github+json"; then
  python3 -I - "$DOWNLOAD_DIR/release_$TAG.json" "$TAG" "$ARCHIVE_NAME" "$ARCHIVE_BYTES" "$ARCHIVE_SHA256" <<'PY' \
    || { echo "FATAL: release metadata contradicts pins" >&2; exit 1; }
import json
import sys

rel = json.load(open(sys.argv[1], encoding="utf-8"))
if rel.get("tag_name") != sys.argv[2]:
    raise SystemExit(f"unexpected tag {rel.get('tag_name')!r}")
asset = {a.get("name"): a for a in rel.get("assets", [])}.get(sys.argv[3])
if asset is None:
    raise SystemExit("release lacks the archive asset")
if int(asset.get("size") or -1) != int(sys.argv[4]):
    raise SystemExit(f"asset size changed: {asset.get('size')}")
digest = str(asset.get("digest") or "")
if digest and digest != f"sha256:{sys.argv[5]}":
    raise SystemExit(f"asset digest changed: {digest}")
print(f"release_validation=ok tag={rel['tag_name']} id={rel.get('id')} digest={digest or 'n/a'}")
PY
else
  echo "WARN: release API unavailable; relying on pinned size and sha256"
  rm -f "$DOWNLOAD_DIR/release_$TAG.json.part"
fi

# 3. The archive. Always re-invoke curl on the stable github.com URL (the
#    release-assets redirect is signed and expires) and resume the .part.
target="$DOWNLOAD_DIR/$ARCHIVE_NAME"
if sha_ok "$target" "$ARCHIVE_BYTES" "$ARCHIVE_SHA256"; then
  echo "cache_hit $ARCHIVE_NAME"
else
  if [[ -f "$target" ]]; then mv "$target" "$target.part"; fi
  attempt=0
  while :; do
    have=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
    if (( have >= ARCHIVE_BYTES )); then
      if sha_ok "$target.part" "$ARCHIVE_BYTES" "$ARCHIVE_SHA256"; then
        break
      fi
      echo "discarding full-size or oversized .part with wrong sha256"
      rm -f "$target.part"
      have=0
    fi
    attempt=$((attempt + 1))
    if (( attempt > 30 )); then
      echo "FATAL: giving up on $ARCHIVE_NAME after 30 attempts" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetch attempt=$attempt have=$have/$ARCHIVE_BYTES"
    curl --fail --silent --show-error --location \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$RELEASE_BASE/$ARCHIVE_NAME" \
      || { echo "curl exit $? for $ARCHIVE_NAME; retrying"; sleep 10; }
  done
  mv "$target.part" "$target"
fi
sha_ok "$target" "$ARCHIVE_BYTES" "$ARCHIVE_SHA256" || { echo "FATAL: archive sha256 mismatch" >&2; exit 1; }
echo "archive_checksum=ok bytes=$ARCHIVE_BYTES sha256=$ARCHIVE_SHA256"

# 4. Semantic check of the archive head: the first members must be README.md,
#    manifest.json (672 shards, 85,570,448 rows) and part_0000.csv with the
#    documented header.
python3 -I - "$target" <<'PY'
import json
import sys
import zlib

with open(sys.argv[1], "rb") as fh:
    raw = fh.read(4 << 20)
data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
off = 0
names = []
manifest = None
while len(names) < 3:
    h = data[off:off + 512]
    name = h[:100].rstrip(b"\0").decode()
    size = int(h[124:136].rstrip(b"\0 ").strip(), 8)
    body = data[off + 512: off + 512 + size]
    names.append(name)
    if name == "manifest.json":
        manifest = json.loads(body)
    if name == "part_0000.csv":
        first = body.split(b"\n", 1)[0].decode()
    off += 512 + (size + 511) // 512 * 512
if names != ["README.md", "manifest.json", "part_0000.csv"]:
    raise SystemExit(f"FATAL: unexpected leading members {names}")
if len(manifest["files"]) != 672 or manifest["row_statistics"]["rows"] != 85570448 \
        or manifest["row_statistics"]["missing_deletion"] != 19768534:
    raise SystemExit("FATAL: archive manifest.json totals changed")
if not first.startswith("invocation_id,customer_id,container_group_id,created_time,deleted_time,"):
    raise SystemExit(f"FATAL: unexpected part_0000.csv header {first!r}")
print(f"archive_head_validation=ok members={names} shards={len(manifest['files'])}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
