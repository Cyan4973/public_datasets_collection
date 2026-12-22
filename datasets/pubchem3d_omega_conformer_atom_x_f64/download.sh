#!/usr/bin/env bash
# Download the 24 pinned PubChem3D 01_conf_per_cmpd SDF shards listed in
# shards.tsv (name, exact Content-Length, Last-Modified, sha256) plus the
# directory README carrying the NCBI Fair Use Disclaimer.
#
# Drift policy: NCBI regenerates these shards (the 2026-12 listing is dated
# 2026-12-19/20). Before fetching, each shard's HEAD must report the pinned
# Content-Length and Last-Modified; otherwise the script stops with a re-pin
# hint. It never substitutes a different file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pubchem3d_omega_conformer_atom_x_f64"
BASE_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Compound_3D/01_conf_per_cmpd/SDF"
README_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Compound_3D/01_conf_per_cmpd/README"
SHARDS="$RECIPE_DIR/shards.tsv"
TOOL="$RECIPE_DIR/scripts/pubchem3d_x.py"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fsize() { if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi; }

repin_hint() {
  echo "HINT: NCBI regenerates Compound_3D shards periodically. Re-pin shards.tsv" >&2
  echo "      (size, Last-Modified, sha256) from the live listing with discover.sh;" >&2
  echo "      do not swap in other files silently." >&2
}

# 1) License / provenance text.
curl -fsS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 --max-filesize 1000000 \
  -A "$UA" -o "$DOWNLOAD_DIR/README.part" "$README_URL"
mv "$DOWNLOAD_DIR/README.part" "$DOWNLOAD_DIR/README_01_conf_per_cmpd"
flat="$(tr -s ' \n\t' ' ' < "$DOWNLOAD_DIR/README_01_conf_per_cmpd")"
for phrase in "NCBI itself places no restrictions on the use or distribution of the data contained therein" \
              "MMFF94s force field" "one diverse conformer per Compound|default conformer per compound"; do
  if ! printf '%s' "$flat" | grep -Eq "$phrase"; then
    echo "FATAL: README no longer contains: $phrase" >&2
    exit 1
  fi
done
echo "license_text_ok=1 readme_sha256=$(sha256sum "$DOWNLOAD_DIR/README_01_conf_per_cmpd" | awk '{print $1}')"

# 2) Shards.
observed="$DOWNLOAD_DIR/observed_sha256.tsv"
: > "$observed.new"
n=0
total=0
while IFS=$'\t' read -r name size lastmod sha; do
  [ "$name" = "shard" ] && continue
  [ -z "$name" ] && continue
  n=$((n + 1))
  final="$DOWNLOAD_DIR/$name"
  part="$final.part"
  marker="$final.validated"
  url="$BASE_URL/$name"

  if [ -f "$final" ] && [ -f "$marker" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ "$(fsize "$final")" = "$size" ]; then
    have_sha="$(cat "$marker")"
    if [ -z "$sha" ] || [ "$have_sha" = "$sha" ]; then
      echo "cache_hit shard=$name bytes=$size sha256=$have_sha"
      printf '%s\t%s\n' "$name" "$have_sha" >> "$observed.new"
      total=$((total + size))
      continue
    fi
    echo "WARN: cached $name sha256 $have_sha != pinned $sha; refetching" >&2
  fi
  rm -f "$final" "$marker"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$part"

  # Upstream identity check before transferring (or resuming) any bytes.
  head_out="$(curl -sS -I -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 -A "$UA" "$url" | tr -d '\r' || true)"
  status="$(printf '%s\n' "$head_out" | awk '/^HTTP\//{c=$2} END{print c}')"
  length="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{l=$2} END{print l}')"
  lm="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="last-modified:"{$1=""; sub(/^ /,""); m=$0} END{print m}')"
  if [ "$status" != "200" ] || [ "$length" != "$size" ] || [ "$lm" != "$lastmod" ]; then
    echo "FATAL: upstream drift for $name: HTTP=$status length=$length (pinned $size) last-modified='$lm' (pinned '$lastmod')" >&2
    repin_hint
    exit 1
  fi

  if [ "$(fsize "$part")" -gt "$size" ]; then
    rm -f "$part"
  fi
  attempt=0
  while [ "$(fsize "$part")" != "$size" ]; do
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 8 ]; then
      echo "FATAL: $name still incomplete after 8 curl runs" >&2
      exit 1
    fi
    echo "fetch shard=$name attempt=$attempt have=$(fsize "$part")/$size"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -sS -A "$UA" -o "$part" "$url" || {
        echo "WARN: curl exited $? for $name; resuming" >&2; sleep 10; }
    if [ "$(fsize "$part")" -gt "$size" ]; then
      echo "FATAL: $name grew past the pinned size" >&2; rm -f "$part"; exit 1
    fi
  done

  # Semantic validation: gzip integrity + full V2000 structural parse.
  if [ "$(head -c 3 "$part" | od -An -tx1 | tr -d ' \n')" != "1f8b08" ]; then
    echo "FATAL: $name is not gzip" >&2; rm -f "$part"; exit 1
  fi
  got_sha="$(sha256sum "$part" | awk '{print $1}')"
  if [ -n "$sha" ] && [ "$got_sha" != "$sha" ]; then
    echo "FATAL: $name sha256 $got_sha != pinned $sha" >&2
    rm -f "$part"; repin_hint; exit 1
  fi
  if ! python3 -I "$TOOL" validate --path "$part" --name "$name"; then
    echo "FATAL: $name failed semantic validation" >&2; rm -f "$part"; exit 1
  fi
  mv "$part" "$final"
  printf '%s\n' "$got_sha" > "$marker"
  printf '%s\t%s\n' "$name" "$got_sha" >> "$observed.new"
  [ -z "$sha" ] && echo "UNPINNED sha256 recorded: $name $got_sha (copy into shards.tsv)"
  total=$((total + size))
  echo "ok shard=$name bytes=$size sha256=$got_sha"
done < "$SHARDS"
mv "$observed.new" "$observed"

if [ "$n" -ne 24 ]; then
  echo "FATAL: expected 24 shards in shards.tsv, found $n" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID shards=$n bytes=$total"
