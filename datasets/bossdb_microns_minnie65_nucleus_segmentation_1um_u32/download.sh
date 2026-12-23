#!/usr/bin/env bash
# Fetch the MICrONS minnie65 nucleus segmentation info JSON and all 78 chunk
# objects of its 1024x1024x640 nm scale from the BossDB open-data bucket, plus
# the MICrONS Explorer licence and data-inventory pages used as evidence.
#
# The chunk objects are stored gzip-compressed and served with
# "Content-Encoding: gzip"; curl is run WITHOUT --compressed so the raw stored
# bytes are kept (their MD5 equals the single-part S3 ETag pinned in
# scripts/chunks.tsv). Python gunzips them at validate/build time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_microns_minnie65_nucleus_segmentation_1um_u32"
BASE="https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/nuclei"
SCALE_KEY="1024_1024_640"
INFO_URL="$BASE/info"
TERMS_URL="https://www.microns-explorer.org/terms-and-conditions"
MM3_URL="https://www.microns-explorer.org/cortical-mm3"
EXPECTED_INFO_SHA256="1fc264b6faea30dcc4e6f91d57fc65dc0515b1f412349d358d0b58451fd430c1"
TABLE="$RECIPE_DIR/scripts/chunks.tsv"
DL="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DL/$SCALE_KEY"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-microns-nuclei/1.0"

mkdir -p "$DL" "$CHUNK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# fetch_small URL OUT MAXBYTES [UA]; an empty UA keeps curl's default User-Agent.
# The microns-explorer.org front end answers 403 to non-default User-Agents
# (observed 2026-12-22), so the licence/inventory pages use curl's default.
fetch_small() {
  local url="$1" out="$2" maxbytes="$3" ua="${4-$UA}"
  local ua_args=()
  [ -n "$ua" ] && ua_args=(--user-agent "$ua")
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$maxbytes" \
    "${ua_args[@]}" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1) info JSON (pinned SHA-256)
if [ ! -s "$DL/info.json" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  fetch_small "$INFO_URL" "$DL/info.json" 1000000
fi
printf '%s  %s\n' "$EXPECTED_INFO_SHA256" "$DL/info.json" | sha256sum --check --status || {
  echo "FATAL: info.json SHA-256 mismatch (upstream info changed)" >&2; exit 1; }
echo "info_ok sha256=$EXPECTED_INFO_SHA256"

# 2) licence page and data-inventory page (dynamic pages: content-checked, not hash-pinned)
fetch_small "$TERMS_URL" "$DL/terms-and-conditions.html" 5000000 ""
fetch_small "$MM3_URL" "$DL/cortical-mm3.html" 5000000 ""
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
if re.search(r"Nucleus Segmentation .{0,400}minnie65: AWS Bucket: "
             r"precomputed://https://bossdb-open-data\.s3\.amazonaws\.com/iarpa_microns/minnie/minnie65/nuclei\b",
             mm3):
    print("inventory_ok: cortical-mm3 lists the BossDB minnie65/nuclei path under 'Nucleus Segmentation'")
else:
    print("WARNING: cortical-mm3 page wording changed; nucleus-segmentation label for minnie65/nuclei not re-confirmed")
PY

# 3) the 78 chunk objects of scale 1024_1024_640 (pinned size + MD5 each)
n=0
total=0
while IFS=$'\t' read -r key size md5; do
  [ "$key" = "key" ] && continue
  out="$CHUNK_DIR/$key.gz"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && printf '%s  %s\n' "$md5" "$out" | md5sum --check --status; then
    :
  else
    rm -f "$out" "$out.part"
    # No --compressed: keep the stored gzip bytes despite Content-Encoding: gzip.
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$BASE/$SCALE_KEY/$key"
    mv "$out.part" "$out"
  fi
  actual="$(wc -c < "$out" | tr -d ' ')"
  if [ "$actual" != "$size" ]; then
    echo "FATAL: $key size $actual != $size (was the payload transparently decompressed?)" >&2; exit 1
  fi
  printf '%s  %s\n' "$md5" "$out" | md5sum --check --status || {
    echo "FATAL: $key MD5 mismatch" >&2; exit 1; }
  n=$((n + 1))
  total=$((total + actual))
done < "$TABLE"
if [ "$n" != "78" ]; then
  echo "FATAL: expected 78 chunks, got $n" >&2; exit 1
fi
echo "chunks_ok n=$n bytes=$total"

# 4) semantic check: every chunk gunzips, has channel offset 1, a header table
#    matching its (clipped) geometry and in-range block references; two probe
#    sections decode.
python3 -I "$RECIPE_DIR/scripts/microns_nuclei.py" validate \
  --info "$DL/info.json" --chunk-dir "$CHUNK_DIR" --table "$TABLE"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
