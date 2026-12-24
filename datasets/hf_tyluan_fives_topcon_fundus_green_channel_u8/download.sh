#!/usr/bin/env bash
# Download the pinned FIVES test-split parquet (200 colour fundus photographs)
# from the Hugging Face mirror tyluan/FIVES at revision 78b64b74. The resolve
# URL redirects (302) to a short-lived signed xet CDN URL, so every attempt
# starts again from the resolve URL with -L; partial files resume with -C -.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_tyluan_fives_topcon_fundus_green_channel_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
UA="openzl-public-datasets-fives/1.0"
export PYTHONDONTWRITEBYTECODE=1

REVISION="78b64b74f6ed9baa533fcacbbe99bb7dcd41d517"
NAME="test-00000-of-00001.parquet"
URL="https://huggingface.co/datasets/tyluan/FIVES/resolve/$REVISION/data/$NAME"
BYTES=427415248
SHA256="6d2cfff93b642b0cf2baa79e5bdd048e32277540a27633b6191de6dd989dba4f"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$URL"

size_of() { stat -L -c %s "$1"; }
sha256_of() { sha256sum "$1" | awk '{print $1}'; }

# Shell pins must agree with scripts/fives_common.py.
python3 - "$SCRIPTS" "$URL" "$BYTES" "$SHA256" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import fives_common as C
if (sys.argv[2], int(sys.argv[3]), sys.argv[4]) != (C.PARQUET_URL, C.PARQUET_BYTES, C.PARQUET_SHA256):
    raise SystemExit("FATAL: download.sh pins disagree with scripts/fives_common.py")
print("pins_consistent=ok")
PY

dest="$DOWNLOAD_DIR/$NAME"
part="$dest.part"
if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$BYTES" ] && [ "$(sha256_of "$dest")" = "$SHA256" ]; then
  echo "cache_hit file=$NAME"
else
  rm -f "$dest"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$BYTES" ]; then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  attempt=0
  while :; do
    have=0
    [ -f "$part" ] && have="$(size_of "$part")"
    [ "$have" = "$BYTES" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 6 ]; then
      echo "FATAL: $NAME still incomplete after 6 attempts ($have of $BYTES bytes); re-run to resume" >&2
      exit 1
    fi
    echo "fetch file=$NAME have=$have attempt=$attempt"
    curl --fail --location --silent --show-error \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize $((BYTES + 1)) \
      --user-agent "$UA" --output "$part" "$URL" || { echo "curl exited non-zero (attempt $attempt)"; sleep 5; }
    if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$BYTES" ]; then
      echo "FATAL: $NAME grew past the pinned $BYTES bytes; upstream changed" >&2
      rm -f "$part"
      exit 1
    fi
  done
  got_sha="$(sha256_of "$part")"
  if [ "$got_sha" != "$SHA256" ]; then
    echo "FATAL: $NAME sha256 $got_sha != pinned $SHA256; removed" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$dest"
  echo "downloaded file=$NAME bytes=$BYTES sha256=$got_sha"
fi

# Semantic validation: PAR1 magic, footer schema (image{bytes,path}, mask,
# image_id), 200 rows in the pinned 46/46/46/46/16 row groups, supported
# codecs, and the first embedded PNG is 2048x2048 8-bit RGB non-interlaced.
if ! python3 "$SCRIPTS/fives_build.py" check-download "$dest"; then
  echo "FATAL: $NAME failed semantic validation; removed" >&2
  rm -f "$dest"
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID"
