#!/usr/bin/env bash
# Download the inputs of hf_batterydigitaltwin_lfp_ev_bms_cell_voltage_mv_u16
# from Hugging Face BatteryManagerX/BatteryDigitalTwin, pinned to commit
# db92286f67df66a7af5ef80684991f09eaf395d1:
#   1. README.md (the dataset card; its whole content is the license front
#      matter "license: apache-2.0"), size + sha256 pinned;
#   2. the HF API tree listing at that commit, checked against the pinned
#      file sizes and LFS sha256 in scripts/windows.tsv;
#   3. one 40,000,000-byte window per vehicleNN.csv (30 files), starting at
#      the MiB boundary at or below the middle of the file (offsets pinned in
#      scripts/windows.tsv). HTTP 206 with a Content-Range total equal to the
#      pinned file size is required; resumable by appending ranges.
# Total about 1.2 GB. Network I/O is curl only; Python only inspects files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_batterydigitaltwin_lfp_ev_bms_cell_voltage_mv_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
WIN_DIR="$DOWNLOAD_DIR/windows"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-batterydigitaltwin/1.0"
REV="db92286f67df66a7af5ef80684991f09eaf395d1"
BASE="https://huggingface.co/datasets/BatteryManagerX/BatteryDigitalTwin/resolve/$REV"
TREE_URL="https://huggingface.co/api/datasets/BatteryManagerX/BatteryDigitalTwin/tree/$REV"
README_BYTES=28
README_SHA256="98b45ea81164d1e1a1dd82255207053b15cd6c69d922a1c5cf3387ce604d4b74"
WINDOWS_TSV="$RECIPE_DIR/scripts/windows.tsv"

mkdir -p "$WIN_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned file.
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/vehicle11.csv"

# 1. Dataset card / license front matter.
readme="$DOWNLOAD_DIR/README.md"
curl --fail --silent --show-error --location --retry 6 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 100000 --user-agent "$UA" --output "$readme.part" "$BASE/README.md"
[ "$(stat -c %s "$readme.part")" = "$README_BYTES" ] \
  && printf '%s  %s\n' "$README_SHA256" "$readme.part" | sha256sum --check --status \
  || { echo "FATAL: README.md size/sha256 changed at pinned revision" >&2; exit 1; }
grep -qx "license: apache-2.0" "$readme.part" || { echo "FATAL: README lacks 'license: apache-2.0'" >&2; exit 1; }
mv "$readme.part" "$readme"
echo "license_validation=ok apache-2.0"

# 2. Tree listing at the pinned commit: sizes and LFS oids must match windows.tsv.
tree="$DOWNLOAD_DIR/tree_$REV.json"
curl --fail --silent --show-error --location --retry 6 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$tree.part" "$TREE_URL"
python3 -I - "$tree.part" "$WINDOWS_TSV" <<'PY'
import json, sys
tree = {e["path"]: e for e in json.load(open(sys.argv[1]))}
n = 0
for line in open(sys.argv[2]):
    if line.startswith("#") or not line.strip():
        continue
    f = line.rstrip("\n").split("\t")
    e = tree.get(f[1])
    if e is None or e.get("size") != int(f[2]) or (e.get("lfs") or {}).get("oid") != f[3]:
        raise SystemExit(f"FATAL: tree entry for {f[1]} differs from windows.tsv")
    if int(f[4]) + int(f[5]) > int(f[2]):
        raise SystemExit(f"FATAL: window past end of {f[1]}")
    n += 1
csvs = [p for p in tree if p.endswith(".csv")]
if n != 30 or len(csvs) != 30:
    raise SystemExit(f"FATAL: expected 30 vehicle CSVs, tree has {len(csvs)}, tsv has {n}")
print(f"tree_validation=ok files={n}")
PY
mv "$tree.part" "$tree"

# 3. Byte windows: range GET [offset+have, offset+len) appended to a .part file.
fetch_window() { # url start len total dest
  local url="$1" start="$2" len="$3" total="$4" dest="$5" have code attempt=0 hdr
  hdr="$dest.hdr"
  while :; do
    have=0; [ -f "$dest" ] && have="$(stat -c %s "$dest")"
    if [ "$have" -gt "$len" ]; then rm -f "$dest"; have=0; fi
    [ "$have" = "$len" ] && return 0
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 40 ]; then echo "FATAL: giving up on $dest after 40 attempts" >&2; return 1; fi
    rm -f "$dest.chunk" "$hdr"
    code="$(curl --silent --show-error --location --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --range "$((start + have))-$((start + len - 1))" --dump-header "$hdr" \
      --output "$dest.chunk" --write-out '%{http_code}' "$url" || true)"
    if [ "$code" = "206" ] && [ -s "$dest.chunk" ]; then
      # Last Content-Range header (after redirects) must name this range of the pinned file.
      cr="$(grep -i '^content-range:' "$hdr" | tail -n 1 | tr -d '\r' || true)"
      case "$cr" in
        *"bytes $((start + have))-"*"/$total") cat "$dest.chunk" >> "$dest" ;;
        *) echo "FATAL: unexpected Content-Range '$cr' for $url" >&2; rm -f "$dest.chunk" "$hdr"; return 1 ;;
      esac
    elif [ "$code" = "200" ]; then
      echo "FATAL: server ignored the byte range for $url" >&2; rm -f "$dest.chunk" "$hdr"; return 1
    else
      echo "retry attempt=$attempt http=$code have=$have/$len" >&2; sleep 10
    fi
    rm -f "$dest.chunk" "$hdr"
  done
}

n=0; total_bytes=0
while IFS=$'\t' read -r vehicle fname fsize lfs offset wlen wsha; do
  case "$vehicle" in ''|'#'*) continue ;; esac
  dest="$WIN_DIR/vehicle$vehicle.window.csv"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$wlen" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $fname window"
  else
    rm -f "$dest"
    echo "[$(date -Is)] fetch $fname offset=$offset len=$wlen"
    fetch_window "$BASE/$fname" "$offset" "$wlen" "$fsize" "$dest.part"
    if ! python3 -I "$RECIPE_DIR/scripts/validate_window.py" "$dest.part" "$wlen"; then
      mv "$dest.part" "$dest.invalid"; echo "FATAL: $fname window failed validation" >&2; exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  if [ "$wsha" != "-" ]; then
    printf '%s  %s\n' "$wsha" "$dest" | sha256sum --check --status \
      || { echo "FATAL: $fname window sha256 differs from pinned value" >&2; exit 1; }
  fi
  n=$((n + 1)); total_bytes=$((total_bytes + wlen))
done < "$WINDOWS_TSV"

( cd "$DOWNLOAD_DIR" && sha256sum README.md windows/*.window.csv > SHA256SUMS )
echo "windows=$n window_bytes=$total_bytes sha256s=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
