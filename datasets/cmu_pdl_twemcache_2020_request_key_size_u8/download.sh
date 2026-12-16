#!/usr/bin/env bash
# Download bounded, time-contiguous prefixes of the Twitter production cache
# traces (Twemcache/Pelikan, March 2020; CC BY 4.0) from the official CMU PDL
# mirror, plus the small upstream provenance/license files.
#
# For every one of the 54 clusterN.sort.zst traces (1.0-111 GB each) only the
# first PREFIX_BYTES bytes are fetched with a single HTTP range request. A
# failed or short range is discarded and refetched whole (no `-C -` on ranges).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cmu_pdl_twemcache_2020_request_key_size_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PREFIX_DIR="$DL_DIR/prefixes"
META_DIR="$DL_DIR/meta"
mkdir -p "$LOG_DIR" "$PREFIX_DIR" "$META_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE="https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source"
GH="https://raw.githubusercontent.com/twitter/cache-trace/master"
PREFIX_BYTES=12582912   # 12 MiB, identical for every cluster (fixed recipe parameter)
CLUSTERS_TSV="$RECIPE_DIR/scripts/clusters.tsv"
PINS_TSV="$RECIPE_DIR/scripts/prefix_sha256.tsv"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
CURL_COMMON=(--globoff -fL --retry 5 --retry-delay 5 --speed-limit 1024 --speed-time 120 -A "$UA")

[ -s "$CLUSTERS_TSV" ] || { echo "FATAL: missing $CLUSTERS_TSV"; exit 1; }

# ---------------------------------------------------------------- metadata ---
fetch_small() {  # url dest
  local url="$1" dest="$2"
  curl "${CURL_COMMON[@]}" -sS --max-time 120 -o "$dest.part" "$url"
  [ -s "$dest.part" ] || { echo "FATAL: empty response from $url"; exit 1; }
  mv "$dest.part" "$dest"
  echo "meta url=$url bytes=$(wc -c < "$dest" | tr -d ' ') sha256=$(sha256sum "$dest" | cut -d' ' -f1)"
}
fetch_small "$BASE/sha1sum" "$META_DIR/sha1sum"
fetch_small "$GH/README.md" "$META_DIR/README.md"
fetch_small "$GH/LICENSE" "$META_DIR/LICENSE"
fetch_small "$GH/stat/2020Mar.md" "$META_DIR/stat_2020Mar.md"

grep -q "creativecommons.org/licenses/by/4.0" "$META_DIR/README.md" \
  || { echo "FATAL: upstream README no longer cites CC BY 4.0"; exit 1; }
grep -q "ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source" "$META_DIR/README.md" \
  || { echo "FATAL: upstream README no longer names the CMU PDL download location"; exit 1; }
grep -q "Attribution 4.0 International" "$META_DIR/LICENSE" \
  || { echo "FATAL: upstream LICENSE is not the CC BY 4.0 text"; exit 1; }

# Provenance: the published full-file SHA-1 list must still match our pins.
tail -n +2 "$CLUSTERS_TSV" | while IFS=$'\t' read -r cluster full_size full_sha1; do
  listed="$(awk -v f="$cluster.sort.zst" '$2==f {print $1}' "$META_DIR/sha1sum")"
  if [ "$listed" != "$full_sha1" ]; then
    echo "FATAL: sha1sum list entry for $cluster.sort.zst is '$listed', pinned '$full_sha1'"
    exit 1
  fi
done
echo "sha1sum list matches all pinned full-file SHA-1 values"

# ----------------------------------------------------------------- prefixes ---
pinned_sha() {  # cluster -> pinned sha256 or empty
  [ -s "$PINS_TSV" ] || return 0
  awk -F'\t' -v c="$1" '$1==c {print $2}' "$PINS_TSV"
}
is_zstd() {  # zstd frame magic 28 b5 2f fd
  [ "$(LC_ALL=C head -c 4 "$1" | od -An -tx1 | tr -d ' \n')" = "28b52ffd" ]
}
if [ -s "$PINS_TSV" ]; then echo "prefix sha256 pins: $PINS_TSV"; else echo "WARN: no prefix sha256 pins yet; recording observed digests only"; fi

PLAN="$DL_DIR/prefix_manifest.tsv"
printf 'cluster\tprefix_bytes\tprefix_sha256\tfull_size_bytes\tfull_sha1\turl\n' > "$PLAN.tmp"

while IFS=$'\t' read -r cluster full_size full_sha1; do
  url="$BASE/$cluster.sort.zst"
  out="$PREFIX_DIR/$cluster.sort.zst.prefix"
  part="$out.part"
  hdr="$out.headers"
  pin="$(pinned_sha "$cluster")"

  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$PREFIX_BYTES" ] && is_zstd "$out"; then
    sha="$(sha256sum "$out" | cut -d' ' -f1)"
    if [ -z "$pin" ] || [ "$sha" = "$pin" ]; then
      echo "cache_hit $cluster sha256=$sha"
      printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$cluster" "$PREFIX_BYTES" "$sha" "$full_size" "$full_sha1" "$url" >> "$PLAN.tmp"
      continue
    fi
    echo "WARN: cached $cluster prefix sha256 $sha != pin $pin; refetching"
  fi

  ok=0
  for attempt in 1 2 3; do
    rm -f "$part" "$hdr"
    code="$(curl "${CURL_COMMON[@]}" -sS --max-filesize "$PREFIX_BYTES" -r "0-$((PREFIX_BYTES - 1))" \
              -D "$hdr" -o "$part" -w '%{http_code}' "$url" || true)"
    size="$( [ -f "$part" ] && wc -c < "$part" | tr -d ' ' || echo 0)"
    crange="$(tr -d '\r' < "$hdr" 2>/dev/null | awk 'tolower($1)=="content-range:" {print $2" "$3}' | tail -1)"
    if [ "$code" != "206" ]; then
      echo "  attempt $attempt $cluster: HTTP '$code' (expected 206)"; sleep 5; continue
    fi
    if [ "$crange" != "bytes 0-$((PREFIX_BYTES - 1))/$full_size" ]; then
      echo "  attempt $attempt $cluster: Content-Range '$crange' != 'bytes 0-$((PREFIX_BYTES - 1))/$full_size' (upstream object changed?)"
      sleep 5; continue
    fi
    if [ "$size" != "$PREFIX_BYTES" ] || ! is_zstd "$part"; then
      echo "  attempt $attempt $cluster: bad prefix (bytes=$size or missing zstd magic)"; sleep 5; continue
    fi
    sha="$(sha256sum "$part" | cut -d' ' -f1)"
    if [ -n "$pin" ] && [ "$sha" != "$pin" ]; then
      echo "FATAL: $cluster prefix sha256 $sha != pinned $pin"; rm -f "$part"; exit 1
    fi
    mv "$part" "$out"
    ok=1
    echo "downloaded $cluster bytes=$PREFIX_BYTES sha256=$sha full_size=$full_size"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$cluster" "$PREFIX_BYTES" "$sha" "$full_size" "$full_sha1" "$url" >> "$PLAN.tmp"
    break
  done
  rm -f "$hdr" "$part"
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch a valid prefix for $cluster"; exit 1; }
done < <(tail -n +2 "$CLUSTERS_TSV")
mv "$PLAN.tmp" "$PLAN"

# ------------------------------------------------ semantic payload check ---
# Every prefix must decode as a zstd stream of 7-column trace CSV rows.
python3 -I - "$PREFIX_DIR" <<'PY'
import sys
from pathlib import Path
from compression import zstd

bad = []
for path in sorted(Path(sys.argv[1]).glob("*.sort.zst.prefix")):
    with path.open("rb") as fh:
        head = fh.read(1 << 20)
    text = zstd.ZstdDecompressor().decompress(head)
    lines = text.split(b"\n")[:-1][:2000]
    good = 0
    for line in lines:
        parts = line.rsplit(b",", 5)
        if len(parts) == 6 and parts[1].isdigit() and parts[2].isdigit() and b"," in parts[0]:
            good += 1
    if len(lines) < 100 or good < 0.99 * len(lines):
        bad.append(f"{path.name}: {good}/{len(lines)} well-formed rows")
    else:
        print(f"decode_ok {path.name} rows_checked={len(lines)}")
if bad:
    print("FATAL: prefixes do not decode to trace CSV rows:\n  " + "\n  ".join(bad))
    sys.exit(1)
PY

n="$(tail -n +2 "$PLAN" | wc -l | tr -d ' ')"
total="$(du -sb "$DL_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID prefixes=$n download_dir_bytes=$total"
