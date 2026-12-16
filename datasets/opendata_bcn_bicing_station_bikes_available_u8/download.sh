#!/usr/bin/env bash
# Download the 12 pinned calendar-2024 monthly Bicing station_status 7z archives
# from Open Data BCN (CC BY 4.0) and validate them semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opendata_bcn_bicing_station_bikes_available_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bicing-download/1.0"
EXPECTED_FILES=12
EXPECTED_BYTES=277285070

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

command -v curl >/dev/null || { echo "FATAL: curl is required" >&2; exit 1; }
command -v bsdtar >/dev/null || { echo "FATAL: bsdtar (libarchive) is required" >&2; exit 1; }

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'month\tfilename\tsize_bytes\tsha256\tmember_name\tunpack_size\tmember_crc32\turl\n' > "$PLAN.tmp"

count=0
total=0
while IFS=$'\t' read -r month filename resource_id size_bytes member_name unpack_size member_crc pack_size url; do
  [[ "$month" != "month" ]] || continue
  target="$DOWNLOAD_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit month=$month bytes=$size_bytes"
  else
    echo "fetch month=$month bytes=$size_bytes url=$url"
    attempt=0
    until curl --globoff --fail --silent --show-error --location \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$url"; do
      attempt=$((attempt + 1))
      if (( attempt >= 5 )); then
        echo "FATAL: repeated curl failure for $filename" >&2
        exit 1
      fi
      part_size=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
      if (( part_size > size_bytes )); then rm -f "$target.part"; fi
      echo "retry $attempt month=$month partial=$part_size"
      sleep 10
    done
    mv "$target.part" "$target"
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "FATAL: size mismatch $filename expected=$size_bytes actual=$actual" >&2
    mv "$target" "$target.bad"
    exit 1
  fi
  # Semantic validation: 7z start/end header CRCs, single LZMA2 member with the
  # pinned name, unpacked size and CRC32 (read from the archive's own header).
  python3 -I -B - "$RECIPE_DIR/scripts" "$target" "$member_name" "$unpack_size" "$member_crc" "$pack_size" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import sevenz
path, name, usize, crc, psize = sys.argv[2:7]
info = sevenz.parse_archive(path)
problems = []
if info["member_name"] != name: problems.append(f"member {info['member_name']!r} != {name!r}")
if info["unpack_size"] != int(usize): problems.append(f"unpack_size {info['unpack_size']} != {usize}")
if f"{info['crc32']:08x}" != crc: problems.append(f"crc {info['crc32']:08x} != {crc}")
if info["pack_size"] != int(psize): problems.append(f"pack_size {info['pack_size']} != {psize}")
if problems:
    sys.exit("FATAL: 7z header mismatch for " + path + ": " + "; ".join(problems))
PY
  listing="$(bsdtar -tf "$target")"
  if [[ "$listing" != "$member_name" ]]; then
    echo "FATAL: unexpected archive listing for $filename: $listing" >&2
    exit 1
  fi
  # The member must start with the pinned GBFS station_status CSV header.
  header="$(bsdtar -xOf "$target" 2>/dev/null | head -n 1 | tr -d '\r' || true)"
  expected_header='"station_id","num_bikes_available","num_bikes_available_types.mechanical","num_bikes_available_types.ebike","num_docks_available","last_reported","is_charging_station","status","is_installed","is_renting","is_returning","traffic","last_updated","ttl","V1"'
  if [[ "$header" != "$expected_header" ]]; then
    echo "FATAL: unexpected CSV header in $filename: $header" >&2
    exit 1
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$filename" "$size_bytes" "$sha" \
    "$member_name" "$unpack_size" "$member_crc" "$url" >> "$PLAN.tmp"
  echo "ok month=$month sha256=$sha"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES archives, got $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "FATAL: expected $EXPECTED_BYTES bytes, got $total" >&2; exit 1; }
mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
