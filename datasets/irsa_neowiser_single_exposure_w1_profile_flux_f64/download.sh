#!/usr/bin/env bash
# Download the pinned inputs of irsa_neowiser_single_exposure_w1_profile_flux_f64:
#   * license evidence: the NASA Science Mission Directorate data license page (CC0 for
#     NASA-led mission data) and the NEOWISE acknowledgement page
#   * per survey year (year1..year11) of the IRSA NEOWISE-R Single-exposure (L1b) Source
#     Table on AWS: README.txt and row-counts-per-partition.csv (small, validation only)
#   * for each of the 66 pinned leaf Parquet files in resources.tsv (6 HEALPix k5 pixels x
#     11 years):
#       - the parquet footer (HTTP range: last footer_len+8 bytes), checked against the
#         pinned SHA-256
#       - only the w1flux column chunk, HTTP range [start, start+total_compressed_size)
#         derived from the footer
#     The 120-200 MB objects are never fetched whole, and the 300+ MB _metadata /
#     _common_metadata sidecars are never touched. Every range response must carry the
#     pinned object ETag and total size (Content-Range), so a rewritten upstream object is
#     rejected. Each file is then fully decoded and validated (scripts/neowise.py check:
#     page walk consumes the chunk exactly, null count / min / max equal the footer
#     statistics) before it is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_neowiser_single_exposure_w1_profile_flux_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BUCKET="https://nasa-irsa-wise.s3.us-west-2.amazonaws.com"
ROOT="wise/neowiser/catalogs/p1bs_psd/healpix_k5"
LICENSE_URL="https://science.data.nasa.gov/about/license"
ACK_URL="https://wise2.ipac.caltech.edu/docs/release/neowise/expsup/sec1_6b.html"
UA="openzl-public-datasets-neowiser/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/neowise.py"

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_neopq.py"

# ---- small files: license evidence and per-year README / row counts -----------------
fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
LIC="$DOWNLOAD_DIR/license/nasa_science_data_license.html"
ACK="$DOWNLOAD_DIR/license/neowise_expsup_sec1_6b.html"
fetch_small "$LICENSE_URL" "$LIC"
fetch_small "$ACK_URL" "$ACK"
for y in 1 2 3 4 5 6 7 8 9 10 11; do
  fetch_small "$BUCKET/$ROOT/year$y/README.txt" "$DOWNLOAD_DIR/meta/year$y.README.txt"
  fetch_small "$BUCKET/$ROOT/year$y/row-counts-per-partition.csv" "$DOWNLOAD_DIR/meta/year$y.row-counts-per-partition.csv"
done
python3 -I - "$LIC" "$ACK" "$DOWNLOAD_DIR/meta" "$RESOURCES_TSV" <<'PY'
import csv, html, re, sys
lic, ack, meta, res = sys.argv[1:5]

def flat(path):
    t = open(path, encoding="utf-8", errors="replace").read()
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+([.,])", r"\1", " ".join(t.split()))

t = flat(lic)
need = [
    "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led "
    "mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero",
    "There are no restrictions on the usage of these data",
]
for n in need:
    if n not in t:
        raise SystemExit(f"NASA license page no longer contains {n!r}")
a = flat(ack)
for n in ("NEOWISE Reactivation mission is funded by the NASA Science Mission Directorate",
          "Jet Propulsion Laboratory/California Institute of Technology"):
    if n not in a:
        raise SystemExit(f"NEOWISE acknowledgement page no longer contains {n!r}")
want = {}
for line in open(res):
    if line.startswith("#") or not line.strip():
        continue
    f = line.rstrip("\n").split("\t")
    want[(int(f[0]), int(f[1]))] = int(f[7])
for y in range(1, 12):
    r = " ".join(open(f"{meta}/year{y}.README.txt", encoding="utf-8").read().split())
    for n in (f"NEOWISE-R Year {y} Single-exposure Source Table", "Apache Parquet", "partitioned by HEALPix",
              "compressed using snappy"):
        if n not in r:
            raise SystemExit(f"year{y} README.txt lacks {n!r}")
    counts = {int(row["healpix_k5"]): int(row["nrows"])
              for row in csv.DictReader(open(f"{meta}/year{y}.row-counts-per-partition.csv"))}
    if len(counts) < 12000:
        raise SystemExit(f"year{y} row-counts-per-partition.csv has only {len(counts)} partitions")
    for (yy, pix), n in want.items():
        if yy == y and counts.get(pix) != n:
            raise SystemExit(f"year{y} pixel {pix}: IRSA row count {counts.get(pix)} != pinned {n}")
print(f"license_validation=ok spdx=CC0-1.0 row_count_validation=ok files={len(want)}")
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

# ---- per-file footer + w1flux column chunk ----------------------------------------
files=0
bytes=0
while IFS=$'\t' read -r year pixel key size etag flen fsha nrows cstart clen cunc nnull; do
  case "$year" in ''|'#'*) continue ;; esac
  files=$((files + 1))
  bytes=$((bytes + clen + flen + 8))
  tag="$(printf 'year%02d_k5_%05d' "$year" "$pixel")"
  fdir="$DOWNLOAD_DIR/$tag"
  mark="$fdir/.complete"
  stamp="$key $etag $fsha $cstart $clen"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$fdir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $tag"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$fdir"
  url="$BUCKET/$key"
  footer="$fdir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$etag" "$size"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $tag footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  IFS=$'\t' read -r start end len <<< "$($PY plan "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$year" "$pixel")"
  chunk="$fdir/w1flux.chunk.bin"
  if [ ! -f "$chunk" ] || [ "$(wc -c < "$chunk")" != "$len" ]; then
    range_get "$url" "$start-$end" "$chunk" "$len" "$etag" "$size"
  fi
  if ! $PY check "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$year" "$pixel"; then
    echo "ERROR: $tag failed decode validation; removing its column chunk"
    rm -f "$chunk"
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] $tag chunk_bytes=$len"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$files pinned_range_bytes=$bytes"
