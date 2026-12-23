#!/usr/bin/env bash
# Download a pinned leading 4 MiB byte range of each of the 81 GSE121141
# Bismark coverage files (one per GSM, files.tsv), plus the NCBI FTP README
# (rights evidence), the series filelist and the series matrix (sample
# annotations). GSE121141_RAW.tar (2.98 GB) is never fetched.
#
# Each file's identity (Content-Length, Last-Modified; static since 2018-10)
# is checked before and after the range fetch; every range request carries
# If-Range so all segments come from the same object version. Each prefix
# must match the pinned sha256 of its first 64 KiB (discover.sh probe), must
# inflate without error, and must pass full line-level validation
# (scripts/rrbs_cov.py check-prefix). Its sha256 goes to SHA256SUMS; when
# files.tsv carries a prefix_sha256 pin it is enforced.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_geo_gse121141_rrbs_bismark_cpg_methylation_percent_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SERIES_BASE="https://ftp.ncbi.nlm.nih.gov/geo/series/GSE121nnn/GSE121141"
README_URL="https://ftp.ncbi.nlm.nih.gov/README.ftp"
FILES="$RECIPE_DIR/files.tsv"
TOOL="$RECIPE_DIR/scripts/rrbs_cov.py"
PREFIX_BYTES=4194304   # 4 MiB leading range of each gzip coverage file
N_EXPECTED=81
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

fetch_small() {
  local url="$1" out="$2" code
  code="$(curl -sS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --max-filesize 1000000 -A "$UA" -o "$out.part" -w '%{http_code}' "$url" || true)"
  if [ "$code" != "200" ]; then
    rm -f "$out.part"; echo "FATAL: HTTP '$code' for $url" >&2; exit 1
  fi
  mv "$out.part" "$out"
}

# 1) Rights evidence.
fetch_small "$README_URL" "$DOWNLOAD_DIR/README.ftp"
grep -q "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES" \
  "$DOWNLOAD_DIR/README.ftp" || { echo "FATAL: README.ftp lost the public-data statement" >&2; exit 1; }
echo "license_text_ok=1"

# 2) Series filelist and matrix.
fetch_small "$SERIES_BASE/suppl/filelist.txt" "$DOWNLOAD_DIR/filelist.txt"
fetch_small "$SERIES_BASE/matrix/GSE121141_series_matrix.txt.gz" "$DOWNLOAD_DIR/GSE121141_series_matrix.txt.gz"
MATRIX="$DOWNLOAD_DIR/GSE121141_series_matrix.txt"
gzip -dc "$DOWNLOAD_DIR/GSE121141_series_matrix.txt.gz" > "$MATRIX" || { echo "FATAL: series matrix is not gzip" >&2; exit 1; }
grep -q '^!Series_type	"Methylation profiling by high throughput sequencing"' "$MATRIX" \
  || { echo "FATAL: series type changed" >&2; exit 1; }
grep '^!Sample_data_processing' "$MATRIX" | grep -c 'Bismark v0.15.0' > /dev/null \
  || { echo "FATAL: series matrix no longer documents Bismark v0.15.0" >&2; exit 1; }
n_mouse="$(grep '^!Sample_organism_ch1' "$MATRIX" | tr '\t' '\n' | grep -c '"Mus musculus"' || true)"
n_bs="$(grep '^!Sample_library_strategy' "$MATRIX" | tr '\t' '\n' | grep -c '"Bisulfite-Seq"' || true)"
[ "$n_mouse" = "$N_EXPECTED" ] && [ "$n_bs" = "$N_EXPECTED" ] \
  || { echo "FATAL: matrix organism/library counts $n_mouse/$n_bs != $N_EXPECTED" >&2; exit 1; }
grep '^!Sample_geo_accession' "$MATRIX" | tr '\t' '\n' > "$DOWNLOAD_DIR/gsm_accessions.txt"

# 3) Per-GSM bounded prefix, resumable, version-locked, validated.
check_identity() {  # url size last_modified -> exit on mismatch
  local url="$1" size="$2" lm="$3" head_out status length live_lm
  head_out="$(curl -sS -I -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 -A "$UA" \
    "$url" | tr -d '\r' || true)"
  status="$(printf '%s\n' "$head_out" | awk '/^HTTP\//{c=$2} END{print c}')"
  length="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{l=$2} END{print l}')"
  live_lm="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); l=$0} END{print l}')"
  if [ "$status" != "200" ] || [ "$length" != "$size" ] || [ "$live_lm" != "$lm" ]; then
    echo "FATAL: identity mismatch for $url: HTTP=$status size=$length (pinned $size)" \
         "last_modified='$live_lm' (pinned '$lm'); re-pin with discover.sh" >&2
    exit 1
  fi
}

: > "$DOWNLOAD_DIR/SHA256SUMS.part"
n_ok=0
while IFS=$'\t' read -r gsm title tissue age name size lm head_sha pinned_sha; do
  case "$gsm" in ''|'#'*) continue ;; esac
  case "$name" in
    "${gsm}_"*.fq.gz_bismark_bt2_pe.bismark.cov.gz) ;;
    *) echo "FATAL: unexpected file name $name" >&2; exit 1 ;;
  esac
  grep -qx "\"$gsm\"" "$DOWNLOAD_DIR/gsm_accessions.txt" || { echo "FATAL: $gsm not in series matrix" >&2; exit 1; }
  awk -F'\t' -v n="$name" -v s="$size" '$1=="File" && $2==n && $4==s {f=1} END{exit !f}' \
    "$DOWNLOAD_DIR/filelist.txt" || { echo "FATAL: $name ($size) not in filelist.txt" >&2; exit 1; }
  url="https://ftp.ncbi.nlm.nih.gov/geo/samples/${gsm:0:7}nnn/$gsm/suppl/$name"
  final="$DOWNLOAD_DIR/$gsm.prefix.gz"
  part="$final.part"
  chunk="$final.chunk"
  sidecar="$final.sha256"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$final" "$part" "$chunk" "$sidecar"
  if [ -s "$final" ] && [ -s "$sidecar" ] && [ "$(stat -c %s "$final")" = "$PREFIX_BYTES" ] \
     && [ "$(sha256sum "$final" | awk '{print $1}')" = "$(cat "$sidecar")" ]; then
    echo "cache_hit $gsm"
  else
    rm -f "$final" "$sidecar" "$chunk"
    check_identity "$url" "$size" "$lm"
    touch "$part"
    attempt=0
    while :; do
      have="$(stat -c %s "$part")"
      [ "$have" -ge "$PREFIX_BYTES" ] && break
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 30 ]; then
        echo "FATAL: $gsm prefix incomplete after $((attempt - 1)) attempts ($have/$PREFIX_BYTES)" >&2; exit 1
      fi
      rm -f "$chunk"
      code="$(curl -sS -L --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize "$((PREFIX_BYTES - have))" \
        -H "If-Range: $lm" -r "$have-$((PREFIX_BYTES - 1))" -A "$UA" \
        -o "$chunk" -w '%{http_code}' "$url" || true)"
      if [ "$code" = "206" ] && [ -f "$chunk" ]; then
        got="$(stat -c %s "$chunk")"
        if [ "$got" -gt "$((PREFIX_BYTES - have))" ]; then
          echo "FATAL: $gsm: server returned more bytes than requested ($got)" >&2; exit 1
        fi
        cat "$chunk" >> "$part"
        rm -f "$chunk"
      elif [ "$code" = "200" ]; then
        rm -f "$chunk" "$part"
        echo "FATAL: $gsm: HTTP 200 instead of 206 (object changed or Range ignored)" >&2; exit 1
      else
        echo "WARN: $gsm: range request returned HTTP '$code'; retrying" >&2
        rm -f "$chunk"; sleep 10
      fi
    done
    [ "$(stat -c %s "$part")" = "$PREFIX_BYTES" ] || { echo "FATAL: $gsm prefix size mismatch" >&2; exit 1; }
    check_identity "$url" "$size" "$lm"
    if ! out="$(python3 -I "$TOOL" check-prefix "$part" "$gsm" --head-sha "$head_sha")"; then
      echo "FATAL: $gsm failed semantic validation; removing it" >&2
      rm -f "$part"; exit 1
    fi
    echo "$out" | grep -v '^SHA256 '
    echo "$out" | awk '/^SHA256 /{print $2}' > "$sidecar"
    mv "$part" "$final"
  fi
  sha="$(cat "$sidecar")"
  if [ -n "${pinned_sha:-}" ] && [ "$sha" != "$pinned_sha" ]; then
    echo "FATAL: $gsm prefix SHA-256 $sha != pinned $pinned_sha" >&2; exit 1
  fi
  printf '%s  %s\n' "$sha" "$gsm.prefix.gz" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
  n_ok=$((n_ok + 1))
done < "$FILES"
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"
( cd "$DOWNLOAD_DIR" && sha256sum --check --status SHA256SUMS ) || { echo "FATAL: SHA256SUMS re-check failed" >&2; exit 1; }
[ "$n_ok" = "$N_EXPECTED" ] || { echo "FATAL: expected $N_EXPECTED prefixes, got $n_ok" >&2; exit 1; }
echo "prefixes_ok=$n_ok"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
