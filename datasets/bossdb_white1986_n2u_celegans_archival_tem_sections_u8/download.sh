#!/usr/bin/env bash
# Fetch the pinned inputs of bossdb_white1986_n2u_celegans_archival_tem_sections_u8:
#  - info JSON of the BossDB Neuroglancer layer white1986/n2u/em (SHA-256 pinned)
#  - the DataCite record of DOI 10.60533/boss-1986-745j (licence evidence, content-checked)
#  - 490 native-scale (1_1_50) chunk objects = 14 sections x the 7x5 grid of
#    2048x2048x1 chunks, kept as the stored gzip bytes and checked against the
#    pinned size and MD5 (S3 ETag) in scripts/chunks.tsv; then every chunk is
#    gunzipped once and must decode to exactly w*h bytes for its key range.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_white1986_n2u_celegans_archival_tem_sections_u8"
LAYER="https://bossdb-open-data.s3.amazonaws.com/white1986/n2u/em"
SCALE_KEY="1_1_50"
INFO_SHA256="d0c62487ceba4aee60784f9d5565d8e8d082f5eaf64321511f465199b0e16c8f"
DATACITE_URL="https://api.datacite.org/dois/10.60533/boss-1986-745j"
TABLE="$RECIPE_DIR/scripts/chunks.tsv"
DL="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DL/$SCALE_KEY"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${JOBS:-4}"

mkdir -p "$DL" "$CHUNK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 2000000 --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1) layer info (pinned)
if [ ! -s "$DL/info.json" ] || ! printf '%s  %s\n' "$INFO_SHA256" "$DL/info.json" | sha256sum --check --status; then
  fetch_small "$LAYER/info" "$DL/info.json"
fi
printf '%s  %s\n' "$INFO_SHA256" "$DL/info.json" | sha256sum --check --status || {
  echo "FATAL: info.json SHA-256 mismatch (layer metadata changed upstream)" >&2; exit 1; }
python3 -I - "$DL/info.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
s = d["scales"][0]
assert d["data_type"] == "uint8" and d["num_channels"] == 1 and d["type"] == "image", "unexpected layer type"
assert s["key"] == "1_1_50" and s["encoding"] == "raw", "unexpected scale 0"
assert s["size"] == [12830, 8346, 303] and s["chunk_sizes"] == [[2048, 2048, 1]] and s["voxel_offset"] == [0, 0, 0]
print("info_ok uint8 raw 12830x8346x303 chunk 2048x2048x1")
PY

# 2) licence evidence: DataCite record for the BossDB project DOI
fetch_small "$DATACITE_URL" "$DL/datacite_boss-1986-745j.json"
python3 -I - "$DL/datacite_boss-1986-745j.json" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["data"]["attributes"]
assert a["doi"].lower() == "10.60533/boss-1986-745j", a["doi"]
assert "white1986" in a["url"], a["url"]
ids = {r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])}
if "cc-by-4.0" not in ids:
    raise SystemExit(f"FATAL: DataCite rightsList no longer states CC BY 4.0: {a.get('rightsList')}")
print("license_ok=CC-BY-4.0 title=%r" % a["titles"][0]["title"])
PY

# 3) chunk objects (pinned stored size + MD5)
n_expected="$(grep -vc '^key' "$TABLE")"
[ "$n_expected" = "490" ] || { echo "FATAL: chunk table has $n_expected rows, expected 490" >&2; exit 1; }
echo "fetching $n_expected chunks with $JOBS parallel jobs"
grep -v '^key' "$TABLE" | \
  xargs -P "$JOBS" -L 1 bash "$RECIPE_DIR/scripts/fetch_chunk.sh" "$LAYER/$SCALE_KEY" "$CHUNK_DIR"
n=0
n_raw=0
while IFS=$'\t' read -r key size md5; do
  [ "$key" = "key" ] && continue
  f="$CHUNK_DIR/$key.gz"
  if [ -e "$f" ]; then
    [ "$(wc -c < "$f" | tr -d ' ')" = "$size" ] || { echo "FATAL: $key size mismatch" >&2; exit 1; }
    printf '%s  %s\n' "$md5" "$f" | md5sum --check --status || { echo "FATAL: $key MD5 mismatch" >&2; exit 1; }
  else
    want="$(python3 -I "$RECIPE_DIR/scripts/n2u_sections.py" decoded-size "$key")"
    [ "$(wc -c < "$CHUNK_DIR/$key.raw" | tr -d ' ')" = "$want" ] || { echo "FATAL: $key missing or bad decoded size" >&2; exit 1; }
    n_raw=$((n_raw + 1))
  fi
  n=$((n + 1))
done < "$TABLE"
echo "chunks_ok n=$n stored_gzip_md5_checked=$((n - n_raw)) decoded_fallback=$n_raw"

# 4) semantic check: every chunk decodes to exactly w*h bytes; record the
#    SHA-256 of each decoded chunk (re-checked by verify.sh)
python3 -I "$RECIPE_DIR/scripts/n2u_sections.py" validate --table "$TABLE" --chunk-dir "$CHUNK_DIR" \
  --sha-out "$DL/chunk_decoded_sha256.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
