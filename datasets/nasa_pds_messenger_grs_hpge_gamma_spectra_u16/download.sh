#!/usr/bin/env bash
# Fetch the 103 pinned MESSENGER GRS GRS_RAW daily products (.dat + .lbl) listed
# in sources.tsv plus label/grs_hpge_raw.fmt: 742,814,806 bytes in total.
# Every file is checked against its pinned byte size and the MD5 published in
# the volume manifest messgrs_1001_200430.md5; then every label (fixed 32792-byte
# records, row count, GRS_HPGE_RAW.FMT structure, MERCURY ORBIT phase), the FMT
# column layout and the pinned number of qualifying 3600 s rows per day are
# validated. Resumable: validated files are kept, partial .part files resumed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_grs_hpge_gamma_spectra_u16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=103
EXPECTED_BYTES=742810336
EXPECTED_SOURCES_SHA256="92e728813c2f2072709779b83d698b35b8e22d84aae28a9817db5b54f4637645"
FMT_URL="https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-grs-rawdata-v1/messgrs_1001/label/grs_hpge_raw.fmt"
FMT_BYTES=4470
FMT_MD5="d15cb29d912133051e30fc343f26f344"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
total = sum(int(r["dat_bytes"]) + int(r["lbl_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"pinned byte total changed: {total}")
url_re = re.compile(r"https://pds-geosciences\.wustl\.edu/messenger/mess-e_v_h-grns-2-grs-rawdata-v1/"
                    r"messgrs_1001/data/2011/(march|april|may|june|july|august|september)/grs_raw2011(\d{3})zzz\.(dat|lbl)")
for r in rows:
    for kind in ("dat", "lbl"):
        m = url_re.fullmatch(r[kind + "_url"])
        if not m or int(m.group(2)) != int(r["doy"]) or m.group(3) != kind:
            raise SystemExit(f"non-official or inconsistent URL {r[kind + '_url']}")
        if not re.fullmatch(r"[0-9a-f]{32}", r[kind + "_md5"]):
            raise SystemExit(f"bad pinned md5 for doy {r['doy']}")
    if int(r["dat_bytes"]) != 32792 * int(r["rows"]) or int(r["rows_3600"]) < 1:
        raise SystemExit(f"inconsistent row counts for doy {r['doy']}")
print(f"source_plan=ok products={len(rows)} bytes={total} qualifying_rows={sum(int(r['rows_3600']) for r in rows)}")
PY

fetch_one() {
  local name="$1" url="$2" size="$3" md5="$4"
  local target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    echo "cache_hit $name"
    return 0
  fi
  rm -f "$target"
  local attempt
  for attempt in 1 2 3; do
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" -lt "$size" ]]; then
      curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize 60000000 -o "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$target.part" "$target"
        echo "fetched $name"
        return 0
      fi
      echo "md5_mismatch attempt=$attempt $name" >&2
      rm -f "$target.part"
    elif [[ -f "$target.part" ]] && head -c 64 "$target.part" | grep -qai '<html\|<!doctype'; then
      echo "html_error_page attempt=$attempt $name" >&2
      rm -f "$target.part"
    fi
  done
  echo "FAILED $name" >&2
  return 1
}
export -f fetch_one
export DOWNLOAD_DIR

fetch_one grs_hpge_raw.fmt "$FMT_URL" "$FMT_BYTES" "$FMT_MD5"

# One line per file: name, url, size, md5.
tail -n +2 "$SOURCES" | awk -F'\t' '{
  n = split($5, a, "/"); print a[n] "\t" $5 "\t" $6 "\t" $7;
  n = split($8, b, "/"); print b[n] "\t" $8 "\t" $9 "\t" $10 }' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

python3 -I "$RECIPE_DIR/scripts/grs.py" check --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
