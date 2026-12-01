#!/usr/bin/env bash
# Download the pinned commaSteeringControl AUDI_A3_3RD_GEN platform archive
# (one 189,985,909-byte ZIP of 3500 per-segment CSV members) and the pinned
# dataset card that carries the MIT license declaration.
#
# Validation: card SHA-256 and `license: mit` line; archive size, SHA-256
# (equal to the Hugging Face LFS oid), ZIP structure (3500 members, all named
# AUDI_A3_3RD_GEN/NNNNN.csv, all DEFLATE), and the CSV header of the first
# member.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_comma_steering_control_audi_a3_lateral_dynamics_f64"
REVISION="647fe063d1a955ed0acb3601c2e71e108fdce18b"
HF_REPO="https://huggingface.co/datasets/commaai/commaSteeringControl"
CARD_URL="$HF_REPO/raw/$REVISION/README.md"
CARD_BYTES=6369
CARD_SHA256="c193fb65aa72eb83e42eaeaf311664669e307877a9b69f62ae6ce2951994e562"
ZIP_URL="$HF_REPO/resolve/$REVISION/data/AUDI_A3_3RD_GEN.zip"
ZIP_NAME="AUDI_A3_3RD_GEN.zip"
ZIP_BYTES=189985909
ZIP_SHA256="5404ed37fdb336817338788af27ec8b10aab1ef1a7213e34c014f261df43265f"
ZIP_MEMBERS=3500
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-comma-steering-control/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$DOWNLOAD_DIR/README.md" "$DOWNLOAD_DIR/README.md.part" \
    "$DOWNLOAD_DIR/$ZIP_NAME" "$DOWNLOAD_DIR/$ZIP_NAME.part"
fi

# --- dataset card (license evidence) ---------------------------------------
card="$DOWNLOAD_DIR/README.md"
if [ ! -s "$card" ]; then
  rm -f "$card.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --max-filesize 1000000 --user-agent "$UA" \
    --output "$card.part" "$CARD_URL"
  mv "$card.part" "$card"
fi
actual_card_bytes="$(stat -c %s "$card")"
if [ "$actual_card_bytes" != "$CARD_BYTES" ]; then
  echo "FATAL: dataset card size $actual_card_bytes != $CARD_BYTES" >&2
  rm -f "$card"; exit 1
fi
if ! printf '%s  %s\n' "$CARD_SHA256" "$card" | sha256sum --check --status; then
  echo "FATAL: dataset card SHA-256 mismatch" >&2
  rm -f "$card"; exit 1
fi
if ! head -n 5 "$card" | grep -qx 'license: mit'; then
  echo "FATAL: dataset card front matter does not declare license: mit" >&2
  exit 1
fi
grep -q 'commaSteeringControl' "$card" || { echo "FATAL: card does not identify commaSteeringControl" >&2; exit 1; }
echo "card_validation=ok bytes=$CARD_BYTES sha256=$CARD_SHA256 license=mit"

# --- platform archive ------------------------------------------------------
archive="$DOWNLOAD_DIR/$ZIP_NAME"
if [ -s "$archive" ] && [ "$(stat -c %s "$archive")" = "$ZIP_BYTES" ]; then
  echo "cache_hit file=$ZIP_NAME bytes=$ZIP_BYTES"
else
  rm -f "$archive"
  if [ -f "$archive.part" ] && [ "$(stat -c %s "$archive.part")" -gt "$ZIP_BYTES" ]; then
    rm -f "$archive.part"
  fi
  attempt=0
  until curl --fail --silent --show-error --location \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((ZIP_BYTES + 4096))" --user-agent "$UA" \
      --output "$archive.part" "$ZIP_URL"; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 5 ]; then
      echo "FATAL: archive download failed after $attempt resumptions" >&2
      exit 1
    fi
    echo "resume attempt=$attempt partial_bytes=$(stat -c %s "$archive.part" 2>/dev/null || echo 0)"
    sleep 10
  done
  actual_zip_bytes="$(stat -c %s "$archive.part")"
  if [ "$actual_zip_bytes" != "$ZIP_BYTES" ]; then
    echo "FATAL: archive size $actual_zip_bytes != $ZIP_BYTES" >&2
    exit 1
  fi
  mv "$archive.part" "$archive"
fi

if ! printf '%s  %s\n' "$ZIP_SHA256" "$archive" | sha256sum --check --status; then
  echo "FATAL: archive SHA-256 mismatch; removing $ZIP_NAME" >&2
  rm -f "$archive"; exit 1
fi
echo "archive_sha256=ok sha256=$ZIP_SHA256"

python3 -I - "$archive" "$ZIP_MEMBERS" <<'PY'
import csv
import io
import re
import sys
import zipfile

path, expected = sys.argv[1], int(sys.argv[2])
header = ["vEgo", "aEgo", "steeringAngleDeg", "steeringPressed", "steer", "steerFiltered",
          "latActive", "roll", "t", "latAccelSteeringAngle", "latAccelDesired",
          "latAccelLocalizer", "epsFwVersion"]
with zipfile.ZipFile(path) as archive:
    infos = archive.infolist()
    if len(infos) != expected:
        raise SystemExit(f"FATAL: archive has {len(infos)} members, expected {expected}")
    names = [info.filename for info in infos]
    if len(set(names)) != len(names):
        raise SystemExit("FATAL: duplicate member names")
    for info in infos:
        if not re.fullmatch(r"AUDI_A3_3RD_GEN/\d{5}\.csv", info.filename):
            raise SystemExit(f"FATAL: unexpected member name {info.filename!r}")
        if info.compress_type != zipfile.ZIP_DEFLATED:
            raise SystemExit(f"FATAL: member {info.filename} is not DEFLATE")
    first = sorted(names)[0]
    text = archive.read(first).decode("utf-8")
    rows = list(csv.reader(io.StringIO(text)))
    if rows[0] != header:
        raise SystemExit(f"FATAL: unexpected CSV header in {first}: {rows[0]}")
    if len(rows) < 2:
        raise SystemExit(f"FATAL: {first} has no data rows")
print(f"zip_validation=ok members={expected} first={first} first_rows={len(rows) - 1}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
