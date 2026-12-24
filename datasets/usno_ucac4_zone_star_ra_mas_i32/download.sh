#!/usr/bin/env bash
# Download 100 pinned UCAC4 binary zone files (every 9th zone, z005..z896)
# plus the catalogue md5 list and documentation from the CfA VizieR mirror
# (CDS primary as fallback). Every zone is checked against its pinned size and
# the published md5, then semantically validated (78-byte records, RA range,
# RA sorted, SPD inside the zone band).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usno_ucac4_zone_star_ra_mas_i32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"

PRIMARY_BASE="https://vizier.cfa.harvard.edu/ftp/cats/I/322A/UCAC4"
FALLBACK_BASE="https://cdsarc.cds.unistra.fr/ftp/I/322A/UCAC4"
MD5LIST_SHA256="db532670350f7c285ec5e8c79c543a6d534be31107cbcfb45b30b549d412b234"
MD5LIST_BYTES=35149
DOC_SHA256="88f3558358b9d1899bae1ccaaa54c43a6e09518b5e33048b6e7ee92671660956"
DOC_BYTES=94310
UA="openzl-public-datasets-ucac4/1.0"

mkdir -p "$DL/u4b" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# fetch <relative path under UCAC4/> <dest> <expected bytes>
fetch() {
  local rel="$1" dest="$2" bytes="$3" base have
  for base in "$PRIMARY_BASE" "$FALLBACK_BASE"; do
    have=0
    [ -f "$dest.part" ] && have="$(stat -c %s "$dest.part")"
    if [ "$have" -gt "$bytes" ]; then rm -f "$dest.part"; have=0; fi
    if [ "$have" -eq "$bytes" ]; then return 0; fi
    if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --user-agent "$UA" --silent --show-error \
        --output "$dest.part" "$base/$rel"; then
      have="$(stat -c %s "$dest.part")"
      [ "$have" -eq "$bytes" ] && return 0
      echo "WARN: $rel size $have != $bytes from $base" >&2
      rm -f "$dest.part"
    else
      echo "WARN: curl failed for $base/$rel" >&2
    fi
  done
  return 1
}

check_sha256() {
  printf '%s  %s\n' "$1" "$2" | sha256sum --check --status
}

# --- metadata: md5 list and documentation (license/format evidence) -------
for spec in "u4b/md5sum.txt|$DL/u4b/md5sum.txt|$MD5LIST_BYTES|$MD5LIST_SHA256" \
            "ucac4doc.txt|$DL/ucac4doc.txt|$DOC_BYTES|$DOC_SHA256"; do
  IFS='|' read -r rel dest bytes sha <<<"$spec"
  if [ -f "$dest" ] && check_sha256 "$sha" "$dest"; then
    echo "cache_hit $rel"
    continue
  fi
  rm -f "$dest"
  fetch "$rel" "$dest" "$bytes" || { echo "FATAL: cannot fetch $rel" >&2; exit 1; }
  check_sha256 "$sha" "$dest.part" || { rm -f "$dest.part"; echo "FATAL: $rel sha256 changed" >&2; exit 1; }
  mv "$dest.part" "$dest"
  echo "fetched $rel"
done
grep -q "The UCAC4 comes free of charge" "$DL/ucac4doc.txt" || { echo "FATAL: doc lacks free-of-charge statement" >&2; exit 1; }
grep -q "113780093  total number of stars" "$DL/ucac4doc.txt" || { echo "FATAL: doc lacks star total" >&2; exit 1; }

# Pinned zone md5s must agree with the published md5 list.
python3 -I - "$SOURCES" "$DL/u4b/md5sum.txt" <<'PY'
import sys
pinned = {}
for line in open(sys.argv[1], encoding="utf-8").read().splitlines()[1:]:
    if line.strip():
        z, name, size, count, md5 = line.split("\t")
        if int(size) != 78 * int(count) or name != f"z{int(z):03d}":
            raise SystemExit(f"inconsistent sources.tsv row: {line}")
        pinned[name] = md5
published = {}
for line in open(sys.argv[2], encoding="utf-8"):
    if line.strip() and not line.startswith("#"):
        h, n = line.split()
        published[n.lstrip("*")] = h
if len(published) != 900:
    raise SystemExit(f"md5sum.txt lists {len(published)} zones, expected 900")
bad = [n for n, h in pinned.items() if published.get(n) != h]
if bad or len(pinned) != 100:
    raise SystemExit(f"pinned md5 mismatch vs published list: {bad} (pinned={len(pinned)})")
print(f"md5_list_check=ok pinned_zones={len(pinned)} published_zones={len(published)}")
PY

# --- zone files ------------------------------------------------------------
n_ok=0
n_fetched=0
total=0
while IFS=$'\t' read -r zone name size count md5; do
  [ "$zone" = "zone" ] && continue
  dest="$DL/u4b/$name"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" -eq "$size" ] \
     && [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ]; then
    n_ok=$((n_ok + 1)); total=$((total + size))
    continue
  fi
  rm -f "$dest"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    fetch "u4b/$name" "$dest" "$size" || { echo "FATAL: cannot fetch $name" >&2; exit 1; }
    got="$(md5sum "$dest.part" | cut -d' ' -f1)"
    [ "$got" = "$md5" ] && break
    rm -f "$dest.part"
    echo "WARN: $name md5 $got != $md5 (attempt $attempt)" >&2
    [ "$attempt" -ge 2 ] && { echo "FATAL: $name md5 mismatch" >&2; exit 1; }
  done
  python3 -I "$RECIPE_DIR/scripts/ucac4.py" validate "$dest.part" --zone "$zone" --expect-count "$count" \
    || { mv "$dest.part" "$dest.invalid"; echo "FATAL: $name failed semantic validation" >&2; exit 1; }
  mv "$dest.part" "$dest"
  n_ok=$((n_ok + 1)); n_fetched=$((n_fetched + 1)); total=$((total + size))
  echo "[$(date -Is)] ok $name bytes=$size stars=$count ($n_ok/100)"
done < "$SOURCES"

[ "$n_ok" -eq 100 ] || { echo "FATAL: only $n_ok/100 zones present" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID zones=$n_ok fetched=$n_fetched zone_bytes=$total"
