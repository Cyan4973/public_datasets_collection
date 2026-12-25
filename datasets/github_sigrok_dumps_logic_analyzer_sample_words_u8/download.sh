#!/usr/bin/env bash
# Download the pinned sigrok-dumps commit tarball from GitHub codeload and
# validate it against the pinned per-file git blob SHA-1 inventory (sources.tsv).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_sigrok_dumps_logic_analyzer_sample_words_u8"
COMMIT="0ad13477abc959d37fc9a5acbd23901c371c9c76"
TARBALL_URL="https://codeload.github.com/sigrokproject/sigrok-dumps/tar.gz/$COMMIT"
README_URL="https://raw.githubusercontent.com/sigrokproject/sigrok-dumps/$COMMIT/README"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TARBALL="$DOWNLOAD_DIR/sigrok-dumps-$COMMIT.tar.gz"
UA="openzl-public-datasets-sigrok-dumps/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

python3 -I "$RECIPE_DIR/scripts/srzip.py" selftest

# License text at the pinned commit (small file).
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 \
  --max-time 120 --user-agent "$UA" --output "$DOWNLOAD_DIR/README.part" "$README_URL"
mv "$DOWNLOAD_DIR/README.part" "$DOWNLOAD_DIR/README"
if ! tr -s ' \n' ' ' < "$DOWNLOAD_DIR/README" | grep -q "Unless noted otherwise, all dump files are hereby released into the public domain by their authors."; then
  echo "FATAL: public-domain dedication not found in pinned README" >&2
  exit 1
fi
echo "license_check=ok (public-domain dedication present)"

if [ -s "$TARBALL" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit tarball=$TARBALL"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$TARBALL" "$TARBALL.part"
  # codeload streams without Content-Length; -C - resumes when the server allows it.
  curl --fail --location --show-error --silent \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --max-filesize 1000000000 \
    -C - --user-agent "$UA" --output "$TARBALL.part" "$TARBALL_URL" || {
      # codeload may refuse ranged resume (416/200); restart once from scratch.
      echo "resume failed; restarting tarball download from byte 0"
      rm -f "$TARBALL.part"
      curl --fail --location --show-error --silent \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 1000000000 \
        --user-agent "$UA" --output "$TARBALL.part" "$TARBALL_URL"
    }
  gzip -t "$TARBALL.part"
  mv "$TARBALL.part" "$TARBALL"
fi

if ! python3 -I "$RECIPE_DIR/scripts/srzip.py" validate --tarball "$TARBALL" --sources "$RECIPE_DIR/sources.tsv"; then
  echo "FATAL: tarball failed semantic validation; removing it" >&2
  mv "$TARBALL" "$TARBALL.invalid"
  exit 1
fi

size="$(wc -c < "$TARBALL" | tr -d ' ')"
sha="$(sha256sum "$TARBALL" | cut -d' ' -f1)"
printf '{"commit": "%s", "url": "%s", "size_bytes": %s, "sha256": "%s"}\n' \
  "$COMMIT" "$TARBALL_URL" "$size" "$sha" > "$DOWNLOAD_DIR/tarball.json"
echo "tarball size_bytes=$size sha256=$sha (codeload gzip bytes are informational; content is pinned by git blob SHA-1s)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
