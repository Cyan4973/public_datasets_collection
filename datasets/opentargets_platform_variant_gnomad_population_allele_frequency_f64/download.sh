#!/usr/bin/env bash
# Fetch, for each pinned Open Targets Platform 26.12 variant-index part listed in
# parts.tsv, only: the 4-byte file head, the parquet footer, and one contiguous
# byte span holding the alleleFrequencies.list.element.populationName and
# alleleFrequencies.list.element.alleleFrequency column chunks (~2.1 MB of each
# ~14 MB file). See README.md.
#
# Validation (any failure is fatal and removes the offending file):
#  * licence page still states CC0 1.0 / public-domain dedication
#  * per part, HTTP 206 with the exact byte count for every range; when response
#    headers are present, Content-Range total == pinned file size and ETag == pinned
#  * leading 'PAR1' magic; footer = exactly footer_len+8 bytes ending in 'PAR1',
#    sha256 == pinned; schema (max_def 4 / max_rep 1 for both leaves), one row
#    group, single chromosome, rows and column byte ranges == pinned
#  * span: populationName chunk sha256 == pinned; both chunks fully decoded
#    (pages tile the chunks, ZSTD sizes exact, value counts == footer), every
#    population label one of the ten gnomAD _adj groups, rep levels identical,
#    allowed definition-level pairs only, every value finite in [0, 1], decoded
#    min/max == footer statistics
# HTTPS first, ftp:// fallback for the same path; only the public EBI host is used (no cloud mirrors).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opentargets_platform_variant_gnomad_population_allele_frequency_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RELEASE="26.12"
PATH_PART="pub/databases/opentargets/platform/$RELEASE/output/variant"
HTTPS_BASE="https://ftp.ebi.ac.uk/$PATH_PART"
FTP_BASE="ftp://ftp.ebi.ac.uk/$PATH_PART"
LICENCE_URL="https://platform-docs.opentargets.org/licence"
UA="openzl-public-datasets-opentargets/1.0"
PY="$RECIPE_DIR/scripts/otvariant.py"

mkdir -p "$DOWNLOAD_DIR/parts" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID release=$RELEASE"

python3 -I -B -c 'import compression.zstd' || { echo "ERROR: Python >= 3.14 with compression.zstd required" >&2; exit 1; }

# ---------------------------------------------------------------- licence --
lic="$DOWNLOAD_DIR/licence.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  --max-filesize 20000000 --user-agent "$UA" --output "$lic.part" "$LICENCE_URL"
mv "$lic.part" "$lic"
grep -q 'CC0 1.0' "$lic" || { echo "ERROR: licence page no longer mentions CC0 1.0" >&2; exit 1; }
grep -q 'dedicates the data to the public domain' "$lic" || { echo "ERROR: licence page lost the public-domain dedication" >&2; exit 1; }
if grep -q 'gnomAD CC0 1.0' "$lic"; then echo "licence_validation=ok (Platform CC0 1.0; gnomAD row CC0 1.0)";
else echo "licence_validation=ok (Platform CC0 1.0); WARNING: gnomAD licence-table row not found verbatim"; fi

# ---------------------------------------------------------------- helpers --
# fetch_range part first last dest size etag : exact-length range GET, HTTPS then ftp://
fetch_range() {
  local part="$1" first="$2" last="$3" dest="$4" size="$5" etag="$6"
  local want=$((last - first + 1)) base attempt code got hdr total tag
  for base in "$HTTPS_BASE" "$FTP_BASE"; do
    for attempt in 1 2 3; do
      rm -f "$dest.part" "$dest.hdr"
      code="$(curl --fail --location --silent --show-error \
        --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
        --max-filesize $((want + 65536)) --range "$first-$last" --user-agent "$UA" \
        --dump-header "$dest.hdr" --write-out '%{http_code}' --output "$dest.part" "$base/$part" || true)"
      got=0
      [ -f "$dest.part" ] && got="$(wc -c < "$dest.part")"
      if [ "$got" -eq "$want" ] && { [ "$code" = "206" ] || [ "${base%%:*}" = "ftp" ]; }; then
        hdr="$(tr -d '\r' < "$dest.hdr" 2>/dev/null || true)"
        total="$(grep -i '^content-range:' <<<"$hdr" | tail -1 | sed 's#.*/##' || true)"
        tag="$(grep -i '^etag:' <<<"$hdr" | tail -1 | awk '{print $2}' | tr -d '"' || true)"
        if [ -n "$total" ] && [ "$total" != "$size" ]; then
          echo "ERROR: $part Content-Range total $total != pinned size $size (file changed upstream)" >&2
          rm -f "$dest.part" "$dest.hdr"; exit 1
        fi
        if [ -n "$tag" ] && [ "$tag" != "$etag" ]; then
          echo "ERROR: $part ETag $tag != pinned $etag (file changed upstream)" >&2
          rm -f "$dest.part" "$dest.hdr"; exit 1
        fi
        mv "$dest.part" "$dest"
        rm -f "$dest.hdr"
        return 0
      fi
      echo "range $part $first-$last via ${base%%:*} attempt $attempt: code=$code bytes=$got want=$want; retrying" >&2
      sleep $((attempt * 10))
    done
  done
  rm -f "$dest.part" "$dest.hdr"
  echo "ERROR: range $first-$last of $part failed over HTTPS and ftp" >&2
  return 1
}

# ------------------------------------------------------------------ parts --
n=0; total_bytes=0
while IFS=$'\t' read -r part size etag footer_len _rest; do
  case "$part" in ''|'#'*) continue ;; esac
  n=$((n + 1))
  d="$DOWNLOAD_DIR/parts/${part%.parquet}"
  mkdir -p "$d"
  if [ -f "$d/footer.bin" ] && [ -f "$d/span.bin" ] && [ -f "$d/head.bin" ] && \
     python3 -I -B "$PY" check-span --recipe-dir "$RECIPE_DIR" --part "$part" --tail "$d/footer.bin" \
       --span "$d/span.bin" > "$d/validation.txt" 2>&1; then
    echo "cache_hit $part $(cat "$d/validation.txt")"
    total_bytes=$((total_bytes + 4 + $(wc -c < "$d/footer.bin") + $(wc -c < "$d/span.bin")))
    continue
  fi
  echo "[$(date -Is)] part $n $part size=$size"
  if [ ! -f "$d/head.bin" ] || [ "$(head -c 4 "$d/head.bin")" != "PAR1" ]; then
    fetch_range "$part" 0 3 "$d/head.bin" "$size" "$etag"
  fi
  if [ "$(head -c 4 "$d/head.bin")" != "PAR1" ]; then
    rm -f "$d/head.bin"; echo "ERROR: $part does not start with PAR1" >&2; exit 1
  fi
  if ! { [ -f "$d/footer.bin" ] && python3 -I -B "$PY" check-footer --recipe-dir "$RECIPE_DIR" --part "$part" \
           --tail "$d/footer.bin" > /dev/null 2>&1; }; then
    rm -f "$d/footer.bin"
    fetch_range "$part" $((size - footer_len - 8)) $((size - 1)) "$d/footer.bin" "$size" "$etag"
  fi
  if ! span="$(python3 -I -B "$PY" check-footer --recipe-dir "$RECIPE_DIR" --part "$part" --tail "$d/footer.bin")"; then
    rm -f "$d/footer.bin"; echo "ERROR: $part footer failed validation; removed" >&2; exit 1
  fi
  IFS=$'\t' read -r sstart slen <<<"$span"
  rm -f "$d/span.bin"
  fetch_range "$part" "$sstart" $((sstart + slen - 1)) "$d/span.bin" "$size" "$etag"
  if ! python3 -I -B "$PY" check-span --recipe-dir "$RECIPE_DIR" --part "$part" --tail "$d/footer.bin" \
       --span "$d/span.bin" > "$d/validation.txt"; then
    rm -f "$d/span.bin"; echo "ERROR: $part column span failed validation; removed" >&2; exit 1
  fi
  cat "$d/validation.txt"
  total_bytes=$((total_bytes + 4 + footer_len + 8 + slen))
done < "$RECIPE_DIR/parts.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID parts=$n range_bytes=$total_bytes"
