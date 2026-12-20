#!/usr/bin/env bash
# Fetch the Fish Tree of Life ATA chronogram distribution (actinopt_full.trees.xz)
# plus the two license pages, and validate size, checksum, xz integrity, Newick
# structure, and the CC0 dedication text.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fishtreeoflife_ata_chronogram_branch_length_f64"
BASE_URL="https://fishtreeoflife.org"
TREES_URL="$BASE_URL/downloads/actinopt_full.trees.xz"
EXPECTED_BYTES=34747684
# Pinned from the first driver download (no upstream checksum is published).
# Empty means trust-on-first-use: the hash is computed, logged and stored.
EXPECTED_SHA256="1dce6587bb33f341dc68f6356c447679387fe5c2785515b64a3b2be955ccdafe"
EXPECTED_TREES=100
EXPECTED_LENGTHS_PER_TREE=63030
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-fishtree/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. License evidence pages (small; refreshed every run).
fetch_page() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 2000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
  echo "fetched url=$url bytes=$(wc -c < "$out" | tr -d ' ')"
}
fetch_page "$BASE_URL/downloads/" "$DOWNLOAD_DIR/downloads.html"
fetch_page "$BASE_URL/about/" "$DOWNLOAD_DIR/about.html"

python3 -I - "$DOWNLOAD_DIR/downloads.html" "$DOWNLOAD_DIR/about.html" <<'PY'
import html
import re
import sys

def norm(path):
    t = open(path, encoding="utf-8", errors="replace").read()
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t))

downloads, about = norm(sys.argv[1]), norm(sys.argv[2])
checks = [
    ("downloads", downloads, r"All data on this page are released under the CC0 1\.0 Universal public domain dedication"),
    ("downloads", downloads, r"actinopt_full\.trees\.xz|all-taxon assembled"),
    ("about", about, r"phylogenies.{0,200}released under the Creative Commons CC0 1\.0 Universal public domain dedication"),
    ("about", about, r"including the enhanced ATA trees"),
]
for page, text, pattern in checks:
    if not re.search(pattern, text, flags=re.I | re.S):
        raise SystemExit(f"FATAL: {page} page lacks expected text /{pattern}/")
print("license_text_ok=1 license=CC0-1.0")
PY

# 2. The tree distribution (resumable).
archive="$DOWNLOAD_DIR/actinopt_full.trees.xz"
if [ -s "$archive" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$archive"
else
  rm -f "$archive"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$archive.part"; fi
  if [ -f "$archive.part" ] && [ "$(wc -c < "$archive.part" | tr -d ' ')" -gt "$EXPECTED_BYTES" ]; then
    echo "discarding oversized partial file"
    rm -f "$archive.part"
  fi
  echo "downloading url=$TREES_URL expected_bytes=$EXPECTED_BYTES"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$archive.part" "$TREES_URL"
  mv "$archive.part" "$archive"
fi

actual_bytes="$(wc -c < "$archive" | tr -d ' ')"
if [ "$actual_bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: size mismatch expected=$EXPECTED_BYTES actual=$actual_bytes (upstream re-published?)" >&2
  mv "$archive" "$archive.rejected"
  exit 1
fi
actual_sha256="$(sha256sum "$archive" | cut -d' ' -f1)"
echo "archive_sha256=$actual_sha256"
if [ -n "$EXPECTED_SHA256" ]; then
  if [ "$actual_sha256" != "$EXPECTED_SHA256" ]; then
    echo "FATAL: SHA-256 mismatch expected=$EXPECTED_SHA256 actual=$actual_sha256" >&2
    mv "$archive" "$archive.rejected"
    exit 1
  fi
  echo "sha256_pinned_match=1"
else
  echo "WARNING: EXPECTED_SHA256 not pinned yet; recording trust-on-first-use hash"
fi
printf '%s  %s\n' "$actual_sha256" "actinopt_full.trees.xz" > "$archive.sha256"

# 3. Semantic validation: xz integrity (full decode) and Newick tree shape.
python3 -I - "$archive" "$EXPECTED_TREES" "$EXPECTED_LENGTHS_PER_TREE" <<'PY'
import lzma
import sys

path, want_trees, want_len = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
trees = 0
colons = 0
first = None
tail = b""
with lzma.open(path, "rb") as fh:
    while True:
        chunk = fh.read(1 << 22)
        if not chunk:
            break
        if first is None:
            first = chunk[:1]
        parts = chunk.split(b";")
        for j, part in enumerate(parts):
            colons += part.count(b":")
            if j < len(parts) - 1:
                if colons != want_len:
                    raise SystemExit(f"FATAL: tree {trees + 1} has {colons} branch lengths, expected {want_len}")
                trees += 1
                colons = 0
        tail = parts[-1]
if first != b"(":
    raise SystemExit("FATAL: payload is not Newick text")
if tail.strip() or colons:
    raise SystemExit("FATAL: trailing text after the last tree")
if trees != want_trees:
    raise SystemExit(f"FATAL: {trees} trees, expected {want_trees}")
print(f"newick_ok=1 trees={trees} lengths_per_tree={want_len}")
PY

echo "archive_validation=ok bytes=$actual_bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
