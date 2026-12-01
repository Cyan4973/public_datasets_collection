#!/usr/bin/env bash
# Fetch the 234 pinned MESSENGER NS event-mode daily products (NS_EVT .dat +
# .lbl) listed in sources.tsv plus label/ns_evt.fmt: 823,974,790 bytes total.
# Every file is checked against its pinned byte size and the MD5 published in
# the volume manifest messns_1001_200430.md5; then every label (fixed
# 1538-byte records, FILE_RECORDS == ROWS == size / 1538, NS_EVT.FMT,
# NS_EVENTS, MERCURY ORBIT phase) and the FMT column layout are validated.
# Resumable: validated files are kept, partial .part files resumed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_ns_event_pulse_heights_u16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=234
EXPECTED_BYTES=823971826
EXPECTED_SOURCES_SHA256="745af8db1d37109481b8898e45a0046dad3efe8894a625944ca9c85d3f8d64f6"
FMT_URL="https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-ns-rawdata-v1/messns_1001/label/ns_evt.fmt"
FMT_BYTES=2964
FMT_MD5="8b3d0c6eb7ec25e27d96f7a42d5b29b7"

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
url_re = re.compile(r"https://pds-geosciences\.wustl\.edu/messenger/mess-e_v_h-grns-2-ns-rawdata-v1/"
                    r"messns_1001/data/(201[1-5])/[a-z]+/ns_evt(201[1-5])(\d{3})zzz\.(dat|lbl)")
for r in rows:
    for kind in ("dat", "lbl"):
        m = url_re.fullmatch(r[kind + "_url"])
        if not m or m.group(1) != r["year"] or m.group(2) != r["year"] or int(m.group(3)) != int(r["doy"]) \
                or m.group(4) != kind:
            raise SystemExit(f"non-official or inconsistent URL {r[kind + '_url']}")
        if not re.fullmatch(r"[0-9a-f]{32}", r[kind + "_md5"]):
            raise SystemExit(f"bad pinned md5 for {r['date']}")
    if int(r["dat_bytes"]) != 1538 * int(r["rows"]) or int(r["rows"]) < 1:
        raise SystemExit(f"inconsistent row count for {r['date']}")
    if not r["mission_phase"].startswith("MERCURY ORBIT"):
        raise SystemExit(f"non-orbit product {r['date']}")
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

fetch_one ns_evt.fmt "$FMT_URL" "$FMT_BYTES" "$FMT_MD5"

# One line per file: name, url, size, md5 (columns: 6 dat_url, 7 dat_bytes,
# 8 dat_md5, 9 lbl_url, 10 lbl_bytes, 11 lbl_md5).
tail -n +2 "$SOURCES" | awk -F'\t' '{
  n = split($6, a, "/"); print a[n] "\t" $6 "\t" $7 "\t" $8;
  n = split($9, b, "/"); print b[n] "\t" $9 "\t" $10 "\t" $11 }' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

python3 -I "$RECIPE_DIR/scripts/ns_evt.py" check --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
