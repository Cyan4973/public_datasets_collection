#!/usr/bin/env bash
# Download the 48 pinned Météo-France BASE/HOR decade files
# H_<dep>_2010-2019.csv.gz (odd-numbered metropolitan départements 01..95,
# 2,149,129,933 bytes) listed in sources.tsv from the anonymous OVH S3 bucket
# behind data.gouv.fr 'Données climatologiques de base - horaires', plus the
# field description H_descriptif_champs.csv and the data.gouv.fr dataset API
# record (licence check).
#
# Every object is fetched resumably into a .part file and accepted only when
# its size equals the pin and its MD5 equals the pinned single-part S3 ETag;
# then the gzip header and the CSV header (NUM_POSTE, AAAAMMJJHH, DHUMI80,
# QDHUMI80) are checked and the first record must belong to the département.
# The compressed files are kept as is: build.sh streams them, and nothing
# decompressed is ever written to disk.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="meteofrance_base_hor_hourly_humidity_ge80_duration_min_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HOR_DIR="$DL_DIR/hor"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$HOR_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BUCKET="https://meteofrance.s3.sbg.io.cloud.ovh.net"
API="https://www.data.gouv.fr/api/1/datasets/donnees-climatologiques-de-base-horaires/"
UA="openzl-public-datasets-meteofrance-base-hor-download/1.0"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=48
EXPECTED_BYTES=2149129933
DESC_SHA256="1ff2c0febb4a040bf8b400e422bc2bf3e9b8c3e48bdda73a67b1790c532021da"
CURL_SMALL=(curl --globoff -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300 --user-agent "$UA")
CURL_BIG=(curl --globoff -fsSL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
          --speed-limit 1024 --speed-time 120 --user-agent "$UA")

nrows=$(awk -F'\t' 'NR>1 && NF' "$SOURCES" | wc -l)
[[ "$nrows" == "$EXPECTED_FILES" ]] || { echo "sources.tsv has $nrows rows, expected $EXPECTED_FILES"; exit 1; }
sum_bytes=$(awk -F'\t' 'NR>1{s+=$3} END{printf "%d", s}' "$SOURCES")
[[ "$sum_bytes" == "$EXPECTED_BYTES" ]] || { echo "sources.tsv bytes $sum_bytes, expected $EXPECTED_BYTES"; exit 1; }

# 1. Licence record and field description.
"${CURL_SMALL[@]}" -o "$DL_DIR/dataset_api.json" "$API"
python3 -I - "$DL_DIR/dataset_api.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if d.get("license") != "lov2":
    sys.exit(f"data.gouv.fr licence is {d.get('license')!r}, expected 'lov2' (Licence Ouverte v2.0)")
org = (d.get("organization") or {}).get("name", "")
print(f"licence=lov2 organization={org!r} title={d.get('title')!r}")
PY
"${CURL_SMALL[@]}" -o "$DL_DIR/H_descriptif_champs.csv" "$BUCKET/data/synchro_ftp/BASE/HOR/H_descriptif_champs.csv"
LC_ALL=C grep -a -q '^DHUMI80 *: dur.*humidit.*80% (en mn)' "$DL_DIR/H_descriptif_champs.csv" \
  || { echo "H_descriptif_champs.csv does not define DHUMI80 as minutes with RH >= 80%"; exit 1; }
echo "$DESC_SHA256  $DL_DIR/H_descriptif_champs.csv" | sha256sum -c - \
  || echo "WARNING: H_descriptif_champs.csv changed since 2026-12-25 (DHUMI80 definition still present); review"

# 2. Liveness check (one-byte range GET) on the first pinned object.
first_key=$(awk -F'\t' 'NR==2{print $2}' "$SOURCES")
curl --globoff -fsS -L --max-time 60 --range 0-0 --output /dev/null --user-agent "$UA" "$BUCKET/$first_key"

# 3. Fetch, size- and MD5-check every object.
md5_of() { md5sum "$1" | cut -d' ' -f1; }
fetch_one() {
  local key="$1" size="$2" etag="$3" out="$4"
  local part="$out.part"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$size" ]]; then
    return 0
  fi
  rm -f "$out"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
    echo "oversized partial $part; restarting"; rm -f "$part"
  fi
  if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
    "${CURL_BIG[@]}" -o "$part" "$BUCKET/$key" || { echo "curl failed for $key (partial kept for resume)"; return 0; }
  fi
  local got; got="$(stat -c %s "$part")"
  if [[ "$got" != "$size" ]]; then
    echo "size mismatch for $key: $got != $size; discarding partial"; rm -f "$part"; return 0
  fi
  local md5; md5="$(md5_of "$part")"
  if [[ "$md5" != "$etag" ]]; then
    echo "MD5 mismatch for $key: $md5 != pinned ETag $etag; discarding (upstream republished? re-run scripts/discover.sh and re-pin)"
    rm -f "$part"; return 0
  fi
  mv -f "$part" "$out"
}

for pass in 1 2 3; do
  missing=0
  while IFS=$'\t' read -r dep key size etag _lm _api; do
    [[ "$dep" == "dep" || -z "$dep" ]] && continue
    out="$HOR_DIR/H_${dep}_2010-2019.csv.gz"
    if [[ -f "$out" && "$(stat -c %s "$out")" == "$size" ]]; then continue; fi
    missing=$((missing + 1))
    echo "[$(date -Is)] pass=$pass fetch dep=$dep size=$size"
    fetch_one "$key" "$size" "$etag" "$out"
  done < "$SOURCES"
  [[ "$missing" == 0 ]] && break
done

# 4. Final validation: every pinned object present with exact size, MD5 = ETag,
#    gzip magic, expected CSV header and first record in the département.
python3 -I - "$SOURCES" "$HOR_DIR" "$DL_DIR/download_inventory.tsv" "$EXPECTED_BYTES" <<'PY'
import gzip, hashlib, os, sys
sources, hor, inv_path, expected = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
rows = [l.rstrip("\n").split("\t") for l in open(sources, encoding="utf-8")][1:]
REQUIRED = ("NUM_POSTE", "AAAAMMJJHH", "DHUMI80", "QDHUMI80")
inv = ["dep\tfile\tsize_bytes\tmd5\tsha256\theader_columns"]
total = 0
errors = []
names = set()
for dep, key, size, etag, _lm, _api in rows:
    name = f"H_{dep}_2010-2019.csv.gz"
    names.add(name)
    p = os.path.join(hor, name)
    if not os.path.isfile(p):
        errors.append(f"{name}: missing"); continue
    if os.path.getsize(p) != int(size):
        errors.append(f"{name}: size {os.path.getsize(p)} != {size}"); continue
    md5, sha = hashlib.md5(), hashlib.sha256()
    with open(p, "rb") as f:
        head = f.read(2)
        f.seek(0)
        for chunk in iter(lambda: f.read(1 << 22), b""):
            md5.update(chunk); sha.update(chunk)
    if head != b"\x1f\x8b":
        errors.append(f"{name}: not gzip"); continue
    if md5.hexdigest() != etag:
        errors.append(f"{name}: md5 {md5.hexdigest()} != etag {etag}"); continue
    with gzip.open(p, "rt", encoding="latin-1", newline="") as g:
        header = g.readline().rstrip("\r\n").split(";")
        first = g.readline().rstrip("\r\n").split(";")
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        errors.append(f"{name}: header lacks {missing}"); continue
    if len(first) != len(header) or not first[0].startswith(dep) or len(first[0]) != 8:
        errors.append(f"{name}: first record {first[:6]} does not match département {dep}"); continue
    if not first[header.index("AAAAMMJJHH")].startswith("201"):
        errors.append(f"{name}: first timestamp {first[header.index('AAAAMMJJHH')]} not in 2010s"); continue
    total += int(size)
    inv.append(f"{dep}\t{name}\t{size}\t{md5.hexdigest()}\t{sha.hexdigest()}\t{len(header)}")
stray = sorted(set(os.listdir(hor)) - names)
if stray:
    errors.append(f"stray files in {hor}: {stray[:5]}")
if errors:
    sys.exit("download validation failed:\n  " + "\n  ".join(errors))
if total != expected:
    sys.exit(f"validated bytes {total} != expected {expected}")
open(inv_path, "w", encoding="utf-8").write("\n".join(inv) + "\n")
print(f"semantic_validation=ok files={len(rows)} bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
