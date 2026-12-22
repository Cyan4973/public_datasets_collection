#!/usr/bin/env bash
# Download the pinned inputs of oedi_tts_pv_system_size_dc_kw_f64:
#   * license evidence: the OEDI submission page for "Tracking the Sun"
#     (https://data.openei.org/submissions/3; JSON-LD "license" must be
#     https://creativecommons.org/licenses/by/4.0/) and the AWS Open Data
#     Registry entry for the oedi-data-lake bucket (must list the
#     tracking-the-sun/ ARN under a Creative Commons Attribution license)
#   * for each of the 27 pinned state partition files of the 2024 Tracking the
#     Sun release in resources.tsv
#     (s3://oedi-data-lake/tracking-the-sun/2024/state=XX/part-*.snappy.parquet):
#       - the Parquet footer (HTTP range: last footer_len+8 bytes), checked
#         against the pinned SHA-256
#       - only the pv_system_size_dc column chunk(s), HTTP ranges derived
#         from the footer, each checked against the footer's
#         total_compressed_size
#     The files (118,055,123 B in total, CA alone 81 MB) are never fetched
#     whole: ~7.4 MB of ranges in total. Every range response must carry the
#     pinned object ETag and total size (Content-Range), so a republished
#     upstream object is rejected loudly. Each state is then fully decoded and
#     validated against the footer statistics (scripts/tts.py check-state)
#     before it is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="oedi_tts_pv_system_size_dc_kw_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BUCKET_URL="https://oedi-data-lake.s3.amazonaws.com"
SUBMISSION_URL="https://data.openei.org/submissions/3"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/oedi-data-lake.yaml"
UA="openzl-public-datasets-oedi-tts/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/tts.py"
EXPECTED_STATES=27

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

echo "self-test (the ERROR lines below come from deliberate rejection cases):"
python3 -I -B "$RECIPE_DIR/scripts/selftest_tts.py"

# ---- license evidence ---------------------------------------------------------------
fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
SUB="$DOWNLOAD_DIR/license/openei_submission_3.html"
REG="$DOWNLOAD_DIR/license/open_data_registry_oedi-data-lake.yaml"
fetch_small "$SUBMISSION_URL" "$SUB"
fetch_small "$REGISTRY_URL" "$REG"
python3 -I - "$SUB" "$REG" <<'PY'
import json, re, sys
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
if "<title>OEDI: Tracking the Sun" not in raw:
    raise SystemExit("submission page title is not 'OEDI: Tracking the Sun'")
lic = None
for block in re.findall(r'(?s)<script[^>]*application/ld\+json[^>]*>(.*?)</script>', raw):
    try:
        d = json.loads(block)
    except ValueError:
        m = re.search(r'"license"\s*:\s*"([^"]+)"', block)
        lic = m.group(1) if m else lic
        continue
    if isinstance(d, dict) and d.get("license"):
        lic = d["license"]
if lic is None:
    m = re.search(r'"license"\s*:\s*"([^"]+)"', raw)
    lic = m.group(1) if m else None
if lic != "https://creativecommons.org/licenses/by/4.0/":
    raise SystemExit(f"submission JSON-LD license {lic!r} is not CC BY 4.0")
if "tracking-the-sun" not in raw:
    raise SystemExit("submission page does not point at the tracking-the-sun/ data lake prefix")
reg = open(sys.argv[2], encoding="utf-8", errors="replace").read()
m = re.search(r"(?m)^License:\s*(.+)$", reg)
if not m or "Creative Commons Attribution" not in m.group(1):
    raise SystemExit(f"registry License line {m.group(1) if m else None!r} is not Creative Commons Attribution")
if "arn:aws:s3:::oedi-data-lake/tracking-the-sun/" not in reg:
    raise SystemExit("registry entry does not list the tracking-the-sun/ ARN")
print(f"license_validation=ok submission_license={lic} bucket_license={m.group(1).strip()!r}")
PY

# ---- ranged GET with ETag / object-size pinning ----------------------------------------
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
    echo "ERROR: $url ETag '$got_etag' != pinned '$etag' (object republished? re-pin with discover.sh)"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- per-state footer + column chunk ------------------------------------------------------
states=0
bytes=0
while IFS=$'\t' read -r state key size etag flen fsha nrows nrg chunk_b; do
  case "$state" in ''|'#'*) continue ;; esac
  states=$((states + 1))
  bytes=$((bytes + chunk_b + flen + 8))
  sdir="$DOWNLOAD_DIR/$state"
  mark="$sdir/.complete"
  stamp="$state $etag $fsha $chunk_b"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$sdir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $state"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$sdir"
  url="$BUCKET_URL/$key"
  footer="$sdir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$etag" "$size"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $state footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  plan="$($PY plan "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$state")"
  n=0
  while IFS=$'\t' read -r name start end len; do
    dest="$sdir/$name"
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then continue; fi
    range_get "$url" "$start-$end" "$dest" "$len" "$etag" "$size"
    n=$((n + 1))
  done <<< "$plan"
  if ! $PY check-state "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$state"; then
    echo "ERROR: $state failed decode validation; removing its column chunks"
    find "$sdir" -name '*.rg*.bin' -delete
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] state=$state fetched_chunks=$n chunk_bytes=$chunk_b"
done < "$RESOURCES_TSV"

if [ "$states" != "$EXPECTED_STATES" ]; then
  echo "ERROR: resources.tsv lists $states states, expected $EXPECTED_STATES"; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID states=$states pinned_range_bytes=$bytes"
