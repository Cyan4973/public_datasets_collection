#!/usr/bin/env bash
# Download the pinned MAGyP "Estimaciones agricolas" department-level CSV
# (release 2026-03, 15,471,639 bytes) from datos.magyp.gob.ar.
#
# Resolution: the resource filename carries a release stamp
# (estimaciones-agricolas-YYYY-MM.csv), so the current resource URL is first
# looked up through CKAN (datos.magyp.gob.ar package_show, then the
# datos.gob.ar package_search mirror, which returned HTTP 500 / timeouts
# intermittently while probing). Lookups are advisory: the pinned URL, size
# and SHA-256 are the content pins. If CKAN announces a different file, a
# warning is logged and the pinned URL is still fetched; if that file was
# removed or changed, the size/SHA-256 checks fail and the recipe must be
# re-pinned deliberately (policy.py, manifest, README).
#
# The server ignores Range requests (it answers 200 with the whole file), so
# curl -C - cannot resume; each attempt starts a fresh .part file. Stalls are
# bounded with --speed-limit/--speed-time, never --max-time on the transfer.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="magyp_estimaciones_agricolas_department_crop_production_t_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PKG_ID="9e1e77ba-267e-4eaa-a59f-3296e86b5f36"
RES_ID="95d066e6-8a0f-4a80-b59d-6f28f88eacd5"
CSV_NAME="estimaciones-agricolas-2026-03.csv"
CSV_URL="https://datos.magyp.gob.ar/dataset/$PKG_ID/resource/$RES_ID/download/$CSV_NAME"
CSV_SIZE=15471639
CSV_SHA256="7a47a6d356258a69ce0010031f9b2f45ea4c873901d8f812c7c394d9946f9395"
UA="openzl-public-datasets-magyp-estimaciones/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$CSV_URL"

file_size() { wc -c < "$1" | tr -d ' '; }

# --- Advisory CKAN resolution (small API documents, bounded probes) ---------
meta_dir="$DOWNLOAD_DIR/ckan"
mkdir -p "$meta_dir"
resolved=""
if curl --fail --location --silent --show-error --max-time 120 --retry 3 --retry-delay 5 \
     --user-agent "$UA" -o "$meta_dir/package_show.json" \
     "https://datos.magyp.gob.ar/api/3/action/package_show?id=$PKG_ID"; then
  resolved="$(python3 -I - "$meta_dir/package_show.json" "$RES_ID" <<'PY' || true
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))["result"]
for r in d["resources"]:
    if r.get("id") == sys.argv[2]:
        print(r.get("url", ""), r.get("size", ""), d.get("license_id", ""), sep="\t")
PY
)"
  echo "ckan_source=datos.magyp.gob.ar/package_show"
elif curl --fail --location --silent --show-error --max-time 120 --retry 3 --retry-delay 5 \
     --user-agent "$UA" -o "$meta_dir/package_search.json" \
     "https://datos.gob.ar/api/3/action/package_search?q=estimaciones+agricolas&rows=3"; then
  resolved="$(python3 -I - "$meta_dir/package_search.json" "$RES_ID" <<'PY' || true
import json, sys
# The national mirror prefixes resource ids ("agroindustria_<id>") and
# carries no size field.
for p in json.load(open(sys.argv[1], encoding="utf-8"))["result"]["results"]:
    for r in p.get("resources", []):
        if str(r.get("id", "")).endswith(sys.argv[2]):
            print(r.get("url", ""), r.get("size") or "", p.get("license_id", ""), sep="\t")
PY
)"
  echo "ckan_source=datos.gob.ar/package_search"
else
  echo "WARNING: both CKAN lookups failed; using the pinned URL"
fi
if [ -n "$resolved" ]; then
  r_url="$(printf '%s' "$resolved" | cut -f1)"
  r_size="$(printf '%s' "$resolved" | cut -f2)"
  r_lic="$(printf '%s' "$resolved" | cut -f3)"
  echo "ckan_resource url=$r_url size=$r_size license_id=$r_lic"
  if [ "$r_url" != "$CSV_URL" ] || { [ -n "$r_size" ] && [ "$r_size" != "$CSV_SIZE" ]; }; then
    echo "WARNING: CKAN announces a different release than the pin ($r_url, $r_size bytes); fetching the pinned file, re-pin deliberately"
  fi
  if [ -n "$r_lic" ] && [ "$r_lic" != "CC-BY-4.0" ]; then
    echo "FATAL: CKAN license_id is '$r_lic', expected CC-BY-4.0" >&2
    exit 1
  fi
fi

# --- Transfer ---------------------------------------------------------------
out="$DOWNLOAD_DIR/$CSV_NAME"
part="$out.part"
if [ -f "$out" ] && [ "$(file_size "$out")" = "$CSV_SIZE" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit file=$CSV_NAME bytes=$CSV_SIZE"
else
  rm -f "$out"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$part"  # server ignores Range: never append to a partial file
    echo "downloading attempt=$attempt expected_bytes=$CSV_SIZE"
    if curl --fail --location --silent --show-error \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" --output "$part" "$CSV_URL"; then
      if [ "$(file_size "$part")" = "$CSV_SIZE" ]; then ok=1; break; fi
      echo "WARNING: got $(file_size "$part") bytes, pinned $CSV_SIZE"
    fi
    sleep 10
  done
  if [ "$ok" != 1 ]; then
    rm -f "$part"
    echo "FATAL: could not fetch $CSV_NAME with the pinned size $CSV_SIZE (removed or republished upstream?)" >&2
    exit 1
  fi
  mv "$part" "$out"
fi

got_sha="$(sha256sum "$out" | cut -d' ' -f1)"
if [ "$got_sha" != "$CSV_SHA256" ]; then
  echo "FATAL: SHA-256 drift for $CSV_NAME: $got_sha != pinned $CSV_SHA256" >&2
  exit 1
fi
echo "sha256_pin=verified file=$CSV_NAME"

# --- Semantic validation ----------------------------------------------------
# Exact header, 11 fields per row, digit-only numeric cells (no blanks,
# decimals or negatives), produccion_tm < 2^32, exactly the 41 known crops,
# all 56 campaigns 1969/1970..2024/2025 present, 160,499 data rows.
python3 -I - "$out" "$RECIPE_DIR/scripts" <<'PY'
import collections, csv, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[2])
import policy as P
with open(sys.argv[1], encoding="utf-8", newline="") as fh:
    rd = csv.reader(fh)
    header = next(rd)
    if header != P.HEADER:
        raise SystemExit(f"unexpected header {header}")
    n = 0
    crops = collections.Counter()
    camps = collections.Counter()
    zeros = big = 0
    mx = 0
    for i, f in enumerate(rd, 2):
        if len(f) != 11:
            raise SystemExit(f"line {i}: {len(f)} fields")
        r = dict(zip(P.HEADER, f))
        for col in P.NUMERIC_COLUMNS + ["anio"]:
            if not (r[col].isascii() and r[col].isdigit()):
                raise SystemExit(f"line {i}: {col}={r[col]!r} is not a digit string")
        v = int(r["produccion_tm"])
        if v > P.U32_MAX:
            raise SystemExit(f"line {i}: produccion_tm {v} >= 2^32")
        zeros += v == 0
        big += v > 0xFFFF
        mx = max(mx, v)
        crops[r["cultivo"]] += 1
        camps[r["campania"]] += 1
        n += 1
if n != P.CSV_ROWS:
    raise SystemExit(f"{n} data rows, expected {P.CSV_ROWS}")
if set(crops) != P.CROPS:
    raise SystemExit(f"crop set differs: extra={set(crops) - P.CROPS} missing={P.CROPS - set(crops)}")
want = {P.campaign_label(y) for y in range(P.FIRST_CAMPAIGN, P.LAST_CAMPAIGN + 1)}
if set(camps) != want:
    raise SystemExit(f"campaign set differs: {sorted(set(camps) ^ want)}")
print(f"semantic_ok rows={n} crops={len(crops)} campaigns={len(camps)} zeros={zeros} gt65535={big} max={mx}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$CSV_SIZE"
