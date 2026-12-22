#!/usr/bin/env bash
# Download a pinned leading 8 MiB byte-range prefix of each of 40 evenly
# spaced PubChem Compound CURRENT-Full SDF shards (shards.tsv), plus the
# PubChem READMEs that carry the NCBI Fair Use Disclaimer.
#
# CURRENT-Full is a "running" dump: a shard is rewritten whenever one of its
# records changes. Each shard's identity (published MD5, Content-Length,
# Last-Modified) is pinned in shards.tsv and checked before and after the
# range fetch; every range request carries If-Range so all segments come
# from the same object version. On a mismatch the script stops with a
# re-pin hint (bash discover.sh, remove the old downloads, re-run).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pubchem_compound_sdf_2d_depiction_atom_x_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/CURRENT-Full/SDF"
COMPOUND_README_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/README"
SDF_README_URL="$BASE_URL/README-Compound-SDF"
SHARDS="$RECIPE_DIR/shards.tsv"
TOOL="$RECIPE_DIR/scripts/pubchem_sdf2d.py"
PREFIX_BYTES=8388608   # 8 MiB leading range of each gzip shard
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

repin_hint() {
  echo "HINT: PubChem regenerated this CURRENT-Full shard after the recipe was pinned." >&2
  echo "      Re-pin with: bash $RECIPE_DIR/discover.sh ; then remove" >&2
  echo "      $DOWNLOAD_DIR/*.prefix.gz* and re-run download.sh (build/verify follow the new pins)." >&2
}

fetch_small() {
  local url="$1" out="$2" code
  code="$(curl -sS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --max-filesize 1000000 -A "$UA" -o "$out.part" -w '%{http_code}' "$url" || true)"
  if [ "$code" != "200" ]; then
    rm -f "$out.part"; echo "FATAL: HTTP '$code' for $url" >&2; exit 1
  fi
  mv "$out.part" "$out"
}

# 1) License evidence: the NCBI Fair Use Disclaimer in both READMEs.
fetch_small "$COMPOUND_README_URL" "$DOWNLOAD_DIR/README-Compound-FTP"
fetch_small "$SDF_README_URL" "$DOWNLOAD_DIR/README-Compound-SDF"
for f in README-Compound-FTP README-Compound-SDF; do
  tr -s ' \n' ' ' < "$DOWNLOAD_DIR/$f" | grep -q "NCBI itself places no restrictions on the use or distribution of the data contained therein" || {
    echo "FATAL: $f no longer carries the expected NCBI Fair Use Disclaimer" >&2; exit 1; }
done
grep -q "Compound_000000001_000500000.sdf.gz" "$DOWNLOAD_DIR/README-Compound-SDF" || {
  echo "FATAL: README-Compound-SDF no longer documents the CID-range shard naming" >&2; exit 1; }
echo "license_text_ok=1"

# 2) Live listing must still contain every pinned shard.
fetch_small "$BASE_URL/" "$DOWNLOAD_DIR/listing.html"
n_live="$(grep -o 'href="Compound_[0-9]\{9\}_[0-9]\{9\}\.sdf\.gz"' "$DOWNLOAD_DIR/listing.html" | sort -u | wc -l | tr -d ' ')"
echo "live_shards=$n_live"
[ "$n_live" -ge 300 ] || { echo "FATAL: implausible live shard count $n_live" >&2; exit 1; }

check_identity() {  # name size last_modified md5 -> exit on mismatch
  local name="$1" size="$2" lm="$3" md5="$4" head_out status length live_lm live_md5
  live_md5="$(curl -sS -f -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 -A "$UA" \
    "$BASE_URL/$name.md5" | awk -v f="$name" '$2==f{print $1}' || true)"
  head_out="$(curl -sS -I -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 -A "$UA" \
    "$BASE_URL/$name" | tr -d '\r' || true)"
  status="$(printf '%s\n' "$head_out" | awk '/^HTTP\//{c=$2} END{print c}')"
  length="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{l=$2} END{print l}')"
  live_lm="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); l=$0} END{print l}')"
  if [ "$status" != "200" ] || [ "$live_md5" != "$md5" ] || [ "$length" != "$size" ] || [ "$live_lm" != "$lm" ]; then
    echo "FATAL: identity mismatch for $name: HTTP=$status md5=$live_md5 (pinned $md5)" \
         "size=$length (pinned $size) last_modified='$live_lm' (pinned '$lm')" >&2
    repin_hint; exit 1
  fi
}

# 3) Per-shard bounded prefix, resumable, version-locked, validated.
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
n_ok=0
while IFS=$'\t' read -r name size lm md5 pinned_sha; do
  case "$name" in ''|'#'*) continue ;; esac
  stem="${name%.sdf.gz}"
  final="$DOWNLOAD_DIR/$stem.prefix.gz"
  part="$final.part"
  chunk="$final.chunk"
  sidecar="$final.sha256"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$final" "$part" "$chunk" "$sidecar"
  if [ -s "$final" ] && [ -s "$sidecar" ] && [ "$(stat -c %s "$final")" = "$PREFIX_BYTES" ] \
     && [ "$(sha256sum "$final" | awk '{print $1}')" = "$(cat "$sidecar")" ]; then
    echo "cache_hit $stem"
  else
    rm -f "$final" "$sidecar" "$chunk"
    check_identity "$name" "$size" "$lm" "$md5"
    touch "$part"
    attempt=0
    while :; do
      have="$(stat -c %s "$part")"
      [ "$have" -ge "$PREFIX_BYTES" ] && break
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 30 ]; then
        echo "FATAL: $stem prefix incomplete after $((attempt - 1)) attempts ($have/$PREFIX_BYTES)" >&2; exit 1
      fi
      rm -f "$chunk"
      code="$(curl -sS -L --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize "$((PREFIX_BYTES - have))" \
        -H "If-Range: $lm" -r "$have-$((PREFIX_BYTES - 1))" -A "$UA" \
        -o "$chunk" -w '%{http_code}' "$BASE_URL/$name" || true)"
      if [ "$code" = "206" ] && [ -f "$chunk" ]; then
        got="$(stat -c %s "$chunk")"
        if [ "$got" -gt "$((PREFIX_BYTES - have))" ]; then
          echo "FATAL: $stem: server returned more bytes than requested ($got)" >&2; exit 1
        fi
        cat "$chunk" >> "$part"
        rm -f "$chunk"
      elif [ "$code" = "200" ]; then
        # If-Range failed (object changed) or Range ignored: never mix versions.
        rm -f "$chunk" "$part"
        echo "FATAL: $stem: HTTP 200 instead of 206 (object changed or Range ignored)" >&2
        repin_hint; exit 1
      else
        echo "WARN: $stem: range request returned HTTP '$code'; retrying" >&2
        rm -f "$chunk"; sleep 10
      fi
    done
    [ "$(stat -c %s "$part")" = "$PREFIX_BYTES" ] || { echo "FATAL: $stem prefix size mismatch" >&2; exit 1; }
    # Identity must still hold after the fetch.
    check_identity "$name" "$size" "$lm" "$md5"
    if ! out="$(python3 -I "$TOOL" check-prefix "$part" "$name")"; then
      echo "FATAL: $stem failed semantic validation; removing it" >&2
      rm -f "$part"; exit 1
    fi
    echo "$out" | grep -v '^SHA256 '
    echo "$out" | awk '/^SHA256 /{print $2}' > "$sidecar"
    mv "$part" "$final"
  fi
  sha="$(cat "$sidecar")"
  if [ -n "${pinned_sha:-}" ] && [ "$sha" != "$pinned_sha" ]; then
    echo "FATAL: $stem prefix SHA-256 $sha != pinned $pinned_sha" >&2; repin_hint; exit 1
  fi
  printf '%s  %s\n' "$sha" "$stem.prefix.gz" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
  n_ok=$((n_ok + 1))
done < "$SHARDS"
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"
( cd "$DOWNLOAD_DIR" && sha256sum --check --status SHA256SUMS ) || { echo "FATAL: SHA256SUMS re-check failed" >&2; exit 1; }
[ "$n_ok" = 40 ] || { echo "FATAL: expected 40 shard prefixes, got $n_ok" >&2; exit 1; }
echo "prefixes_ok=$n_ok"
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
