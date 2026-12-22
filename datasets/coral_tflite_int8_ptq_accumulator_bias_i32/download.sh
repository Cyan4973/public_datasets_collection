#!/usr/bin/env bash
# Fetch the pinned int8 per-channel PTQ TFLite models from google-coral/test_data
# at commit 104342d2 (plus LICENSE and COPYRIGHT) and validate every payload.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="coral_tflite_int8_ptq_accumulator_bias_i32"
COMMIT="104342d2d3480b3e66203073dac24f4e2dbb4c41"
RAW_BASE="https://raw.githubusercontent.com/google-coral/test_data/$COMMIT"
LICENSE_SHA256="f9946796a8a5bd5981565142fa42e3b0cc36aef6f80e86beaf5905b3c0fef1b5"
COPYRIGHT_SHA256="ed11966e8384c477c89f13f1ef06f3d68a634efc6ea2f9b3f12f170ad7e62e87"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MODEL_DIR="$DOWNLOAD_DIR/models"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-coral-tflite-bias/1.0"

mkdir -p "$MODEL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch() {  # url output
  local url="$1" out="$2"
  curl --fail --location --silent --show-error --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# Repository license and third-party notice file, pinned by SHA-256.
for item in "LICENSE:$LICENSE_SHA256" "COPYRIGHT:$COPYRIGHT_SHA256"; do
  name="${item%%:*}"; sha="${item#*:}"; out="$DOWNLOAD_DIR/$name"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    rm -f "$out" "$out.part"
    fetch "$RAW_BASE/$name" "$out"
  fi
  printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $name" >&2; exit 1; }
done
grep -q "Apache License" "$DOWNLOAD_DIR/LICENSE" \
  && grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/LICENSE" \
  && grep -q "Licensed under the Apache License, Version 2.0" "$DOWNLOAD_DIR/LICENSE" || {
  echo "FATAL: LICENSE at pinned commit is not the Apache-2.0 text" >&2; exit 1; }
echo "license_ok=Apache-2.0 sha256=$LICENSE_SHA256"

# Models: sources.tsv pins path, exact size and git blob SHA-1.
tail -n +2 "$RECIPE_DIR/sources.tsv" | while IFS=$'\t' read -r path size blob; do
  [ -n "$path" ] || continue
  local_name="${path//\//__}"
  out="$MODEL_DIR/$local_name"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    echo "cache_hit $path"
  else
    if [ -s "$out" ]; then rm -f "$out"; fi
    # Resume a partial .part only if it is not larger than the pinned size.
    if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then rm -f "$out.part"; fi
    echo "fetch $path expected_bytes=$size"
    fetch "$RAW_BASE/$path" "$out"
  fi
done

# Semantic validation of every model file (size, git blob SHA-1, not an LFS
# pointer, TFL3 flatbuffer identifier); records SHA-256 for provenance.
python3 -I - "$RECIPE_DIR/sources.tsv" "$MODEL_DIR" "$DOWNLOAD_DIR/model_sha256.tsv" <<'PY'
import hashlib, sys
from pathlib import Path
sources, model_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
rows = [l.rstrip("\n").split("\t") for l in sources.read_text().splitlines()[1:] if l.strip()]
lines = ["path\tsize_bytes\tgit_blob_sha1\tsha256"]
total = 0
for path, size, blob in rows:
    f = model_dir / path.replace("/", "__")
    data = f.read_bytes()
    if data[:24].startswith(b"version https://git-lfs"):
        raise SystemExit(f"FATAL: {path} is a Git LFS pointer, not a model")
    if len(data) != int(size):
        raise SystemExit(f"FATAL: {path} size {len(data)} != pinned {size}")
    got = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    if got != blob:
        raise SystemExit(f"FATAL: {path} git blob sha1 {got} != pinned {blob}")
    if data[4:8] != b"TFL3":
        raise SystemExit(f"FATAL: {path} lacks the TFL3 flatbuffer identifier")
    sha = hashlib.sha256(data).hexdigest()
    lines.append(f"{path}\t{size}\t{blob}\t{sha}")
    total += len(data)
out.write_text("\n".join(lines) + "\n")
print(f"models_ok={len(rows)} model_bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
