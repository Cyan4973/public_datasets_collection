#!/usr/bin/env bash
# Download a pinned leading byte-range prefix of PubChem CID-Mass.gz
# (Compound Monthly snapshot 2026-12-01) plus its published MD5 and README
# files. Only the prefix is fetched: the build keeps the complete 500,000-CID
# blocks it contains (about 400 MB of float64 primary output).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="pubchem_cid_monoisotopic_mass_f64"
SNAPSHOT="2026-12-01"
BASE_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/Monthly/$SNAPSHOT/Extras"
MASS_URL="$BASE_URL/CID-Mass.gz"
MD5_URL="$BASE_URL/CID-Mass.gz.md5"
README_EXTRAS_URL="$BASE_URL/README-Extras"
FTP_README_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/README"

# Identity of the full upstream object (from the snapshot listing / HEAD).
EXPECTED_FULL_BYTES=1395883350
EXPECTED_FULL_MD5="6936e32875695984c0fa2cf8d1b3f3a6"
EXPECTED_README_EXTRAS_SHA256="25cb8d5b4774b5be54bba8f9ddc91c1d7578afd7e9167c5ab3f6e77b05a1dbc4"
# Pinned prefix length (640 MiB). Changing it changes the realized block set.
PREFIX_BYTES=671088640
# SHA-256 of the exact prefix bytes; recorded after the first validated
# download. When non-empty it is enforced.
EXPECTED_PREFIX_SHA256="d60049bb89a7a32e8cffa3062162f2f720aa00938240f78d25d69fbdd958d7ff"
MIN_COMPLETE_BLOCKS=50

DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID snapshot=$SNAPSHOT"

rotation_hint() {
  echo "HINT: PubChem keeps only a few Compound/Monthly snapshots (2026-09-01..2026-12-01 when" >&2
  echo "      this recipe was written). If $SNAPSHOT has rotated out, re-pin SNAPSHOT, the full" >&2
  echo "      size/MD5, the README-Extras hash and the prefix hash to a current snapshot." >&2
}

fetch_small() {
  local url="$1" out="$2"
  local code
  code="$(curl -sS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --max-filesize 1000000 -A "$UA" -o "$out.part" -w '%{http_code}' "$url" || true)"
  if [ "$code" != "200" ]; then
    rm -f "$out.part"
    echo "FATAL: HTTP '$code' for $url" >&2
    [ "$code" = "404" ] && rotation_hint
    exit 1
  fi
  mv "$out.part" "$out"
}

# 1) Published MD5 of the pinned snapshot object.
fetch_small "$MD5_URL" "$DOWNLOAD_DIR/CID-Mass.gz.md5"
published_md5="$(awk '$2=="CID-Mass.gz"{print $1}' "$DOWNLOAD_DIR/CID-Mass.gz.md5")"
if [ "$published_md5" != "$EXPECTED_FULL_MD5" ]; then
  echo "FATAL: published MD5 '$published_md5' != pinned $EXPECTED_FULL_MD5 (snapshot changed?)" >&2
  exit 1
fi
echo "published_md5_ok=$published_md5"

# 2) README-Extras (documents the CID-Mass.gz layout) and the FTP README
#    (Fair Use Disclaimer: NCBI places no restrictions on use or distribution).
fetch_small "$README_EXTRAS_URL" "$DOWNLOAD_DIR/README-Extras"
echo "$EXPECTED_README_EXTRAS_SHA256  $DOWNLOAD_DIR/README-Extras" | sha256sum --check --status || {
  echo "FATAL: README-Extras SHA-256 mismatch" >&2; exit 1; }
grep -q "monoisotopic and exact masses" "$DOWNLOAD_DIR/README-Extras" || {
  echo "FATAL: README-Extras no longer documents the CID-Mass layout" >&2; exit 1; }
fetch_small "$FTP_README_URL" "$DOWNLOAD_DIR/pubchem_README"
tr -s ' \n' ' ' < "$DOWNLOAD_DIR/pubchem_README" | grep -q "NCBI itself places no restrictions on the use or distribution of the data" || {
  echo "FATAL: PubChem FTP README no longer carries the expected Fair Use Disclaimer" >&2; exit 1; }
echo "license_text_ok=1"

# 3) Identity of the full object: HEAD must give the pinned size.
head_out="$(curl -sS -I -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 -A "$UA" "$MASS_URL" | tr -d '\r' || true)"
status="$(printf '%s\n' "$head_out" | awk '/^HTTP\//{c=$2} END{print c}')"
length="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{l=$2} END{print l}')"
if [ "$status" != "200" ]; then
  echo "FATAL: HEAD $MASS_URL returned HTTP '$status'" >&2
  [ "$status" = "404" ] && rotation_hint
  exit 1
fi
if [ "$length" != "$EXPECTED_FULL_BYTES" ]; then
  echo "FATAL: full object size '$length' != pinned $EXPECTED_FULL_BYTES" >&2
  exit 1
fi
echo "full_object_ok bytes=$length md5=$EXPECTED_FULL_MD5"

# 4) Resumable bounded byte-range prefix.
prefix="$DOWNLOAD_DIR/CID-Mass.prefix.gz"
part="$prefix.part"
chunk="$prefix.chunk"
if [ -s "$prefix" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
   && [ "$(wc -c < "$prefix" | tr -d ' ')" = "$PREFIX_BYTES" ]; then
  echo "cache_hit path=$prefix"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$prefix" "$part" "$chunk"
  rm -f "$prefix" "$chunk"
  touch "$part"
  attempt=0
  while :; do
    have="$(wc -c < "$part" | tr -d ' ')"
    [ "$have" -ge "$PREFIX_BYTES" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 40 ]; then
      echo "FATAL: prefix still incomplete after $((attempt - 1)) attempts ($have/$PREFIX_BYTES bytes)" >&2
      exit 1
    fi
    echo "range attempt=$attempt bytes=$have-$((PREFIX_BYTES - 1))"
    rm -f "$chunk"
    code="$(curl -sS -L --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((PREFIX_BYTES - have))" \
      -r "$have-$((PREFIX_BYTES - 1))" -A "$UA" -o "$chunk" -w '%{http_code}' "$MASS_URL" || true)"
    if [ "$code" = "206" ] && [ -f "$chunk" ]; then
      got="$(wc -c < "$chunk" | tr -d ' ')"
      if [ "$got" -gt "$((PREFIX_BYTES - have))" ]; then
        echo "FATAL: server returned more bytes than requested ($got)" >&2; exit 1
      fi
      cat "$chunk" >> "$part"
      rm -f "$chunk"
    elif [ "$code" = "200" ]; then
      echo "FATAL: server ignored the Range request (HTTP 200)" >&2; rm -f "$chunk"; exit 1
    elif [ "$code" = "404" ]; then
      rotation_hint; exit 1
    else
      echo "WARN: range request returned HTTP '$code'; retrying" >&2
      rm -f "$chunk"
      sleep 10
    fi
  done
  if [ "$(wc -c < "$part" | tr -d ' ')" != "$PREFIX_BYTES" ]; then
    echo "FATAL: prefix size mismatch" >&2; exit 1
  fi
  mv "$part" "$prefix"
fi

# 5) Semantic validation of the prefix bytes.
if [ "$(head -c 3 "$prefix" | od -An -tx1 | tr -d ' \n')" != "1f8b08" ]; then
  echo "FATAL: prefix is not a gzip stream" >&2; exit 1
fi
prefix_sha256="$(sha256sum "$prefix" | awk '{print $1}')"
echo "prefix_bytes=$PREFIX_BYTES prefix_sha256=$prefix_sha256"
if [ -n "$EXPECTED_PREFIX_SHA256" ] && [ "$prefix_sha256" != "$EXPECTED_PREFIX_SHA256" ]; then
  echo "FATAL: prefix SHA-256 mismatch (expected $EXPECTED_PREFIX_SHA256)" >&2; exit 1
fi
python3 -I "$RECIPE_DIR/scripts/pubchem_mass.py" validate-prefix \
  --prefix "$prefix" --min-blocks "$MIN_COMPLETE_BLOCKS"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
