#!/usr/bin/env bash
# Fetch the chromosome-21 BGZF block range of the 49 GTEx v8 gene-expression
# (quant_method=ge) all-pairs nominal cis-eQTL files of EBI eQTL Catalogue r7,
# plus their tabix indexes, header blocks, the dataset metadata table and the
# license page. Network I/O uses curl only; Python (-I) only parses local files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="ebi_eqtl_catalogue_gtex_chr21_nominal_pvalue_f64"
CHROM="21"
BASE_URL="${EQTL_SUMSTATS_BASE:-https://ftp.ebi.ac.uk/pub/databases/spot/eQTL/sumstats}"
METADATA_URL="https://raw.githubusercontent.com/eQTL-Catalogue/eQTL-Catalogue-resources/master/data_tables/dataset_metadata_r7.tsv"
METADATA_SHA256="70b0b6eac8a607568d11b3f2d8ad6cf6e9bb430ffafa4883627797d8967785ea"
LICENSE_URL="https://www.ebi.ac.uk/eqtl/License/"
SELECTION="$RECIPE_DIR/scripts/gtex_ge_datasets.tsv"
HELPER="$RECIPE_DIR/scripts/eqtl_chr21.py"
UA="openzl-public-datasets-eqtl-catalogue/1.0"

case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL/tbi" "$DL/head" "$DL/chr21" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID chrom=$CHROM"

small_get() { # url out max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# ---- 1. license page: must still carry the CC-BY-4.0 data grant ------------
small_get "$LICENSE_URL" "$DL/license.html" 2000000
python3 -I - "$DL/license.html" <<'PY'
import re, sys
t = re.sub(r"<[^>]*>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read())
t = re.sub(r"\s+", " ", t)
if not re.search(r"all its data is distributed under Creative Commons Attribution 4\.0 International License", t):
    raise SystemExit("license page no longer states the CC-BY-4.0 data grant")
print("license_ok=1 CC-BY-4.0")
PY

# ---- 2. dataset metadata: the 49 GTEx ge datasets must match the pinned list --
small_get "$METADATA_URL" "$DL/dataset_metadata_r7.tsv" 5000000
actual_meta_sha="$(sha256sum "$DL/dataset_metadata_r7.tsv" | cut -d' ' -f1)"
if [ "$actual_meta_sha" != "$METADATA_SHA256" ]; then
  echo "WARNING: dataset_metadata_r7.tsv sha256 changed ($actual_meta_sha); checking selection content instead"
fi
python3 -I - "$DL/dataset_metadata_r7.tsv" "$SELECTION" <<'PY'
import sys
meta = open(sys.argv[1], encoding="utf-8").read().splitlines()
hdr = meta[0].split("\t")
rows = [dict(zip(hdr, l.split("\t"))) for l in meta[1:] if l.strip()]
sel = [(r["study_id"], r["dataset_id"], r["sample_group"], r["sample_size"])
       for r in rows if r["study_label"] == "GTEx" and r["quant_method"] == "ge"]
pin = [tuple(l.split("\t")[:4]) for l in open(sys.argv[2]).read().splitlines()[1:] if l.strip()]
if len(sel) != 49 or sel != pin:
    raise SystemExit(f"GTEx ge selection ({len(sel)}) differs from the pinned 49-dataset list")
print("selection_ok=1 datasets=49")
PY

# ---- 3. per-dataset chr21 range ------------------------------------------------
fetch_range() { # url start end_inclusive out total_size
  local url="$1" start="$2" end="$3" out="$4" total="$5"
  local want=$((end - start + 1)) have from attempt hdr seg status crange
  hdr="$out.hdr"; seg="$out.seg"
  for attempt in $(seq 1 40); do
    have=0; [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
    if [ "$have" -eq "$want" ]; then break; fi
    if [ "$have" -gt "$want" ]; then echo "FATAL: $out.part larger than range" >&2; exit 1; fi
    from=$((start + have))
    rm -f "$hdr" "$seg"
    # --max-filesize guards against a server ignoring Range (200 + full 2-4 GB body)
    curl --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((want - have + 1)) \
      --user-agent "$UA" --range "$from-$end" --dump-header "$hdr" --output "$seg" "$url" || \
      echo "curl exit $? on $url range $from-$end (attempt $attempt); resuming"
    status="$(tr -d '\r' < "$hdr" 2>/dev/null | awk '/^HTTP\//{s=$2} END{print s}')"
    crange="$(tr -d '\r' < "$hdr" 2>/dev/null | awk 'tolower($1)=="content-range:"{c=$3} END{print c}')"
    if [ -n "$crange" ] && [ "${crange##*/}" != "$total" ]; then
      echo "FATAL: upstream size of $url is ${crange##*/}, pinned $total (file changed)" >&2
      exit 1
    fi
    if [ "$status" = "206" ] && [ "$crange" = "$from-$end/$total" ] && [ -f "$seg" ]; then
      cat "$seg" >> "$out.part"
    else
      echo "unexpected response status=$status content-range=$crange (want $from-$end/$total)"
      sleep 10
    fi
    rm -f "$hdr" "$seg"
  done
  have=0; [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
  if [ "$have" -ne "$want" ]; then echo "FATAL: could not complete range for $url" >&2; exit 1; fi
  mv "$out.part" "$out"
}

total_bytes=0
n=0
while IFS=$'\t' read -r study qtd group nsamp gz_bytes tbi_bytes; do
  [ "$study" = "study_id" ] && continue
  n=$((n + 1))
  url="$BASE_URL/$study/$qtd/$qtd.all.tsv.gz"
  tbi="$DL/tbi/$qtd.all.tsv.gz.tbi"
  if [ ! -s "$tbi" ] || [ "$(stat -c %s "$tbi")" != "$tbi_bytes" ]; then
    small_get "$url.tbi" "$tbi" $((tbi_bytes + 1))
  fi
  if [ "$(stat -c %s "$tbi")" != "$tbi_bytes" ]; then
    echo "FATAL: $qtd tbi size $(stat -c %s "$tbi") != pinned $tbi_bytes" >&2; exit 1
  fi
  meta="$DL/chr21/$qtd.chr21.json"
  rangeinfo="$(python3 -I "$HELPER" tbi-range --tbi "$tbi" --chrom "$CHROM" \
    --file-size "$gz_bytes" --qtd "$qtd" --out "$meta")"
  read -r rstart rend nrows <<< "$rangeinfo"
  head="$DL/head/$qtd.head.bgzf"
  if [ ! -s "$head" ]; then fetch_range "$url" 0 65535 "$head" "$gz_bytes"; fi
  python3 -I "$HELPER" check-head --file "$head" >/dev/null
  out="$DL/chr21/$qtd.chr21.bgzf"
  want=$((rend - rstart + 1))
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$want" ]; then
    echo "cache_hit $qtd"
  else
    rm -f "$out"
    echo "[$(date -Is)] $n/49 $qtd $group bytes=$rstart-$rend ($want) tbi_rows=$nrows"
    fetch_range "$url" "$rstart" "$rend" "$out" "$gz_bytes"
  fi
  python3 -I "$HELPER" check-range --file "$out" --meta "$meta"
  total_bytes=$((total_bytes + want))
done < "$SELECTION"

if [ "$n" -ne 49 ]; then echo "FATAL: processed $n datasets, expected 49" >&2; exit 1; fi
echo "chr21_range_bytes_total=$total_bytes datasets=$n"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
