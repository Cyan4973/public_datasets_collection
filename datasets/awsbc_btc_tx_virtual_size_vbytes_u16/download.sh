#!/usr/bin/env bash
# Download the pinned inputs of awsbc_btc_tx_virtual_size_vbytes_u16:
#   * license evidence: AWS Open Data Registry entry (aws-public-blockchain.yaml)
#     and the MIT-0 LICENSE file its License field points to
#   * for each of the 122 pinned daily partitions in resources.tsv (every third
#     UTC day of 2025, 2025-01-01 .. 2025-12-30) of
#     s3://aws-public-blockchain/v1.0/btc/transactions/:
#       - the parquet footer (HTTP range: last footer_len+8 bytes), checked
#         against the pinned SHA-256
#       - only three INT64 column chunks per row group (virtual_size, plus
#         block_number and index used to validate that every block is complete),
#         HTTP ranges derived from the footer, each checked against the footer's
#         total_compressed_size
#     The ~0.45-0.7 GB objects are never fetched whole (about 1.7 MB per date).
#     Every range response must carry the pinned object ETag and total size
#     (Content-Range), so a rewritten upstream object is rejected. Each date is
#     then fully decoded and validated (scripts/btcvsize.py check-date) before it
#     is marked complete, and the total fetched bytes are asserted against the
#     pinned budget.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="awsbc_btc_tx_virtual_size_vbytes_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BUCKET="https://aws-public-blockchain.s3.us-east-2.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/aws-public-blockchain.yaml"
LICENSE_URL="https://raw.githubusercontent.com/aws-samples/digital-assets-examples/main/LICENSE"
UA="openzl-public-datasets-awsbc-btc/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/btcvsize.py"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_btcpq.py"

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
    "| Bitcoin | AWS | `s3://aws-public-blockchain/v1.0/btc/` |",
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
print("license_validation=ok registry_license=MIT-0")
PY

# ---- ranged GET with ETag / object-size pinning ------------------------------------
range_get() {  # url range dest expected_len etag object_size
  local url="$1" rng="$2" dest="$3" len="$4" etag="$5" osize="$6" hdr="$3.hdr"
  rm -f "$dest.part" "$hdr"
  curl --fail --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((len + 1)) \
    --range "$rng" --user-agent "$UA" --dump-header "$hdr" --output "$dest.part" "$url"
  local got_etag got_total got_len
  got_etag="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n 1 | tr -d '"')"
  got_total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1 | sed 's#.*/##')"
  got_len="$(wc -c < "$dest.part")"
  rm -f "$hdr"
  if [ "$got_etag" != "$etag" ]; then
    echo "ERROR: $url ETag '$got_etag' != pinned '$etag'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- per-date footer + column chunks ------------------------------------------------
dates=0
bytes=0
while IFS=$'\t' read -r date key size etag flen fsha nrows nrg cbytes; do
  case "$date" in ''|'#'*) continue ;; esac
  dates=$((dates + 1))
  bytes=$((bytes + cbytes + flen + 8))
  ddir="$DOWNLOAD_DIR/$date"
  mark="$ddir/.complete"
  stamp="$key $etag $fsha $cbytes"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$ddir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $date"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$ddir"
  url="$BUCKET/$key"
  footer="$ddir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$etag" "$size"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $date footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  plan="$($PY plan "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$date")"
  n=0
  while IFS=$'\t' read -r name start end len; do
    dest="$ddir/$name"
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then continue; fi
    range_get "$url" "$start-$end" "$dest" "$len" "$etag" "$size"
    n=$((n + 1))
  done <<< "$plan"
  if ! $PY check-date "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$date"; then
    echo "ERROR: $date failed decode validation; removing its column chunks"
    find "$ddir" -name 'rg*.bin' -delete
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] date=$date fetched_chunks=$n chunk_bytes=$cbytes"
done < "$RESOURCES_TSV"

# ---- byte budget: on-disk chunk + footer bytes must equal the pinned plan ------------
PINNED_BYTES=207200093  # 203,535,985 column-chunk bytes + 3,664,108 footer bytes (resources.tsv)
if [ "$bytes" != "$PINNED_BYTES" ] || [ "$dates" != 122 ]; then
  echo "ERROR: resources.tsv plan is $dates dates / $bytes bytes, expected 122 / $PINNED_BYTES"; exit 1
fi
ondisk="$(find "$DOWNLOAD_DIR" -mindepth 2 -name '*.bin' -printf '%s\n' | awk '{s+=$1} END{print s+0}')"
if [ "$ondisk" != "$PINNED_BYTES" ]; then
  echo "ERROR: $ondisk bytes of footers/chunks on disk, expected exactly $PINNED_BYTES"; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID dates=$dates pinned_range_bytes=$bytes on_disk=$ondisk"
