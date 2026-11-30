#!/usr/bin/env bash
# Fetch the three Viking Lander 2 seismometer event-mode envelope (amplitude)
# CSVs (104,350,805 bytes), their PDS3 labels, the format document and the
# volume MD5 list from the PDS Geosciences Node (volume VL_9020), check sizes
# and MD5s against the pinned values and the volume MD5 list, then validate
# labels and every CSV row.
#   FORCE_DOWNLOAD=1  refetch even when a complete file is present
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_viking2_seis_event_envelope_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1"
# local_name  relative_url  size_bytes  md5 (from vl_9020_240503.md5, except the list itself)
PLAN="$(cat <<'EOF'
vl_9020_240503.md5	vl_9020_240503.md5	3212	2c3b68fe528fa586c5479d1f9e95eb85
vpds_event_xyzamp_format.txt	vl_9020/document/vpds_event_xyzamp_format.txt	3099	d95a2bf01f64b99909a9818a228b1a06
vpds_event_xamp.lbl	vl_9020/data/vpds_event_xamp.lbl	4055	f563df9357422acf9a4514c24175e3b6
vpds_event_yamp.lbl	vl_9020/data/vpds_event_yamp.lbl	4060	b76659a1d9d4655e0f9b713e2a4db46c
vpds_event_zamp.lbl	vl_9020/data/vpds_event_zamp.lbl	4060	231726aefb3a08751674ef705ae84983
vpds_event_xamp.csv	vl_9020/data/vpds_event_xamp.csv	34735970	ca38fb5513b0deffbcd8b8566794f94d
vpds_event_yamp.csv	vl_9020/data/vpds_event_yamp.csv	34579194	e1052da65fce7cd16804bf78ccad7d5d
vpds_event_zamp.csv	vl_9020/data/vpds_event_zamp.csv	35035641	03cb804adc9a9fe97301fcf99ba236f7
EOF
)"

md5_of() { md5sum "$1" | awk '{print $1}'; }

# Liveness: one-byte range GET on the first CSV.
curl --fail --silent --show-error --location --max-time 60 --range 0-0 --output /dev/null \
  "$BASE/vl_9020/data/vpds_event_xamp.csv"

while IFS=$'\t' read -r name rel nbytes md5; do
  target="$DOWNLOAD_DIR/$name"
  part="$target.part"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]] && \
     [[ "$(stat -c %s "$target")" == "$nbytes" ]] && [[ "$(md5_of "$target")" == "$md5" ]]; then
    echo "cache_hit $name"
    continue
  fi
  rm -f "$target"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$nbytes" ]]; then rm -f "$part"; fi
  attempt=0
  while [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$nbytes" ]]; do
    attempt=$((attempt + 1))
    if (( attempt > 10 )); then echo "giving up on $name" >&2; exit 1; fi
    echo "fetch $name bytes=$nbytes attempt=$attempt"
    curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 --max-filesize 40000000 \
      --output "$part" "$BASE/$rel" || sleep 5
  done
  [[ "$(stat -c %s "$part")" == "$nbytes" ]] || { echo "size mismatch: $name" >&2; rm -f "$part"; exit 1; }
  if [[ "$(md5_of "$part")" != "$md5" ]]; then
    echo "MD5 mismatch: $name (removed)" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  echo "ok $name"
done <<< "$PLAN"

# Cross-check every pinned MD5 against the volume MD5 list (CRLF, uppercase,
# backslash paths such as vl_9020\data\vpds_event_xamp.csv).
while IFS=$'\t' read -r name rel nbytes md5; do
  [[ "$name" == "vl_9020_240503.md5" ]] && continue
  listed="$(tr -d '\r' < "$DOWNLOAD_DIR/vl_9020_240503.md5" | tr '\\' '/' | \
    awk -v p="$rel" 'tolower($2)==tolower(p) {print tolower($1)}')"
  if [[ "$listed" != "$md5" ]]; then
    echo "volume MD5 list disagrees for $rel: listed='$listed' pinned=$md5" >&2
    exit 1
  fi
done <<< "$PLAN"
echo "volume MD5 list cross-check ok"

# Semantic validation: labels (ROWS 256087, 51 ITEMS, comma spreadsheet, axis
# field name), format document (51 x 7-bit unsigned), and every CSV row
# (57 fields, readings 0..127, increasing record numbers, <=0.5% malformed,
# >=50 distinct codes, max >= 64).
python3 -I "$RECIPE_DIR/scripts/viking.py" validate --download-dir "$DOWNLOAD_DIR"

du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
