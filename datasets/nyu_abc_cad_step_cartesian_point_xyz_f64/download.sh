#!/usr/bin/env bash
# Download the pinned ABC Dataset chunk 0032 STEP archive (NYU Faculty Digital
# Archive, MIT License) plus two small provenance documents.
#
# The NYU DSpace server ignores HTTP Range requests (a one-byte range GET
# returns the whole body with HTTP 200), so `curl -C -` cannot resume. Each
# attempt is therefore a fresh full GET into a .part file, bounded by a stall
# timeout (--speed-limit/--speed-time) rather than a hard --max-time. The
# payload is accepted only after exact size, 7z signature, pinned SHA-256 and
# the MD5 published by the ABC project all match.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nyu_abc_cad_step_cartesian_point_xyz_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-abc-step/1.0"

ARCHIVE_URL="https://archive.nyu.edu/retrieve/88755/abc_0032_step_v00.7z"
ARCHIVE_NAME="abc_0032_step_v00.7z"
EXPECTED_BYTES=981130031
EXPECTED_SHA256="fad11429a20048a19742b7d0bd040a7121c9b1bc28cd70122768c6f1c03962d2"
EXPECTED_MD5="12e4eb54b8a0b64af9bf725b37076ae8"
HANDLE_URL="https://archive.nyu.edu/handle/2451/44349?show=full"
MD5_LIST_URL="https://deep-geometry.github.io/abc-dataset/data/md5.yml"
MAX_ATTEMPTS="${ABC_MAX_ATTEMPTS:-6}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1. Provenance: item record (rights field) and the ABC project's MD5 list.
fetch_small "$HANDLE_URL" "$DOWNLOAD_DIR/handle_2451_44349.html"
fetch_small "$MD5_LIST_URL" "$DOWNLOAD_DIR/abc_md5.yml"
python3 -I - "$DOWNLOAD_DIR/handle_2451_44349.html" "$DOWNLOAD_DIR/abc_md5.yml" "$ARCHIVE_NAME" "$EXPECTED_MD5" <<'PY'
import html
import re
import sys

page = open(sys.argv[1], encoding="utf-8", errors="replace").read()
md5_list = open(sys.argv[2], encoding="utf-8", errors="replace").read()
name, md5 = sys.argv[3], sys.argv[4]
# DSpace encodes spaces in metadata values as "&#x20;"; unescape before matching.
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))
for needle in ("ABC Dataset Chunk 0032", "MIT License", name):
    if needle not in text:
        raise SystemExit(f"FATAL: item record lacks expected text {needle!r}")
if "released under the MIT License" not in text:
    raise SystemExit("FATAL: item record lacks the MIT release statement")
m = re.search(rf"^{re.escape(name)}:\s*([0-9a-f]{{32}})\s*$", md5_list, flags=re.MULTILINE)
if not m or m.group(1) != md5:
    raise SystemExit(f"FATAL: ABC md5.yml entry for {name} does not match pinned {md5}")
print(f"provenance_ok item=hdl:2451/44349 rights='MIT License' published_md5={m.group(1)}")
PY

archive="$DOWNLOAD_DIR/$ARCHIVE_NAME"

validate_archive() {
  local f="$1" size magic
  size="$(stat -c %s "$f")"
  if [ "$size" != "$EXPECTED_BYTES" ]; then
    echo "archive size mismatch: expected=$EXPECTED_BYTES actual=$size"
    return 1
  fi
  magic="$(head -c 6 "$f" | od -An -tx1 | tr -d ' \n')"
  if [ "$magic" != "377abcaf271c" ]; then
    echo "archive is not a 7z container (magic=$magic)"
    return 1
  fi
  if ! printf '%s  %s\n' "$EXPECTED_SHA256" "$f" | sha256sum --check --status; then
    echo "archive SHA-256 mismatch"
    return 1
  fi
  if ! printf '%s  %s\n' "$EXPECTED_MD5" "$f" | md5sum --check --status; then
    echo "archive MD5 mismatch (ABC md5.yml)"
    return 1
  fi
  return 0
}

if [ -f "$archive" ] && validate_archive "$archive"; then
  echo "cache_hit path=$archive"
else
  rm -f "$archive"
  attempt=1
  while :; do
    # No resume: the server ignores Range, so every attempt restarts at byte 0.
    rm -f "$archive.part"
    echo "[$(date -Is)] attempt $attempt/$MAX_ATTEMPTS GET $ARCHIVE_URL (expect $EXPECTED_BYTES bytes)"
    if curl --fail --location --silent --show-error \
        --speed-limit 1024 --speed-time 180 --connect-timeout 60 \
        --user-agent "$UA" --output "$archive.part" "$ARCHIVE_URL"; then
      if validate_archive "$archive.part"; then
        mv "$archive.part" "$archive"
        break
      fi
      echo "attempt $attempt: payload failed validation"
    else
      echo "attempt $attempt: curl exit $?"
    fi
    if [ "$attempt" -ge "$MAX_ATTEMPTS" ]; then
      rm -f "$archive.part"
      echo "FATAL: archive download failed after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    sleep $((attempt * 15))
  done
fi

# Structural check: the 7z must list exactly 10,000 model STEP files.
members="$(bsdtar -tf "$archive" | grep -cE '^[0-9]{8}/[0-9]{8}_[0-9a-f]{24}_step_[0-9]{3}\.step$' || true)"
if [ "$members" != "10000" ]; then
  echo "FATAL: expected 10000 STEP members, found $members" >&2
  exit 1
fi
echo "archive_validation=ok bytes=$EXPECTED_BYTES sha256=$EXPECTED_SHA256 md5=$EXPECTED_MD5 step_members=$members"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
