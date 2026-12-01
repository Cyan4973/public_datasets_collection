#!/usr/bin/env bash
# Fetch, for each of the three OpenMPIData 3D phantom measurements
# (shape/resolution/concentration phantom, data/measurements/*/3.mdf):
#   * the HDF5 metadata tail written after /measurement/data (6,383 bytes)
#   * a leading byte range = HDF5 metadata prefix + the first 300 frames of
#     /measurement/data (the data address is re-derived from each file's own
#     object headers before the payload range is requested)
# Ranges are resumed manually (curl's -C cannot be combined with -r) and every
# piece is checked against pinned sizes/SHA-256 and the parsed MDF metadata.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tuhh_openmpidata_3d_phantom_rx_signal_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
META_PY="$RECIPE_DIR/scripts/openmpi_meta.py"
UA="openzl-public-datasets-openmpidata/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 "$RECIPE_DIR/scripts/selftest_mdf_h5.py"

const() { python3 -c "import sys; sys.path.insert(0, '$RECIPE_DIR/scripts'); import openmpi_meta as m; print($1)"; }
FILE_SIZE="$(const m.FILE_SIZE)"
TAIL_START="$(const m.TAIL_START)"
TAIL_BYTES="$(const m.TAIL_BYTES)"
META_HEAD_BYTES="$(const m.META_HEAD_BYTES)"
HEAD_BYTES="$(const m.HEAD_BYTES)"

sha_of() { sha256sum "$1" | cut -d' ' -f1; }

# fetch_range URL START END_INCLUSIVE DEST : append bytes [START+have, END] to DEST
# until DEST holds END-START+1 bytes.  Each attempt goes to a chunk file whose
# response headers must be an exact 206 for the requested range before the
# chunk is appended, so a server that ignores Range cannot corrupt DEST.
fetch_range() {
  local url="$1" start="$2" end="$3" dest="$4"
  local want=$((end - start + 1)) have attempt=0 chunk="$4.chunk" hdr="$4.hdr"
  touch "$dest"
  while :; do
    have="$(stat -c %s "$dest")"
    if [ "$have" -eq "$want" ]; then return 0; fi
    if [ "$have" -gt "$want" ]; then echo "FATAL: $dest larger than requested range" >&2; return 1; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then echo "FATAL: giving up on $url range $start-$end" >&2; return 1; fi
    local from=$((start + have))
    rm -f "$chunk" "$hdr"
    echo "range attempt=$attempt url=$url bytes=$from-$end have=$have want=$want"
    set +e
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((end - from + 1 + 4096))" \
      --user-agent "$UA" --range "$from-$end" \
      --dump-header "$hdr" --output "$chunk" "$url"
    local rc=$?
    set -e
    if [ -s "$chunk" ]; then
      if python3 - "$hdr" "$from" "$end" "$FILE_SIZE" "$(stat -c %s "$chunk")" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="iso-8859-1").read()
parts = [p for p in re.split(r"(?=^HTTP/)", text, flags=re.MULTILINE) if p.strip()]
final = parts[-1] if parts else ""
status = re.search(r"^HTTP/\S+\s+(\d+)", final, flags=re.MULTILINE)
cr = re.search(r"^Content-Range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", final, flags=re.IGNORECASE | re.MULTILINE)
start, end, total, got = map(int, sys.argv[2:6])
ok = status and status.group(1) == "206" and cr and tuple(map(int, cr.groups())) == (start, end, total) and got <= end - start + 1
sys.exit(0 if ok else 1)
PY
      then
        cat "$chunk" >> "$dest"
      else
        echo "WARN: discarding chunk with unexpected response headers for $from-$end" >&2
      fi
    fi
    rm -f "$chunk" "$hdr"
    if [ "$rc" -ne 0 ]; then echo "curl rc=$rc; retrying after 10s" >&2; sleep 10; fi
  done
}

# License statement on the official OpenMPIData page (CC-BY-4.0 for all MDF data)
LICENSE_URL="https://www.tuhh.de/ibi/open-science/open-mpi-data"
license_page="$DOWNLOAD_DIR/open-mpi-data.html"
curl --fail --silent --show-error --location --max-time 120 --max-filesize 5000000 \
  --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
  --output "$license_page.part" "$LICENSE_URL"
mv "$license_page.part" "$license_page"
python3 - "$license_page" <<'PY'
import html, re, sys
text = html.unescape(re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read()))
text = re.sub(r"\s+", " ", text)
needle = "made available under a Creative Commons license CC-BY-4.0"
if "MPI Data Format" not in text or needle not in text:
    raise SystemExit("FATAL: OpenMPIData page no longer states the CC-BY-4.0 data license")
print("license_check=ok CC-BY-4.0")
PY

PHANTOMS=(shapePhantom resolutionPhantom concentrationPhantom)
for phantom in "${PHANTOMS[@]}"; do
  url="$(const "m.SOURCES['$phantom']['url']")"
  last_modified="$(const "m.SOURCES['$phantom']['last_modified']")"
  meta_head_sha="$(const "m.SOURCES['$phantom']['meta_head_sha256']")"
  tail_sha="$(const "m.SOURCES['$phantom']['tail_sha256']")"
  head_sha="$(const "m.SOURCES['$phantom']['head_sha256']")"
  head_file="$DOWNLOAD_DIR/$(const "m.head_name('$phantom')")"
  tail_file="$DOWNLOAD_DIR/$(const "m.tail_name('$phantom')")"
  echo "== $phantom $url"

  # 1. upstream identity: size and Last-Modified of the exact file
  headers="$(curl --fail --silent --show-error --location --head --max-time 120 \
    --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$url")"
  final="$(printf '%s\n' "$headers" | tr -d '\r' | awk '/^HTTP\//{buf=""} {buf=buf $0 "\n"} END{printf "%s", buf}')"
  printf '%s\n' "$final" | grep -qiE '^HTTP/[0-9.]+ 200' || { echo "FATAL: HEAD not 200 for $url" >&2; exit 1; }
  printf '%s\n' "$final" | grep -qi "^Content-Length: $FILE_SIZE\$" || { echo "FATAL: upstream size changed for $url" >&2; exit 1; }
  printf '%s\n' "$final" | grep -qi "^Last-Modified: $last_modified\$" || { echo "FATAL: upstream Last-Modified changed for $url" >&2; exit 1; }
  printf '%s\n' "$final" | grep -qi '^Accept-Ranges: bytes$' || { echo "FATAL: upstream does not advertise byte ranges" >&2; exit 1; }

  # 2. metadata tail written after /measurement/data
  if [ ! -s "$tail_file" ]; then
    rm -f "$tail_file.part"
    fetch_range "$url" "$TAIL_START" "$((FILE_SIZE - 1))" "$tail_file.part"
    [ "$(sha_of "$tail_file.part")" = "$tail_sha" ] || { rm -f "$tail_file.part"; echo "FATAL: tail SHA-256 mismatch for $phantom" >&2; exit 1; }
    mv "$tail_file.part" "$tail_file"
  fi
  [ "$(stat -c %s "$tail_file")" -eq "$TAIL_BYTES" ] && [ "$(sha_of "$tail_file")" = "$tail_sha" ] \
    || { echo "FATAL: cached tail invalid for $phantom" >&2; exit 1; }

  if [ -s "$head_file" ] && [ "$(stat -c %s "$head_file")" -eq "$HEAD_BYTES" ]; then
    echo "cache_hit $head_file"
  else
    # 3. HDF5 metadata prefix, then re-derive the data address from it
    # (a resumed .part may already extend past the metadata prefix)
    if [ ! -f "$head_file.part" ] || [ "$(stat -c %s "$head_file.part")" -lt "$META_HEAD_BYTES" ]; then
      fetch_range "$url" 0 "$((META_HEAD_BYTES - 1))" "$head_file.part"
    fi
    [ "$(stat -c %s "$head_file.part")" -le "$HEAD_BYTES" ] || { rm -f "$head_file.part"; echo "FATAL: oversized partial head for $phantom" >&2; exit 1; }
    [ "$(head -c "$META_HEAD_BYTES" "$head_file.part" | sha256sum | cut -d' ' -f1)" = "$meta_head_sha" ] \
      || { rm -f "$head_file.part"; echo "FATAL: metadata prefix SHA-256 mismatch for $phantom" >&2; exit 1; }
    head -c "$META_HEAD_BYTES" "$head_file.part" > "$head_file.meta"
    data_end="$(python3 "$META_PY" data-end --phantom "$phantom" --head "$head_file.meta" --tail "$tail_file")"
    rm -f "$head_file.meta"
    [ "$data_end" -eq "$HEAD_BYTES" ] || { echo "FATAL: derived kept-frame end $data_end != pinned $HEAD_BYTES" >&2; exit 1; }
    # 4. leading frames of /measurement/data
    fetch_range "$url" 0 "$((data_end - 1))" "$head_file.part"
    mv "$head_file.part" "$head_file"
  fi

  actual_head_sha="$(sha_of "$head_file")"
  if [ -n "$head_sha" ] && [ "$actual_head_sha" != "$head_sha" ]; then
    echo "FATAL: head range SHA-256 mismatch for $phantom: $actual_head_sha" >&2; exit 1
  fi
  echo "$actual_head_sha  $(basename "$head_file")" > "$head_file.sha256"
  python3 "$META_PY" check --phantom "$phantom" --head "$head_file" --tail "$tail_file"
  echo "ok $phantom head_bytes=$HEAD_BYTES head_sha256=$actual_head_sha pinned=${head_sha:-<unpinned>}"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
