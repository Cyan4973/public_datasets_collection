#!/usr/bin/env bash
# Download all DWD CDC woodland fire danger index (WBI) recomputed station files
# from historical/ (model/input version v2-3--0, annual version dated
# 03-Mar-2026, data to 2024-12-31: 482 csv.gz, 18,771,489 bytes on 2026-12-20),
# plus the version's stations list, the dataset description PDF and the CDC
# terms of use. The rolling recent/ directory is never fetched.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_woodland_fire_danger_wbi_level_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FILE_DIR="$DL_DIR/historical"
mkdir -p "$LOG_DIR" "$FILE_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://opendata.dwd.de/climate_environment/CDC/derived_germany/fire_danger_index/woodland/recomputed"
HIST="$BASE/historical/"
STATIONS="derived_germany_fire_danger_index_woodland_recomputed_historical_v2-3--0_stations_list.txt"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_FILE=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Documentation, license and listing.
"${CURL_SMALL[@]}" -o "$DL_DIR/Terms_of_use.txt" "https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/DESCRIPTION_fire_danger_index_woodland_recomputed.pdf" "$BASE/DESCRIPTION_fire_danger_index_woodland_recomputed.pdf"
"${CURL_SMALL[@]}" -o "$DL_DIR/$STATIONS" "$HIST$STATIONS"
"${CURL_SMALL[@]}" -o "$DL_DIR/historical_listing.html" "$HIST"

grep -q 'Creative Commons BY 4.0' "$DL_DIR/Terms_of_use.txt" || { echo "Terms_of_use.txt does not state CC BY 4.0"; exit 1; }
echo "85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73  $DL_DIR/Terms_of_use.txt" | sha256sum -c - \
  || echo "WARNING: Terms_of_use.txt changed since 2026-12-20 (still states CC BY 4.0); review the license text"
head -c 5 "$DL_DIR/DESCRIPTION_fire_danger_index_woodland_recomputed.pdf" | grep -q '%PDF-' || { echo "description is not a PDF"; exit 1; }
echo "916be15fdb230c5318884f621b31f562717103db9f9bc1c393a50d87d4027ae7  $DL_DIR/DESCRIPTION_fire_danger_index_woodland_recomputed.pdf" | sha256sum -c - \
  || echo "WARNING: dataset description PDF changed since 2026-12-20 (v2-3--0, last edited 2026-03-09)"
head -c 14 "$DL_DIR/$STATIONS" | grep -q '^Stationsindex;' || { echo "stations list header unexpected"; exit 1; }
echo "3d11f8491507864f8bf5617fb2c61f1e0100e994322ff92e14903764eca6dd42  $DL_DIR/$STATIONS" | sha256sum -c - \
  || echo "WARNING: stations list changed since 2026-12-20 (labels only, not used for selection)"

# 2. Discover station files from the listing and compare to the pin (name and size).
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$DL_DIR/historical_listing.html" "$DL_DIR/$STATIONS" \
  "$DL_DIR/discovered_files.tsv" "$PINNED"
PLAN="$PINNED"
if ! cmp -s <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv"); then
  echo "Listing differs from scripts/pinned_files.tsv (annual version change?):"
  diff <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv") | head -40 || true
  if [[ "${ALLOW_LISTING_DRIFT:-0}" == "1" ]]; then
    echo "ALLOW_LISTING_DRIFT=1: using the discovered list instead of the pin"
    PLAN="$DL_DIR/discovered_files.tsv"
  else
    echo "Refusing to continue; rerun with ALLOW_LISTING_DRIFT=1 to take the new version (then update the pin and manifest)."
    exit 1
  fi
fi
cp "$PLAN" "$DL_DIR/plan.tsv"

# 3. Fetch station files (resumable), check exact size and pinned sha256 where present.
n=0; total=0
while IFS=$'\t' read -r name size _mtime _sid _sname _land sha; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$FILE_DIR/$name"
  if [[ ! -f "$target" || "$(stat -c %s "$target")" != "$size" ]]; then
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then rm -f "$target.part"; fi
    "${CURL_FILE[@]}" -o "$target.part" "$HIST$name"
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
  fi
  if [[ -n "${sha:-}" ]]; then
    echo "$sha  $target" | sha256sum -c --quiet - || { echo "sha256 mismatch for $name"; rm -f "$target"; exit 1; }
  fi
  n=$((n + 1)); total=$((total + size))
  (( n % 100 == 0 )) && echo "[$(date -Is)] fetched $n files ($total bytes)"
done < "$DL_DIR/plan.tsv"
echo "files_present=$n file_bytes=$total"

# 4. Semantic validation of every file (gzip integrity, header, station id, dates, WBI lattice); sha256 inventory.
python3 -I - "$DL_DIR" <<'PY'
import gzip, hashlib, sys
from pathlib import Path

dl = Path(sys.argv[1])
plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
inv = ["file_name\tsize_bytes\tsha256\trows\tfirst_date\tlast_date"]
for name, size, _m, sid, *_ in plan:
    raw = (dl / "historical" / name).read_bytes()
    if len(raw) != int(size):
        sys.exit(f"{name}: size {len(raw)} != {size}")
    try:
        lines = gzip.decompress(raw).decode("latin-1").splitlines()
    except Exception as exc:  # corrupt gzip or truncated payload
        sys.exit(f"{name}: gzip decode failed: {exc}")
    if not lines or lines[0].strip() != "Stationsindex;Datum;WBI":
        sys.exit(f"{name}: unexpected header {lines[:1]}")
    if len(lines) < 2:
        sys.exit(f"{name}: no data rows")
    for probe in (lines[1], lines[-1]):
        f = probe.split(";")
        if len(f) != 3 or int(f[0]) != int(sid) or len(f[1].strip()) != 8:
            sys.exit(f"{name}: row {probe!r} does not match station {sid}")
    bad = [l for l in lines[1:] if l.split(";")[-1].strip() not in ("1", "2", "3", "4", "5", "", "-999")]
    if bad:
        sys.exit(f"{name}: WBI outside 1..5 / missing markers, e.g. {bad[:3]}")
    first, last = lines[1].split(";")[1], lines[-1].split(";")[1]
    if not first < last and len(lines) > 2:
        sys.exit(f"{name}: dates not increasing ({first}..{last})")
    inv.append(f"{name}\t{size}\t{hashlib.sha256(raw).hexdigest()}\t{len(lines) - 1}\t{first}\t{last}")
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n")
print(f"semantic_validation=ok files={len(plan)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
