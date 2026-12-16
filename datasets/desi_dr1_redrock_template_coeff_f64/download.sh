#!/usr/bin/env bash
# Fetch the 2,000 pinned DESI DR1 iron main/dark redrock-main-dark-<hp>.fits
# files (whole files, 0.05-3 MB each) plus each healpix directory's published
# sha256sum file, then validate every file: SHA-256 against the published
# digest, FITS structure walked to end of file, REDSHIFTS/COEFF layout parsed
# from the header cards, healpix/survey/program/redrock version, and per-row
# SPECTYPE/SUBTYPE/NCOEFF/zero-padding consistency. Invalid files are deleted so a
# re-run refetches only those.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="desi_dr1_redrock_template_coeff_f64"
PINS="$RECIPE_DIR/pinned_healpix.tsv"
PINS_SHA256="457591f4a187679da17dbe7609665458630ce97e7c8b6470ae391129f4938aa2"
HELPER="$RECIPE_DIR/scripts/redrock_coeff.py"
FETCH_ONE="$RECIPE_DIR/scripts/fetch_one.sh"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-desi-dr1-redrock/1.0"
LICENSE_URL="https://data.desi.lbl.gov/public/dr1/LICENSE.md"
BASE="https://data.desi.lbl.gov/public/dr1/spectro/redux/iron/healpix/main/dark"
JOBS="${JOBS:-4}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

echo "$PINS_SHA256  $PINS" | sha256sum -c --quiet
python3 -I "$HELPER" selftest

# License evidence: the DR1 license file must still grant CC BY 4.0.
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 1000000 \
  --user-agent "$UA" -o "$DOWNLOAD_DIR/LICENSE.md.part" "$LICENSE_URL"
mv "$DOWNLOAD_DIR/LICENSE.md.part" "$DOWNLOAD_DIR/LICENSE.md"
if ! tr -s ' \n' ' ' < "$DOWNLOAD_DIR/LICENSE.md" | grep -q 'licensed under the Creative Commons Attribution 4.0 International License'; then
  echo "FATAL: DESI DR1 LICENSE.md no longer states CC BY 4.0" >&2
  exit 1
fi
echo "license_ok url=$LICENSE_URL"

# Liveness: one-byte range GET against the first pinned file.
read -r hp0 grp0 < <(awk -F'\t' 'NR==2{print $1, $2}' "$PINS")
code="$(curl -sS -L --max-time 60 -r 0-0 -o /dev/null -w '%{http_code}' --user-agent "$UA" \
  "$BASE/$grp0/$hp0/redrock-main-dark-$hp0.fits" || true)"
if [ "$code" != "206" ] && [ "$code" != "200" ]; then
  echo "FATAL: liveness probe returned http=$code" >&2
  exit 1
fi
echo "liveness_ok http=$code"

n_pins=$(($(wc -l < "$PINS") - 1))
echo "fetching $n_pins healpix files with $JOBS workers"
export FETCH_ONE DOWNLOAD_DIR
set +e
# One "HEALPIX GROUP" pair per call; bash -c receives them as $0 and $1.
awk -F'\t' 'NR>1{print $1, $2}' "$PINS" \
  | xargs -P "$JOBS" -n 2 bash -c 'bash "$FETCH_ONE" "$0" "$1" "$DOWNLOAD_DIR"'
fetch_rc=$?
set -e
echo "fetch_loop rc=$fetch_rc"

python3 -I "$HELPER" validate-all --pins "$PINS" --download-dir "$DOWNLOAD_DIR"
if [ "$fetch_rc" != 0 ]; then
  echo "FATAL: some fetches failed (rc=$fetch_rc); re-run download.sh" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
