#!/usr/bin/env bash
# Fetch pinned byte ranges of ANSSI's ASCADv2 raw STM32F303 power-trace HDF5
# files (data.gouv.fr dataset 'ascadv2', Licence Ouverte fr-lo).
# Each raw file is ~100 GB: only the 2,048-byte HDF5 header and one
# contiguous block of 25 trace rows (25,000,000 B) per file are fetched.
# Every response must be HTTP 206 with the exact Content-Range and the pinned
# ETag; a 200 full-body response is refused by --max-filesize before any body
# is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="anssi_ascadv2_stm32f303_raw_power_traces_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/ascadv2_traces.py"

API_URL="https://www.data.gouv.fr/api/1/datasets/5f86e69087bfce2a36bef1c4/"
CONTENT_LENGTH=100008602048
HEADER_BYTES=2048
CHUNK=5000000
UA="openzl-public-datasets-ascadv2/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PY" selftest

# 1. Dataset identity, license and resource list from the data.gouv.fr API.
api_json="$DOWNLOAD_DIR/dataset_api.json"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 5000000 \
  -A "$UA" -H "Accept: application/json" -o "$api_json.part" "$API_URL"
mv "$api_json.part" "$api_json"
python3 -I - "$api_json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if d.get("slug") != "ascadv2" or d.get("title") != "ASCADv2":
    raise SystemExit(f"unexpected dataset identity: {d.get('slug')!r} {d.get('title')!r}")
if d.get("license") != "fr-lo":
    raise SystemExit(f"license changed: {d.get('license')!r} (expected fr-lo)")
org = (d.get("organization") or {}).get("name", "")
if "Sécurité des Systèmes" not in org:
    raise SystemExit(f"unexpected publisher: {org!r}")
urls = {r.get("url") for r in d.get("resources", [])}
for i in range(1, 9):
    u = f"https://anssi.s3.sbg.io.cloud.ovh.net/ascadv2/ascadv2-stm32-conso-raw-traces{i}.h5"
    if u not in urls:
        raise SystemExit(f"resource {u} no longer listed")
desc = d.get("description", "")
if "STM32F303RCT7" not in desc or "set to zero" not in desc:
    raise SystemExit("description no longer names STM32F303RCT7 / the zeroed last trace")
print("api_validation=ok slug=ascadv2 license=fr-lo raw_resources=8")
PY

# ranged_get URL START END OUT ETAG: one ranged GET into OUT (replaced),
# accepted only as HTTP 206 with the exact Content-Range and pinned ETag.
ranged_get() {
  local url="$1" start="$2" end="$3" out="$4" etag="$5"
  local len=$((end - start + 1))
  rm -f "$out.tmp" "$out.hdr"
  local rc=0
  curl -fsSL --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((len + 1024)) -A "$UA" -r "$start-$end" \
      -D "$out.hdr" -o "$out.tmp" "$url" </dev/null || rc=$?
  if [ "$rc" -eq 63 ]; then
    # server ignored the range and announced a full ~100 GB body: refuse.
    rm -f "$out.tmp"; echo "FATAL: $url ignored range $start-$end (full body refused)" >&2; exit 1
  fi
  if [ "$rc" -ne 0 ]; then
    rm -f "$out.tmp"; return 1
  fi
  if ! tr -d '\r' < "$out.hdr" | grep -qE '^HTTP/[0-9.]+ 206'; then
    echo "FATAL: $url range $start-$end did not return HTTP 206" >&2; exit 1
  fi
  if ! tr -d '\r' < "$out.hdr" | grep -qiE "^content-range: bytes $start-$end/$CONTENT_LENGTH\$"; then
    echo "FATAL: $url Content-Range mismatch for $start-$end" >&2; exit 1
  fi
  if ! tr -d '\r' < "$out.hdr" | grep -qiF "etag: \"$etag\""; then
    echo "FATAL: $url ETag changed (expected $etag)" >&2; exit 1
  fi
  if [ "$(stat -c %s "$out.tmp")" -ne "$len" ]; then
    rm -f "$out.tmp"; return 1
  fi
  mv "$out.tmp" "$out"
  rm -f "$out.hdr"
}

receipt="$DOWNLOAD_DIR/range_receipt.tsv"
printf 'file\turl\tetag\tcontent_length\theader_sha256\tdata_address\tblock_start\tblock_end\tblock_sha256\n' > "$receipt.part"

while read -r idx url etag header_sha header_file block_file; do
  echo "--- traces$idx: $url"
  # 2. Liveness: one-byte range GET (-L), must be 206 with the pinned ETag.
  probe="$DOWNLOAD_DIR/.live$idx"
  ok=0
  for attempt in 1 2 3 4 5; do
    if ranged_get "$url" 0 0 "$probe" "$etag"; then ok=1; break; fi
    echo "liveness attempt $attempt failed; retrying"; sleep 10
  done
  [ "$ok" -eq 1 ] || { echo "FATAL: traces$idx not reachable" >&2; exit 1; }
  rm -f "$probe"

  # 3. HDF5 header (bytes 0..2047), pinned sha256, parsed and asserted.
  header="$DOWNLOAD_DIR/$header_file"
  if ! printf '%s  %s\n' "$header_sha" "$header" | sha256sum --check --status 2>/dev/null; then
    ok=0
    for attempt in 1 2 3 4 5; do
      if ranged_get "$url" 0 $((HEADER_BYTES - 1)) "$header" "$etag"; then ok=1; break; fi
      echo "header attempt $attempt failed; retrying"; sleep 10
    done
    [ "$ok" -eq 1 ] || { echo "FATAL: traces$idx header not fetched" >&2; exit 1; }
  fi
  address="$(python3 -I "$PY" check-header --file "$idx" --header "$header")"
  read -r bstart bend < <(python3 -I "$PY" block-range --address "$address")
  echo "traces$idx: /traces contiguous at $address; row block bytes $bstart-$bend"

  # 4. Row block, fetched as 5 MB sub-ranges appended to a .part file
  #    (resumable: a re-run continues after the last complete sub-range).
  block="$DOWNLOAD_DIR/$block_file"
  blen=$((bend - bstart + 1))
  if [ -s "$block" ] && [ "$(stat -c %s "$block")" -ne "$blen" ]; then
    echo "discarding wrong-sized cached block"; rm -f "$block"
  fi
  if [ ! -s "$block" ]; then
    part="$block.part"; touch "$part"
    failures=0
    while :; do
      have=$(stat -c %s "$part")
      if [ "$have" -gt "$blen" ] || [ $((have % CHUNK)) -ne 0 -a "$have" -ne "$blen" ]; then
        echo "FATAL: inconsistent partial block ($have B)" >&2; rm -f "$part"; exit 1
      fi
      [ "$have" -eq "$blen" ] && break
      cs=$((bstart + have)); ce=$((cs + CHUNK - 1)); [ "$ce" -gt "$bend" ] && ce=$bend
      if ranged_get "$url" "$cs" "$ce" "$part.chunk" "$etag"; then
        cat "$part.chunk" >> "$part"; rm -f "$part.chunk"
        echo "traces$idx: $((have + ce - cs + 1))/$blen B"
      else
        failures=$((failures + 1))
        [ "$failures" -gt 30 ] && { echo "FATAL: traces$idx block did not complete" >&2; exit 1; }
        echo "chunk $cs-$ce interrupted (failure $failures); retrying"; sleep 10
      fi
    done
    mv "$part" "$block"
  fi
  # 5. Semantic validation: 25 complete, non-zero, non-degenerate, distinct
  #    traces; sha256 checked against the pin once pinned.
  python3 -I "$PY" check-block --file "$idx" --block "$block"
  bsha="$(sha256sum "$block" | cut -d' ' -f1)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "traces$idx" "$url" "$etag" "$CONTENT_LENGTH" \
    "$header_sha" "$address" "$bstart" "$bend" "$bsha" >> "$receipt.part"
done < <(python3 -I "$PY" plan)
[ "$(wc -l < "$receipt.part")" -eq 9 ] || { echo "FATAL: receipt incomplete" >&2; exit 1; }
mv "$receipt.part" "$receipt"
cat "$receipt"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
