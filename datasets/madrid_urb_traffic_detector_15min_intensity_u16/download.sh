#!/usr/bin/env bash
# Fetch the three pinned monthly ZIPs (04/07/10-2026) of the Ayuntamiento de
# Madrid dataset 'Trafico. Historico de datos del trafico desde 2013'
# (CKAN package 208627-0-transporte-ptomedida-historico, CC BY 4.0), plus the
# CKAN package record (licence evidence) and the field-description PDF.
#
# 1. Licence check: package_show must still report license_id "cc-by" and the
#    pinned resource ids; CKAN size/hash drift is logged (content identity is
#    enforced in step 4).
# 2. Per ZIP: one-byte range probe (-L) whose Content-Range total must equal
#    the pinned size. Resource numbers are not derivable from the month; an
#    unknown number returns an HTML page, which the size/magic checks reject.
# 3. Resumable curl download (-C -, stall-based abort, no --max-time) into a
#    .part file, renamed when complete.
# 4. Semantic validation (scripts/madrid_zip_check.py): ZIP magic, EOCD with
#    exactly one entry, pinned member name/CRC32/sizes, MD5 equal to the CKAN
#    hash, complete inflate with the expected CSV header. SHA-256 recorded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="madrid_urb_traffic_detector_15min_intensity_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PACKAGE="208627-0-transporte-ptomedida-historico"
BASE="https://datos.madrid.es/dataset/$PACKAGE/resource"
PKG_URL="https://datos.madrid.es/api/3/action/package_show?id=$PACKAGE"
PDF_URL="$BASE/208627-81-transporte-ptomedida-historico/download/estructura_ds_contenido_trafico_historico.pdf"
PDF_MD5="c19ca8d9e13e958cb07fe7a3fdfa4f50"
PDF_BYTES=991314
UA="openzl-public-datasets-madrid-traffic/1.0"
RESOURCES="$RECIPE_DIR/resources.tsv"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # url out max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 300 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Licence evidence (CKAN package record).
small_get "$PKG_URL" "$DOWNLOAD_DIR/package_show.json" 20000000
python3 -I - "$DOWNLOAD_DIR/package_show.json" "$RESOURCES" <<'PY'
import json
import sys

pkg = json.load(open(sys.argv[1], encoding="utf-8"))
if not pkg.get("success"):
    raise SystemExit("FATAL: package_show did not succeed")
result = pkg["result"]
if result.get("license_id") != "cc-by" or "4.0" not in str(result.get("license_title", "")):
    raise SystemExit(f"FATAL: licence changed: {result.get('license_id')!r} {result.get('license_title')!r}")
print(f"license=ok license_id={result['license_id']} title={result['license_title']!r} url={result.get('license_url')} author={result.get('author')!r}")
by_id = {res.get("id"): res for res in result.get("resources", [])}
with open(sys.argv[2], encoding="utf-8") as handle:
    header = handle.readline().rstrip("\n").split("\t")
    for line in handle:
        row = dict(zip(header, line.rstrip("\n").split("\t")))
        res = by_id.get(row["resource_id"])
        if res is None:
            raise SystemExit(f"FATAL: resource {row['resource_id']} no longer listed in the package")
        if not str(res.get("url", "")).endswith(f"/download/{row['month']}.zip"):
            raise SystemExit(f"FATAL: resource {row['resource_id']} url {res.get('url')} is not {row['month']}.zip")
        if str(res.get("size")) != row["size_bytes"] or res.get("hash") != row["md5"]:
            print(f"WARNING: CKAN size/hash for {row['month']} now {res.get('size')}/{res.get('hash')} (pinned {row['size_bytes']}/{row['md5']}); the file itself is checked below")
        else:
            print(f"ckan=ok {row['month']} size={res.get('size')} md5={res.get('hash')}")
PY

# Field-description PDF (documentation; not used by build.sh).
small_get "$PDF_URL" "$DOWNLOAD_DIR/estructura_ds_contenido_trafico_historico.pdf" 5000000
pdf_md5="$(md5sum "$DOWNLOAD_DIR/estructura_ds_contenido_trafico_historico.pdf" | cut -d' ' -f1)"
pdf_bytes="$(stat -c %s "$DOWNLOAD_DIR/estructura_ds_contenido_trafico_historico.pdf")"
if [ "$pdf_md5" != "$PDF_MD5" ] || [ "$pdf_bytes" != "$PDF_BYTES" ]; then
  echo "WARNING: description PDF md5/size $pdf_md5/$pdf_bytes differs from pinned $PDF_MD5/$PDF_BYTES (documentation only)"
fi
head -c 5 "$DOWNLOAD_DIR/estructura_ds_contenido_trafico_historico.pdf" | grep -q '%PDF-' || { echo "FATAL: description PDF is not a PDF" >&2; exit 1; }
echo "pdf=ok bytes=$pdf_bytes md5=$pdf_md5"

# 2-4. Monthly ZIPs.
tail -n +2 "$RESOURCES" | while IFS=$'\t' read -r month resource_id size_bytes md5 member crc comp uncomp; do
  [ -n "$month" ] || continue
  url="$BASE/$resource_id/download/$month.zip"
  out="$DOWNLOAD_DIR/$month.zip"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ -f "$out.sha256" ] && [ -f "$out.validated" ]; then
    echo "$month: already downloaded and validated"
    continue
  fi
  probe="$DOWNLOAD_DIR/$month.probe.headers"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 120 --user-agent "$UA" --range 0-0 \
    --dump-header "$probe" --output /dev/null "$url"
  total="$(tr -d '\r' < "$probe" | awk 'tolower($1) == "content-range:" { split($3, a, "/"); t = a[2] } END { print t }')"
  ctype="$(tr -d '\r' < "$probe" | awk 'tolower($1) == "content-type:" { t = $2 } END { print t }')"
  if [ "$total" != "$size_bytes" ]; then
    echo "FATAL: $month upstream size '$total' (content-type '$ctype') != pinned $size_bytes" >&2
    exit 1
  fi
  echo "$month: probe ok size=$total content-type=$ctype"

  if [ -f "$out" ] && [ "$(stat -c %s "$out")" != "$size_bytes" ]; then rm -f "$out"; fi
  if [ ! -f "$out" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$out"
    part="$out.part"
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size_bytes" ]; then rm -f "$part"; fi
    ok=0
    for attempt in 1 2 3 4 5 6 7 8; do
      if curl --fail --location --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        -C - --output "$part" "$url"; then
        if [ "$(stat -c %s "$part")" = "$size_bytes" ]; then ok=1; break; fi
      fi
      have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
      echo "$month: attempt $attempt incomplete ($have / $size_bytes bytes); resuming"
      if [ "$have" -gt "$size_bytes" ]; then rm -f "$part"; fi
      sleep $((attempt * 20))
    done
    if [ "$ok" != "1" ]; then
      echo "FATAL: $month download did not complete" >&2
      exit 1
    fi
    mv "$part" "$out"
  fi
  rm -f "$out.validated"
  if ! python3 -I "$RECIPE_DIR/scripts/madrid_zip_check.py" --zip "$out" --resources "$RESOURCES" \
      --month "$month" --sha256-out "$out.sha256"; then
    echo "FATAL: $month failed validation; removing it so the next run refetches" >&2
    rm -f "$out" "$out.sha256"
    exit 1
  fi
  touch "$out.validated"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
