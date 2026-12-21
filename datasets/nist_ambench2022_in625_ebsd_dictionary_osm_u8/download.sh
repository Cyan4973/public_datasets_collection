#!/usr/bin/env bash
# Download the NIST RMM metadata record for AM Bench 2022 mds2-2765 (IN625 3D
# microstructure reconstructions) and the 51 pinned EMsoft dictionary-indexed
# EBSD section files listed in sections.tsv
# (Serial Sectioning/Section Data/EBSD_Indexed Sections/LEROY_0113_EBSD_1_Section_<N>_DI_REFINED_masked.ctf,
# N = 96, 106, ..., 596; 1,622,585,112 bytes of tab-separated text). Each file
# is fetched whole with a resumable curl (-C -, stall-based
# --speed-limit/--speed-time, no --max-time) into a .part file, then checked
# for the pinned size and sha256 (both from the RMM record) and for the pinned
# EMsoft 'BC=OSM' header, column line and grid corners.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2022_in625_ebsd_dictionary_osm_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2765"
FILE_BASE="https://data.nist.gov/od/ds/mds2-2765/Serial%20Sectioning%2FSection%20Data%2FEBSD_Indexed%20Sections%2F"
SECTIONS_FILE="$RECIPE_DIR/sections.tsv"
EXPECTED_FILES=51
EXPECTED_BYTES=1622585112
UA="openzl-public-datasets-ambench-ebsd/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$DOWNLOAD_DIR"/record.json "$DOWNLOAD_DIR"/*.ctf "$DOWNLOAD_DIR"/*.ctf.part
fi

# ---------------------------------------------------------------- metadata
metadata="$DOWNLOAD_DIR/record.json"
rm -f "$metadata.part"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 5 --retry-all-errors \
  --connect-timeout 30 --max-time 600 --max-filesize 50000000 \
  --user-agent "$UA" --header "Accept: application/json" \
  --output "$metadata.part" "$RMM_URL"
mv "$metadata.part" "$metadata"

python3 -I - "$metadata" "$SECTIONS_FILE" "$EXPECTED_FILES" "$FILE_BASE" <<'PY'
import json
import sys

path, sections_file, expected, file_base = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
doc = json.loads(open(path, encoding="utf-8").read())
if int(doc.get("ResultCount") or 0) != 1:
    raise SystemExit(f"RMM query returned {doc.get('ResultCount')!r} records, expected 1")
rec = doc["ResultData"][0]
if rec.get("@id") != "ark:/88434/mds2-2765" or rec.get("doi") != "doi:10.18434/mds2-2765":
    raise SystemExit(f"unexpected record id {rec.get('@id')!r} / doi {rec.get('doi')!r}")
title = str(rec.get("title") or "")
if "AM Bench 2022" not in title or "IN625" not in title:
    raise SystemExit(f"record title changed: {title!r}")
if rec.get("license") != "https://www.nist.gov/open/license":
    raise SystemExit(f"record license changed: {rec.get('license')!r}")
if rec.get("accessLevel") != "public":
    raise SystemExit(f"record accessLevel changed: {rec.get('accessLevel')!r}")
comps = {c.get("filepath"): c for c in rec.get("components") or [] if isinstance(c, dict)}
n = 0
for line in open(sections_file, encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    section, size, sha = line.rstrip("\n").split("\t")
    name = f"LEROY_0113_EBSD_1_Section_{section}_DI_REFINED_masked.ctf"
    fp = f"Serial Sectioning/Section Data/EBSD_Indexed Sections/{name}"
    c = comps.get(fp)
    if c is None:
        raise SystemExit(f"record no longer lists {fp!r}")
    if int(c.get("size") or -1) != int(size):
        raise SystemExit(f"{fp}: size changed {c.get('size')!r} != {size}")
    ck = c.get("checksum") or {}
    if (ck.get("algorithm") or {}).get("tag") != "sha256" or str(ck.get("hash") or "").lower() != sha:
        raise SystemExit(f"{fp}: checksum changed {ck!r}")
    if c.get("downloadURL") != file_base + name:
        raise SystemExit(f"{fp}: downloadURL changed {c.get('downloadURL')!r}")
    n += 1
if n != expected:
    raise SystemExit(f"sections.tsv lists {n} sections, expected {expected}")
indexed = sum(1 for fp in comps if (fp or "").startswith("Serial Sectioning/Section Data/EBSD_Indexed Sections/")
              and fp.endswith("_DI_REFINED_masked.ctf"))
print(f"metadata_validation=ok record={rec['@id']} version={rec.get('version')} license={rec['license']} "
      f"accessLevel=public indexed_sections_listed={indexed} pinned_sections={n}")
PY

# ------------------------------------------------------------ section files
check_file() {
  # args: path size sha256 section
  local path="$1" size="$2" sha="$3" section="$4"
  local actual
  actual="$(stat -c %s "$path")"
  if [ "$actual" != "$size" ]; then
    echo "size mismatch $path: $actual != $size" >&2
    return 1
  fi
  if ! printf '%s  %s\n' "$sha" "$path" | sha256sum --check --status; then
    echo "sha256 mismatch $path" >&2
    return 1
  fi
  python3 -I "$RECIPE_DIR/scripts/check_ctf_header.py" "$path" "$section"
}

total=0
count=0
while IFS=$'\t' read -r -u 3 section size sha; do
  case "$section" in ''|'#'*) continue ;; esac
  name="LEROY_0113_EBSD_1_Section_${section}_DI_REFINED_masked.ctf"
  out="$DOWNLOAD_DIR/$name"
  if [ -s "$out" ]; then
    if check_file "$out" "$size" "$sha" "$section"; then
      echo "cache_hit $name bytes=$size"
      total=$((total + size)); count=$((count + 1))
      continue
    fi
    echo "cached $name failed validation; refetching"
    rm -f "$out"
  fi
  url="$FILE_BASE$name"
  # A .part larger than the pinned size cannot be resumed meaningfully.
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
    rm -f "$out.part"
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -eq "$size" ]; then
      ok=1
      break
    fi
    echo "fetch $name <- $url attempt=$attempt"
    if curl --fail --silent --show-error --location -C - \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
         --max-filesize "$((size + 1024))" \
         --user-agent "$UA" --output "$out.part" "$url"; then
      ok=1
      break
    fi
    echo "curl attempt $attempt failed for $name (partial kept for resume)" >&2
    sleep $((attempt * 15))
  done
  [ "$ok" = "1" ] || { echo "FATAL: could not fetch $name" >&2; exit 1; }
  if ! check_file "$out.part" "$size" "$sha" "$section"; then
    rm -f "$out.part"
    echo "FATAL: $name failed validation after download (removed; re-run to refetch)" >&2
    exit 1
  fi
  mv "$out.part" "$out"
  total=$((total + size)); count=$((count + 1))
done 3< "$SECTIONS_FILE"

echo "ctf_files=$count ctf_bytes=$total"
[ "$count" = "$EXPECTED_FILES" ] || { echo "FATAL: expected $EXPECTED_FILES files, got $count" >&2; exit 1; }
[ "$total" = "$EXPECTED_BYTES" ] || { echo "FATAL: expected $EXPECTED_BYTES .ctf bytes, got $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID"
