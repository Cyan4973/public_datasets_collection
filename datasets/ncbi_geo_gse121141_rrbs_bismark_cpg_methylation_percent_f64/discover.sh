#!/usr/bin/env bash
# Re-resolve the pinned GSE121141 coverage files into files.tsv.
#
# Small metadata probes only: filelist.txt, the series matrix (5 KB), one HEAD
# per GSM coverage file (Content-Length, Last-Modified) and a 64 KiB leading
# range GET per file (206 check + sha256 of the first 64 KiB, which the
# download re-checks against the 4 MiB prefix). The prefix_sha256 column is
# left empty here; the committed files.tsv has it filled from the first
# successful driver download's SHA256SUMS (2026-12-23), so later runs
# enforce the full 4 MiB prefix hash. Re-running discover.sh drops that pin.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-$(mktemp -d /tmp/gse121141_discover.XXXXXX)}"
SERIES_BASE="https://ftp.ncbi.nlm.nih.gov/geo/series/GSE121nnn/GSE121141"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
mkdir -p "$WORK/heads"
echo "work dir: $WORK"

curl -sS -f -L --max-time 120 -A "$UA" -o "$WORK/filelist.txt" "$SERIES_BASE/suppl/filelist.txt"
curl -sS -f -L --max-time 120 -A "$UA" -o "$WORK/matrix.txt.gz" "$SERIES_BASE/matrix/GSE121141_series_matrix.txt.gz"

: > "$WORK/heads.tsv"
awk -F'\t' '$1=="File"{print $2}' "$WORK/filelist.txt" | while read -r name; do
  gsm="${name%%_*}"
  url="https://ftp.ncbi.nlm.nih.gov/geo/samples/${gsm:0:7}nnn/$gsm/suppl/$name"
  head_out="$(curl -sS -I -L --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$url" | tr -d '\r')"
  length="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{l=$2} END{print l}')"
  lm="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); l=$0} END{print l}')"
  code="$(curl -sS -L --retry 5 --retry-delay 3 --max-time 120 -A "$UA" -r 0-65535 \
    -o "$WORK/heads/$gsm.gz" -w '%{http_code}' "$url")"
  sha="$(sha256sum "$WORK/heads/$gsm.gz" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$length" "$lm" "$code" "$sha" >> "$WORK/heads.tsv"
done

python3 -I "$RECIPE_DIR/scripts/rrbs_cov.py" assemble-pins \
  --filelist "$WORK/filelist.txt" --matrix "$WORK/matrix.txt.gz" \
  --heads "$WORK/heads.tsv" --out "$RECIPE_DIR/files.tsv"
