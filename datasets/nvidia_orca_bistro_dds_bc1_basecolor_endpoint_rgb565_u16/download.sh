#!/usr/bin/env bash
# Fetch only the unique BC1 BaseColor DDS members (plus LICENSE.txt and
# README.txt) of the NVIDIA ORCA Amazon Lumberyard Bistro v5.2 ZIP by exact
# byte ranges. The archive URL is a short-lived (~30 min) __token__ redirect,
# so every request starts from https://developer.nvidia.com/bistro and the
# token is re-resolved before it expires or after any failed request.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nvidia_orca_bistro_dds_bc1_basecolor_endpoint_rgb565_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBERS_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/bistro_dds.py"

LANDING_URL="https://developer.nvidia.com/bistro"
ARCHIVE_PREFIX="https://developer.download.nvidia.com/assets/gameworks/downloads/secure/Graphics_Research_Tools/Bistro_v5_2.zip?__token__=exp="
ARCHIVE_BYTES=894377473
TAIL_BYTES=131072
CD_SHA256="6952523951fa66eeeb4d2d39c01a8a58c38969fdf97a1a14b18cd2b29a56ee14"
EXPECTED_MEMBERS=110   # 108 unique BC1 BaseColor textures + LICENSE.txt + README.txt
UA="openzl-public-datasets-bistro-bc1/1.0"

mkdir -p "$DOWNLOAD_DIR" "$MEMBERS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$PY" selftest

URL=""
URL_EXP=0

resolve_url() {
  local attempt headers eff len ctype
  headers="$DOWNLOAD_DIR/resolve.headers"
  for attempt in 1 2 3 4 5 6; do
    if eff="$(curl --silent --show-error --head --location --max-redirs 6 --max-time 90 \
        --retry 3 --retry-delay 5 --user-agent "$UA" --dump-header "$headers" \
        --output /dev/null --write-out '%{url_effective}' "$LANDING_URL")"; then
      len="$(tr -d '\r' < "$headers" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
      ctype="$(tr -d '\r' < "$headers" | awk 'tolower($1)=="content-type:"{v=$2} END{print v}')"
      case "$eff" in
        "$ARCHIVE_PREFIX"*)
          if [ "$len" = "$ARCHIVE_BYTES" ] && [ "$ctype" = "application/zip" ]; then
            URL="$eff"
            URL_EXP="$(printf '%s' "$eff" | sed -n 's/.*__token__=exp=\([0-9][0-9]*\)~.*/\1/p')"
            [ -n "$URL_EXP" ] || URL_EXP=$(( $(date +%s) + 600 ))
            echo "resolved token url exp=$URL_EXP (in $(( URL_EXP - $(date +%s) ))s)"
            return 0
          fi
          echo "FATAL: archive changed: content-length=$len content-type=$ctype (expected $ARCHIVE_BYTES application/zip)" >&2
          exit 1 ;;
        *) echo "resolve attempt $attempt: unexpected effective URL ${eff%%\?*}" >&2 ;;
      esac
    fi
    sleep $(( attempt * 10 ))
  done
  echo "FATAL: could not resolve the Bistro archive URL from $LANDING_URL" >&2
  exit 1
}

fresh_url() {
  if [ -z "$URL" ] || [ $(( URL_EXP - $(date +%s) )) -lt 300 ]; then
    resolve_url
  fi
}

# fetch_range START END OUT: exact byte range with token refresh on failure.
fetch_range() {
  local start="$1" end="$2" out="$3" want attempt got
  want=$(( end - start + 1 ))
  for attempt in 1 2 3 4 5 6; do
    fresh_url
    rm -f "$out.part"
    if curl --fail --silent --show-error --range "$start-$end" \
        --retry 3 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize $(( want + 4096 )) --user-agent "$UA" \
        --output "$out.part" "$URL"; then
      got="$(wc -c < "$out.part" | tr -d ' ')"
      if [ "$got" = "$want" ]; then
        return 0
      fi
      echo "range $start-$end: got $got bytes, expected $want" >&2
    fi
    URL=""   # force a new token (expired token answers 403)
    sleep $(( attempt * 5 ))
  done
  echo "FATAL: range $start-$end failed after retries" >&2
  exit 1
}

# 1) ZIP tail: EOCD + central directory, pinned by SHA-256.
TAIL="$DOWNLOAD_DIR/zip_tail.bin"
PLAN="$DOWNLOAD_DIR/plan.json"
PLAN_TSV="$DOWNLOAD_DIR/plan.tsv"
plan_ok() {
  python3 -I "$PY" plan --tail "$TAIL" --cd-sha256 "$CD_SHA256" \
    --extra Bistro_v5_2/LICENSE.txt --extra Bistro_v5_2/README.txt \
    --out "$PLAN" --tsv "$PLAN_TSV"
}
if [ "${FORCE_DOWNLOAD:-0}" = "1" ] || [ ! -s "$TAIL" ] || ! plan_ok; then
  fetch_range $(( ARCHIVE_BYTES - TAIL_BYTES )) $(( ARCHIVE_BYTES - 1 )) "$TAIL"
  mv "$TAIL.part" "$TAIL"
  plan_ok
fi
n_plan="$(wc -l < "$PLAN_TSV" | tr -d ' ')"
[ "$n_plan" = "$EXPECTED_MEMBERS" ] || { echo "FATAL: plan has $n_plan members, expected $EXPECTED_MEMBERS" >&2; exit 1; }

# 2) Members by exact range [local header, next local header).
fetched=0; cached=0
while IFS=$'\t' read -r -u 3 name start end; do
  final="$MEMBERS_DIR/$name.zipmember"
  if [ -s "$final" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && \
     python3 -I "$PY" member --plan "$PLAN" --name "$name" --file "$final" > /dev/null; then
    cached=$(( cached + 1 ))
    continue
  fi
  fetch_range "$start" "$end" "$final"
  python3 -I "$PY" member --plan "$PLAN" --name "$name" --file "$final.part"
  mv "$final.part" "$final"
  fetched=$(( fetched + 1 ))
done 3< "$PLAN_TSV"
echo "members fetched=$fetched cached=$cached"

# 3) License and README text from the archive itself.
python3 -I "$PY" member --plan "$PLAN" --name LICENSE.txt --file "$MEMBERS_DIR/LICENSE.txt.zipmember" \
  --inflate-to "$DOWNLOAD_DIR/LICENSE.txt"
python3 -I "$PY" member --plan "$PLAN" --name README.txt --file "$MEMBERS_DIR/README.txt.zipmember" \
  --inflate-to "$DOWNLOAD_DIR/README.txt"
head -n 1 "$DOWNLOAD_DIR/LICENSE.txt" | tr -d '\r' | grep -qx "Attribution 4.0 International" && \
  grep -q "Creative Commons Attribution 4.0 International Public License" "$DOWNLOAD_DIR/LICENSE.txt" || {
  echo "FATAL: archive LICENSE.txt is no longer CC BY 4.0" >&2; exit 1; }
grep -q "Amazon Lumberyard Bistro" "$DOWNLOAD_DIR/README.txt" || {
  echo "FATAL: archive README.txt does not identify Amazon Lumberyard Bistro" >&2; exit 1; }
echo "license=CC-BY-4.0 (archive LICENSE.txt)"

( cd "$MEMBERS_DIR" && sha256sum -- *.zipmember ) > "$DOWNLOAD_DIR/members.sha256"
total="$(du -cb "$TAIL" "$MEMBERS_DIR"/*.zipmember | tail -n 1 | cut -f1)"
echo "download_bytes=$total members=$(wc -l < "$DOWNLOAD_DIR/members.sha256" | tr -d ' ')"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
