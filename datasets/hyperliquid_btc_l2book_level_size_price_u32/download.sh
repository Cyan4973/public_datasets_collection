#!/usr/bin/env bash
# Download the pinned inputs of hyperliquid_btc_l2book_level_size_price_u32:
#   * license evidence: the AWS Open Data Registry entry (aws-public-blockchain.yaml) and the
#     MIT-0 LICENSE file its License field points to, re-validated by content on every run
#   * the 120 hourly BTC l2Book objects pinned in resources.tsv
#     (s3://aws-public-blockchain/v1.1/hyperliquid/mainnet/market_data/YYYYMMDD/H/l2Book/BTC.lz4,
#     0.40-1.88 MB each, 138,962,596 bytes total), fetched whole with resumable curl.
# Each object must match its pinned size, its ETag as MD5 (single-part upload) and its pinned
# S3 FULL_OBJECT SHA-256, and must then decode and pass scripts/l2book.py check (coin BTC,
# exactly 20+20 levels per snapshot, 2,500-7,600 snapshots, median spacing 450-700 ms, integer
# prices, <= 5 size decimals, sorted uncrossed ladders) before it is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hyperliquid_btc_l2book_level_size_price_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BUCKET="https://aws-public-blockchain.s3.us-east-2.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/aws-public-blockchain.yaml"
LICENSE_URL="https://raw.githubusercontent.com/aws-samples/digital-assets-examples/main/LICENSE"
UA="openzl-public-datasets-hyperliquid-l2book/1.0"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_lz4.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_l2book.py"

# ---- license evidence -------------------------------------------------------------
fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
REG="$DOWNLOAD_DIR/license/aws-public-blockchain.yaml"
LIC="$DOWNLOAD_DIR/license/digital-assets-examples.LICENSE"
fetch_small "$REGISTRY_URL" "$REG"
fetch_small "$LICENSE_URL" "$LIC"
python3 -I - "$REG" "$LIC" <<'PY'
import sys
reg = open(sys.argv[1], encoding="utf-8").read()
lic = open(sys.argv[2], encoding="utf-8").read()
need_reg = [
    "License: https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE",
    "| Hyperliquid | Hyperliquid | `s3://aws-public-blockchain/v1.1/hyperliquid/` |",
    'ManagedBy: "[Amazon Web Services](https://aws.amazon.com/)"',
    "ARN: arn:aws:s3:::aws-public-blockchain",
]
for n in need_reg:
    if n not in reg:
        raise SystemExit(f"registry entry no longer contains {n!r}")
flat = " ".join(lic.split())
need_lic = [
    "Permission is hereby granted, free of charge, to any person obtaining a copy",
    "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software",
    "to permit persons to whom the Software is furnished to do so.",
]
for n in need_lic:
    if n not in flat:
        raise SystemExit(f"LICENSE no longer contains {n!r}")
if "above copyright notice" in flat:
    raise SystemExit("LICENSE now carries an attribution condition (no longer MIT-0)")
print("license_validation=ok registry_license=MIT-0 hyperliquid_row=present managed_by=AWS")
PY

# ---- liveness probe (one-byte range GET) -------------------------------------------
first_key="$(awk -F'\t' '!/^#/ && NF==8 {print $4; exit}' "$RESOURCES_TSV")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 --user-agent "$UA" \
  --output /dev/null "$BUCKET/$first_key"
echo "liveness=ok"

# ---- pinned hourly objects ----------------------------------------------------------
n=0
failed=""
fetched=0
bytes=0
while IFS=$'\t' read -r sid date hour key size etag sha lm; do
  case "$sid" in ''|'#'*) continue ;; esac
  n=$((n + 1))
  bytes=$((bytes + size))
  dest="$DOWNLOAD_DIR/$sid.BTC.lz4"
  mark="$DOWNLOAD_DIR/.$sid.complete"
  stamp="$key $size $sha"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$dest" "$dest.part" "$mark"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ] && [ -f "$dest" ] \
     && [ "$(wc -c < "$dest")" = "$size" ]; then
    echo "cache_hit $sid"
    continue
  fi
  rm -f "$mark" "$dest"
  part="$dest.part"
  if [ -f "$part" ] && [ "$(wc -c < "$part")" -gt "$size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(wc -c < "$part")" != "$size" ]; then
    curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1)) \
      --user-agent "$UA" --output "$part" "$BUCKET/$key"
  fi
  got="$(wc -c < "$part")"
  if [ "$got" != "$size" ]; then
    echo "ERROR: $sid size $got != pinned $size"; rm -f "$part"; exit 1
  fi
  if [ "$(sha256sum "$part" | cut -d' ' -f1)" != "$sha" ]; then
    echo "ERROR: $sid sha256 differs from pinned $sha"; rm -f "$part"; exit 1
  fi
  case "$etag" in
    *-*) ;;  # multipart ETag is not an MD5; SHA-256 above is authoritative
    *) if [ "$(md5sum "$part" | cut -d' ' -f1)" != "$etag" ]; then
         echo "ERROR: $sid md5 differs from pinned ETag $etag"; rm -f "$part"; exit 1
       fi ;;
  esac
  mv "$part" "$dest"
  if ! python3 -I -B "$RECIPE_DIR/scripts/l2book.py" check "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$sid"; then
    # Keep the (checksum-verified) bytes as .part so a re-run re-checks without re-fetching,
    # but never mark it complete; continue so one run reports every invalid object.
    echo "ERROR: $sid failed semantic validation; kept as .part, not marked complete"
    mv "$dest" "$part"
    failed="$failed $sid"
    continue
  fi
  echo "$stamp" > "$mark"
  fetched=$((fetched + 1))
done < "$RESOURCES_TSV"

if [ -n "$failed" ]; then
  echo "ERROR: objects failing semantic validation:$failed"
  exit 1
fi
[ "$n" = 120 ] || { echo "ERROR: resources.tsv lists $n objects, expected 120"; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID objects=$n fetched_now=$fetched pinned_bytes=$bytes"
