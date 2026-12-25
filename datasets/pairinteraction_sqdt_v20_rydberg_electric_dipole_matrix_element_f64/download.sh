#!/usr/bin/env bash
# Fetch only the pinned matrix_elements_d.parquet zip members (plus each zip's
# central directory and the repo's license/README/pyproject at the v2.0 tag
# commit) from the pairinteraction/database-sqdt v2.0 GitHub release.
#
# Release-asset URLs 302-redirect to short-lived signed
# release-assets.githubusercontent.com URLs, so every request is made against
# the stable github.com/.../releases/download/v2.0/<asset> URL with -L.
# The CDN rejects suffix ranges (bytes=-N), so all ranges are explicit
# start-end ranges computed from the pinned zip sizes / offsets in
# resources.tsv. Member fetches resume manually (curl cannot combine -C with
# -r): each attempt requests the remaining byte range, requires HTTP 206, and
# appends what arrived.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pairinteraction_sqdt_v20_rydberg_electric_dipole_matrix_element_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RELEASE_BASE="https://github.com/pairinteraction/database-sqdt/releases/download/v2.0"
TAG_COMMIT="6249b129ebe69a5b6291d8af34dd7d06b07e7c2d"
RAW_BASE="https://raw.githubusercontent.com/pairinteraction/database-sqdt/$TAG_COMMIT"
UA="openzl-public-datasets-pairinteraction-sqdt/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/sqdt_d.py"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() { # url out sha256
  local url="$1" out="$2" sha="$3"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || {
    echo "FATAL: sha256 mismatch for $out ($url)" >&2
    exit 1
  }
  echo "pinned_ok file=$(basename "$out") sha256=$sha"
}

fetch_small "$RAW_BASE/LICENSE.txt" "$DL/LICENSE.txt" c1178e1e3a8d3c9ba112168b6bfd080fda38f40035d2949026ca57d094e0c0a8
fetch_small "$RAW_BASE/README.md" "$DL/README.md" b83f5293f1dde8489f3e10e29bfa660beb3b2dd874d0f35fbadd51191d924a49
fetch_small "$RAW_BASE/pyproject.toml" "$DL/pyproject.toml" 60ab626af262a4b8b42a70c648460d4a317840d2b517dfd1f62e3dabaa0bf449
grep -q '^MIT License' "$DL/LICENSE.txt" || { echo "FATAL: LICENSE.txt is not MIT" >&2; exit 1; }
grep -q 'Database tables are available through \[GitHub Releases\]' "$DL/README.md" || {
  echo "FATAL: README no longer points to the release tables" >&2
  exit 1
}
grep -q '^license = "MIT"' "$DL/pyproject.toml" || { echo "FATAL: pyproject license is not MIT" >&2; exit 1; }

# fetch_range url start length out : resumable exact byte range into out
fetch_range() {
  local url="$1" start="$2" len="$3" out="$4"
  local part="$out.part" chunk="$out.chunk" have code attempt=0
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$len" ]; then
    echo "cache_hit file=$(basename "$out") bytes=$len"
    return 0
  fi
  rm -f "$out"
  touch "$part"
  while :; do
    have="$(stat -c %s "$part")"
    if [ "$have" -gt "$len" ]; then
      echo "FATAL: $part grew past the requested range ($have > $len)" >&2
      rm -f "$part"
      exit 1
    fi
    [ "$have" -eq "$len" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then
      echo "FATAL: range fetch of $(basename "$out") did not complete after 30 attempts" >&2
      exit 1
    fi
    rm -f "$chunk"
    code="$(curl --silent --show-error --location --user-agent "$UA" \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --range "$((start + have))-$((start + len - 1))" \
      --write-out '%{http_code}' --output "$chunk" "$url" || true)"
    if [ "$code" = "206" ] && [ -f "$chunk" ]; then
      cat "$chunk" >> "$part"
    else
      echo "warn: attempt=$attempt http_code=$code for $(basename "$out"); retrying" >&2
      sleep 5
    fi
    rm -f "$chunk"
  done
  mv "$part" "$out"
  echo "fetched file=$(basename "$out") bytes=$len offset=$start"
}

total=0
while IFS=$'\t' read -r species zip_bytes member lho nlen elen comp unc crc cd_off cd_size; do
  [ "$species" = "species" ] && continue
  url="$RELEASE_BASE/${species}_v2.0.zip"

  # 1. Central directory + EOCD: confirms the pinned zip size, member offset,
  #    CRC32 and sizes are still what this release serves.
  cd_out="$DL/${species}_central_directory.bin"
  cd_len=$((cd_size + 22))
  if [ "$((cd_off + cd_len))" != "$zip_bytes" ]; then
    echo "FATAL: resources.tsv inconsistent for $species" >&2
    exit 1
  fi
  hdr="$(mktemp)"
  code="$(curl --silent --show-error --location --fail --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --user-agent "$UA" --range "$cd_off-$((zip_bytes - 1))" \
    --dump-header "$hdr" --write-out '%{http_code}' --output "$cd_out" "$url")"
  served_total="$(grep -i '^content-range:' "$hdr" | tail -1 | tr -d '\r' | sed 's#.*/##')"
  rm -f "$hdr"
  if [ "$code" != "206" ] || [ "$served_total" != "$zip_bytes" ]; then
    echo "FATAL: $species zip: http=$code served_total=$served_total pinned=$zip_bytes" >&2
    exit 1
  fi
  $PY check-cd --resources "$RECIPE_DIR/resources.tsv" --species "$species" --file "$cd_out"

  # 2. The matrix_elements_d.parquet member: local header + deflate data only.
  mem_out="$DL/${species}_matrix_elements_d.zipmember"
  mem_len=$((30 + nlen + elen + comp))
  fetch_range "$url" "$lho" "$mem_len" "$mem_out"
  if ! $PY check-member --repo-root "$REPO_ROOT" --resources "$RECIPE_DIR/resources.tsv" \
    --species "$species" --file "$mem_out"; then
    echo "FATAL: $species member failed validation; removing it so a re-run refetches" >&2
    rm -f "$mem_out"
    exit 1
  fi
  total=$((total + mem_len + cd_len))
done < "$RECIPE_DIR/resources.tsv"

echo "download_ok members=8 range_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
