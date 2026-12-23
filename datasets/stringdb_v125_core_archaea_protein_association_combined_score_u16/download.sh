#!/usr/bin/env bash
# Fetch the STRING v12.5 species table, the licence page, and the 77 pinned
# core-Archaea protein.links network files. Each file is size-pinned from the
# 2026-08-01 directory listing; any missing file or size change is fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="stringdb_v125_core_archaea_protein_association_combined_score_u16"
BASE="https://stringdb-downloads.org/download"
SPECIES_URL="$BASE/species.v12.5.txt"
SPECIES_SHA256="4bb4c99c14db8d695decadf3b403a5b87ac490b468a842cbc54ec2e412400fec"
SPECIES_BYTES=1023159
LICENSE_URL="https://string-db.org/cgi/access"
LINKS_BASE="$BASE/protein.links.v12.5"
PINS="$RECIPE_DIR/organisms_pinned.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-stringdb/1.0"

mkdir -p "$DOWNLOAD_DIR/links" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Species table (pinned sha256) and organism selection.
species="$DOWNLOAD_DIR/meta/species.v12.5.txt"
if [ ! -s "$species" ] || ! printf '%s  %s\n' "$SPECIES_SHA256" "$species" | sha256sum --check --status; then
  rm -f "$species.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$species.part" "$SPECIES_URL"
  mv "$species.part" "$species"
fi
[ "$(wc -c < "$species" | tr -d ' ')" = "$SPECIES_BYTES" ] || { echo "FATAL: species table size changed" >&2; exit 1; }
printf '%s  %s\n' "$SPECIES_SHA256" "$species" | sha256sum --check --status || { echo "FATAL: species table sha256 changed" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/stringlinks.py" select --pins "$PINS" --species "$species"

# 2. Licence page: must still carry the CC BY 4.0 grant covering download files and individual scores.
license_html="$DOWNLOAD_DIR/meta/string_access.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 2000000 --user-agent "$UA" --output "$license_html.part" "$LICENSE_URL"
mv "$license_html.part" "$license_html"
python3 -I - "$license_html" <<'PY'
import html, re, sys
t = html.unescape(re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read()))
t = re.sub(r"\s+", " ", t)
need = [
    "All data and download files in STRING are freely available under the Creative Commons Attribution 4.0 (CC BY 4.0) licence",
    "individual scores and data points",
]
for n in need:
    if n not in t:
        raise SystemExit(f"FATAL: licence page no longer contains: {n!r}")
print("license_ok=CC-BY-4.0")
PY

# 3. The 77 organism network files (resumable, stall-bounded, size-pinned).
total=0
n=0
while IFS=$'\t' read -r taxid size name; do
  [ "$taxid" = "taxid" ] && continue
  f="$taxid.protein.links.v12.5.txt.gz"
  out="$DOWNLOAD_DIR/links/$f"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit taxid=$taxid bytes=$size"
  else
    rm -f "$out"
    if [ -s "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then rm -f "$out.part"; fi
    echo "fetch taxid=$taxid expected_bytes=$size name=$name"
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$LINKS_BASE/$f" < /dev/null
    got="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$got" != "$size" ]; then
      echo "FATAL: $f size $got != pinned $size (upstream file changed or truncated)" >&2
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  gzip -t "$out" || { echo "FATAL: $f is not a valid gzip stream" >&2; exit 1; }
  total=$((total + size))
  n=$((n + 1))
done < "$PINS"
[ "$n" = 77 ] || { echo "FATAL: expected 77 organisms, got $n" >&2; exit 1; }
[ "$total" = 117380541 ] || { echo "FATAL: total bytes $total != 117380541" >&2; exit 1; }

# 4. Semantic check of every row (header, taxid prefixes, 150..999 integer scores) and sha256 inventory.
python3 -I "$RECIPE_DIR/scripts/stringlinks.py" check --pins "$PINS" \
  --downloads "$DOWNLOAD_DIR" --inventory "$DOWNLOAD_DIR/inventory.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n bytes=$total"
