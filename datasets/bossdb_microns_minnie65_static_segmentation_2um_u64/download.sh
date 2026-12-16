#!/usr/bin/env bash
# Fetch the MICrONS minnie65 v117 static segmentation info JSON and the single
# 2048x2048x2560 nm shard from the BossDB open-data bucket, plus the MICrONS
# Explorer licence and data-inventory pages used as evidence.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_microns_minnie65_static_segmentation_2um_u64"
BASE="https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/seg"
INFO_URL="$BASE/info"
SHARD_URL="$BASE/2048x2048x2560/0.shard"
TERMS_URL="https://www.microns-explorer.org/terms-and-conditions"
MM3_URL="https://www.microns-explorer.org/cortical-mm3"
EXPECTED_INFO_SHA256="fb4f1c9aa75121200e2e2df7fad2cc7e0850a0d6fec97c851bf7280fe0facc33"
EXPECTED_SHARD_BYTES=142371785
# S3 ETag of the single-part object (no "-N" suffix), i.e. its MD5.
EXPECTED_SHARD_MD5="04cb19e4fda3d67db5054f8ccbf0fb69"
EXPECTED_SHARD_SHA256="c09c0976231174259cdffdbc54dc3fc54422b8ba35e66ff6543d7834d6878d6e"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-microns-seg/1.0"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  local url="$1" out="$2" maxbytes="$3"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 180 --max-filesize "$maxbytes" \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1) info JSON (pinned SHA-256)
if [ ! -s "$DL/info.json" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  fetch_small "$INFO_URL" "$DL/info.json" 1000000
fi
printf '%s  %s\n' "$EXPECTED_INFO_SHA256" "$DL/info.json" | sha256sum --check --status || {
  echo "FATAL: info.json SHA-256 mismatch (upstream info changed)" >&2; exit 1; }
echo "info_ok sha256=$EXPECTED_INFO_SHA256"

# 2) licence page and data-inventory page (evidence; content-checked, not hash-pinned
#    because they are dynamic Squarespace pages)
fetch_small "$TERMS_URL" "$DL/terms-and-conditions.html" 5000000
fetch_small "$MM3_URL" "$DL/cortical-mm3.html" 5000000
python3 -I - "$DL/terms-and-conditions.html" "$DL/cortical-mm3.html" <<'PY'
import html, re, sys
def text(p):
    t = open(p, encoding="utf-8", errors="replace").read()
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)
terms = text(sys.argv[1])
if not re.search(r"making all the material on this website available under the Creative Commons "
                 r"Attribution 4\.0 International Public Licence", terms):
    raise SystemExit("FATAL: MICrONS terms page no longer carries the CC BY 4.0 grant")
print("license_ok=CC-BY-4.0")
mm3 = text(sys.argv[2])
m = re.search(r"Version 117 static segmentation Google bucket: \S+ AWS bucket: "
              r"precomputed://https://bossdb-open-data\.s3\.amazonaws\.com/iarpa_microns/minnie/minnie65/seg\b", mm3)
if m:
    print("version_label_ok: cortical-mm3 lists the BossDB minnie65/seg path as 'Version 117 static segmentation'")
else:
    print("WARNING: cortical-mm3 page wording changed; version-117 label for minnie65/seg not re-confirmed")
PY

# 3) the 2048x2048x2560 nm shard (resumable)
shard="$DL/0.shard"
if [ -s "$shard" ] && [ "$(wc -c < "$shard" | tr -d ' ')" = "$EXPECTED_SHARD_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$shard"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$shard" "$shard.part"
  echo "downloading url=$SHARD_URL expected_bytes=$EXPECTED_SHARD_BYTES"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$shard.part" "$SHARD_URL"
  mv "$shard.part" "$shard"
fi
actual="$(wc -c < "$shard" | tr -d ' ')"
if [ "$actual" != "$EXPECTED_SHARD_BYTES" ]; then
  echo "FATAL: shard size $actual != $EXPECTED_SHARD_BYTES" >&2; exit 1
fi
printf '%s  %s\n' "$EXPECTED_SHARD_MD5" "$shard" | md5sum --check --status || {
  echo "FATAL: shard MD5 mismatch" >&2; exit 1; }
printf '%s  %s\n' "$EXPECTED_SHARD_SHA256" "$shard" | sha256sum --check --status || {
  echo "FATAL: shard SHA-256 mismatch" >&2; exit 1; }
echo "shard_ok bytes=$actual md5=$EXPECTED_SHARD_MD5 sha256=$EXPECTED_SHARD_SHA256"

# 4) semantic check: shard index, minishard index, chunk-id grid, probe-chunk decode
python3 -I "$RECIPE_DIR/scripts/microns_seg.py" validate-shard --info "$DL/info.json" --shard "$shard"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
