#!/usr/bin/env bash
# Fetch the pinned MESSENGER MASCS VIRS visible-channel EDR products (.dat +
# .lbl) listed in sources.tsv plus label/virs.fmt from the PDS Geosciences Node
# volume MESSMAS_1001. Every file is checked against its pinned byte size and
# the MD5 published in the volume table index/md5.tab; then every label
# (fixed 1102-byte records, FILE_RECORDS*1102 == size, VIRS.FMT, VIRSVIS,
# TARGET_NAME MERCURY, MERCURY ORBIT phase), the FMT column layout and the
# readout configuration of every row (BINNING=1, pixels 0..361, lamps off,
# one INT_TIME/PERIOD/DARK_FREQ, pinned dark-row count) are validated.
# Resumable: validated files are kept, partial .part files resumed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_mascs_virs_vis_spectra_i16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=407
EXPECTED_BYTES=202797123
EXPECTED_SOURCES_SHA256="a8400ec7348300f8332accc348b51145f8eb8c7cfa24fab36a8bd3243f6c33a8"
FMT_URL="https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-mascs-2-virs-edr-v1/messmas_1001/label/virs.fmt"
FMT_BYTES=22240
FMT_MD5="59878a04c992cedf9f5bb7c52ac66f9b"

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
url_re = re.compile(r"https://pds-geosciences\.wustl\.edu/messenger/mess-e_v_h-mascs-2-virs-edr-v1/"
                    r"messmas_1001/data/(orb|ob2|ob3|ob4|ob5)/mascs(\d{8})/virs/virsve_\1_\d{5}_\d{6}\.(dat|lbl)")
names = set()
for r in rows:
    for kind in ("dat", "lbl"):
        m = url_re.fullmatch(r[kind + "_url"])
        if not m or m.group(1) != r["phase"] or m.group(2) != r["day"] or m.group(3) != kind:
            raise SystemExit(f"non-official or inconsistent URL {r[kind + '_url']}")
        if not re.fullmatch(r"[0-9a-f]{32}", r[kind + "_md5"]):
            raise SystemExit(f"bad pinned md5 for {r[kind + '_url']}")
        names.add(r[kind + "_url"].rsplit("/", 1)[1])
    if int(r["dat_bytes"]) != 1102 * int(r["rows"]) or int(r["rows"]) < 50:
        raise SystemExit(f"inconsistent row count for {r['dat_url']}")
if len(names) != 2 * len(rows):
    raise SystemExit("duplicate product names")
print(f"source_plan=ok products={len(rows)} bytes={total} rows={sum(int(r['rows']) for r in rows)}")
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
        --max-filesize 20000000 -o "$target.part" "$url" || true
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

fetch_one virs.fmt "$FMT_URL" "$FMT_BYTES" "$FMT_MD5"

# One line per file: name, url, size, md5 (sources.tsv columns 6-11).
tail -n +2 "$SOURCES" | awk -F'\t' '{
  n = split($6, a, "/"); print a[n] "\t" $6 "\t" $7 "\t" $8;
  n = split($9, b, "/"); print b[n] "\t" $9 "\t" $10 "\t" $11 }' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

python3 -I "$RECIPE_DIR/scripts/virs.py" check --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
