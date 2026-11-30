#!/usr/bin/env bash
# Fetch only the ocean_tides.zip member of the SEANOE EOT20 archive (85762.zip)
# with resumable HTTP range requests, then inflate it to the inner zip.
# The 1.12 GB load_tides.zip member (a different quantity) is never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="seanoe_eot20_ocean_tide_constituent_grids_f64"
URL="https://www.seanoe.org/data/00683/79489/data/85762.zip"
LANDING_URL="https://www.seanoe.org/data/00683/79489/"
OUTER_SIZE=2330678793
# Outer central directory (probed 2026-11-29): ocean_tides.zip, deflate,
# CRC-32 918a5225, compressed 1206356971, uncompressed 1207143982, local
# header at 1124321562 (30-byte header + 15-byte name, no extra field).
# The central directory itself starts right after the member, at 2330678578.
MEMBER_OFFSET=1124321562
MEMBER_HEADER_BYTES=45
MEMBER_COMPRESSED=1206356971
RANGE_BYTES=$((MEMBER_HEADER_BYTES + MEMBER_COMPRESSED))
RANGE_END=$((MEMBER_OFFSET + RANGE_BYTES - 1))
INNER_SIZE=1207143982
UA="openzl-public-datasets-eot20/1.0"

DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID range=$MEMBER_OFFSET-$RANGE_END bytes=$RANGE_BYTES"

ARCHIVE_PY="$RECIPE_DIR/scripts/eot20_archive.py"
landing="$DL_DIR/seanoe_79489_landing.html"
member="$DL_DIR/ocean_tides.zip.member"
inner="$DL_DIR/ocean_tides.zip"
hdr="$DL_DIR/range.headers"

# 1. License record (small page, re-fetched every run).
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --user-agent "$UA" --output "$landing.part" "$LANDING_URL"
mv "$landing.part" "$landing"
python3 "$ARCHIVE_PY" check-landing "$landing"

if [ -f "$inner" ] && [ "$(stat -c %s "$inner")" = "$INNER_SIZE" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$inner (re-validated below)"
else
  rm -f "$inner"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$member.part" "$member"
  fi
  if [ ! -f "$member" ]; then
    # 2. Liveness and size check with a one-byte range request.
    curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
      --user-agent "$UA" --range 0-0 --dump-header "$hdr" --output /dev/null "$URL"
    status="$(awk 'toupper($1) ~ /^HTTP\// {s=$2} END {print s}' "$hdr")"
    if [ "$status" != "206" ] || ! grep -qi "^content-range: bytes 0-0/$OUTER_SIZE" "$hdr"; then
      echo "FATAL: outer archive is not served as a $OUTER_SIZE-byte ranged resource (status=$status)" >&2
      cat "$hdr" >&2
      exit 1
    fi
    echo "liveness_ok=1 outer_size=$OUTER_SIZE"

    # 3. Resumable range fetch: append each 206 response to the .part file;
    #    anything that is not the exact requested range is truncated away.
    touch "$member.part"
    have="$(stat -c %s "$member.part")"
    attempts=0
    while [ "$have" -lt "$RANGE_BYTES" ]; do
      attempts=$((attempts + 1))
      if [ "$attempts" -gt 60 ]; then
        echo "FATAL: range fetch did not complete after 60 attempts (have=$have)" >&2
        exit 1
      fi
      start=$((MEMBER_OFFSET + have))
      rc=0
      curl --silent --show-error --location --fail --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --range "$start-$RANGE_END" --dump-header "$hdr" --output - "$URL" >> "$member.part" || rc=$?
      status="$(awk 'toupper($1) ~ /^HTTP\// {s=$2} END {print s}' "$hdr" 2>/dev/null || true)"
      if [ "$status" != "206" ] || ! grep -qi "^content-range: bytes $start-$RANGE_END/$OUTER_SIZE" "$hdr"; then
        truncate -s "$have" "$member.part"
        echo "attempt=$attempts bad_response status=${status:-none} curl_rc=$rc; retrying in 15 s"
        sleep 15
        continue
      fi
      new="$(stat -c %s "$member.part")"
      if [ "$new" -gt "$RANGE_BYTES" ]; then
        echo "FATAL: received more bytes than requested ($new > $RANGE_BYTES)" >&2
        exit 1
      fi
      echo "attempt=$attempts curl_rc=$rc received=$((new - have)) total=$new/$RANGE_BYTES"
      if [ "$new" -eq "$have" ]; then
        sleep 15
      fi
      have="$new"
    done
    mv "$member.part" "$member"
  fi

  # 4. Validate the member against the pinned central-directory entry and inflate.
  python3 "$ARCHIVE_PY" inflate-member "$member" "$inner"
  rm -f "$member" "$hdr"
fi

# 5. Validate the inner zip (pinned size/CRC-32, 17 members, member CRCs, HDF5 signatures).
python3 "$ARCHIVE_PY" check-inner "$inner" --report "$DL_DIR/ocean_tides_inventory.json"
du -sb "$DL_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
