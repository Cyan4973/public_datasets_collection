#!/usr/bin/env bash
# Fetch the 656 pinned DSEC disparity_event PNG members by exact ZIP byte range
# (local file header + DEFLATE payload) instead of the 3.27 GB of whole zips.
# Every member is inflated and checked against the pinned central-directory
# CRC32 and uncompressed size and must be a 640x480 16-bit grayscale PNG.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="dsec_lidar_gt_event_disparity_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MEMBERS_TSV="$RECIPE_DIR/members.tsv"
MEMBERS_SHA256="91075516c7f4265ba5b6a14cf3ee6188cb8d0bef5763e5d258f37a210d7e06e1"
BASE="https://download.ifi.uzh.ch/rpg/DSEC/train"
LICENSE_URL="https://dsec.ifi.uzh.ch/"
UA="openzl-public-datasets-dsec-disparity/1.0"
PY="python3 -I $RECIPE_DIR/scripts/dsec_zip.py"
SLEEP_BETWEEN="${DSEC_SLEEP:-0.15}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

echo "$MEMBERS_SHA256  $MEMBERS_TSV" | sha256sum --check --status \
  || { echo "FATAL: members.tsv does not match its pinned SHA-256"; exit 1; }

ccurl() {
  curl --fail --silent --show-error --location --globoff \
       --retry 10 --retry-delay 5 --retry-all-errors \
       --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
       --user-agent "$UA" "$@"
}

# License evidence: the DSEC home page must still state CC BY-SA 4.0.
ccurl --max-time 120 --max-filesize 5000000 -o "$DOWNLOAD_DIR/dsec_home.html.part" "$LICENSE_URL"
if ! tr -s '[:space:]' ' ' < "$DOWNLOAD_DIR/dsec_home.html.part" | grep -q 'Creative Commons Attribution-ShareAlike 4.0'; then
  echo "FATAL: DSEC home page no longer states CC BY-SA 4.0"; exit 1
fi
mv "$DOWNLOAD_DIR/dsec_home.html.part" "$DOWNLOAD_DIR/dsec_home.html"
echo "license_check=ok (CC BY-SA 4.0 statement present on $LICENSE_URL)"

# Per-sequence liveness + identity: two-byte range GET ("PK"); the Content-Range total
# must equal the pinned zip size (a re-packed zip would move every offset).
declare -A checked_seq=()
fetched=0; cached=0
while IFS=$'\t' read -r seq member zip_bytes _lm _lho rstart rend csize usize crc _flags method _npng _rank; do
  case "$seq" in \#*|"") continue ;; esac
  url="$BASE/$seq/${seq}_disparity_event.zip"
  out_dir="$DOWNLOAD_DIR/$seq"; out="$out_dir/$member"
  mkdir -p "$out_dir"
  if [ -z "${checked_seq[$seq]:-}" ]; then
    hdr="$out_dir/.probe.h"
    ccurl --max-time 60 --range 0-1 --dump-header "$hdr" -o "$out_dir/.probe.bin" "$url"
    total="$(tr -d '\r' < "$hdr" | sed -nE 's#^[Cc]ontent-[Rr]ange: bytes 0-1/([0-9]+)#\1#p' | tail -1)"
    if [ "$total" != "$zip_bytes" ]; then
      echo "FATAL: $seq zip size changed: pinned=$zip_bytes live=${total:-none}"; exit 1
    fi
    [ "$(od -An -c -N2 "$out_dir/.probe.bin" | tr -d ' ')" = "PK" ] || { echo "FATAL: $seq zip does not start with PK"; exit 1; }
    rm -f "$hdr" "$out_dir/.probe.bin"
    checked_seq[$seq]=1
    echo "zip_live seq=$seq bytes=$total"
  fi
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I -c 'import sys,zlib; d=open(sys.argv[1],"rb").read(); sys.exit(0 if len(d)==int(sys.argv[2]) and (zlib.crc32(d)&0xffffffff)==int(sys.argv[3],16) else 1)' "$out" "$usize" "$crc"; then
      cached=$((cached + 1)); continue
    fi
    rm -f "$out"
  fi
  want=$((rend - rstart + 1))
  rng="$out.zrange.part"
  ok=0
  for attempt in 1 2 3; do
    rm -f "$rng"
    if ccurl --max-filesize $((want + 4096)) --range "$rstart-$rend" -o "$rng" "$url" \
       && [ "$(wc -c < "$rng" | tr -d ' ')" = "$want" ] \
       && $PY extract "$rng" "$out" "$member" "$csize" "$usize" "$crc" >/dev/null; then
      ok=1; break
    fi
    echo "  WARN: attempt $attempt failed for $seq/$member"; sleep 10
  done
  rm -f "$rng"
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch/validate $seq/$member (method=$method)"; exit 1; }
  fetched=$((fetched + 1))
  if [ $((fetched % 50)) = 0 ]; then echo "progress fetched=$fetched cached=$cached last=$seq/$member"; fi
  sleep "$SLEEP_BETWEEN"
done < "$MEMBERS_TSV"

expected="$(grep -vc '^#' "$MEMBERS_TSV")"
have="$(find "$DOWNLOAD_DIR" -mindepth 2 -name '*.png' -type f | wc -l | tr -d ' ')"
if [ "$have" != "$expected" ]; then
  echo "FATAL: expected $expected member PNGs, found $have"; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$have fetched=$fetched cached=$cached bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
