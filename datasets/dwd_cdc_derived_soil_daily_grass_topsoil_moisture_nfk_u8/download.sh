#!/usr/bin/env bash
# Download all DWD CDC derived_germany soil daily historical v2 station files
# (AMBAV/AMBETI model output, one .txt.gz per station: 493 files, 223,694,829
# bytes on 2026-12-20; 485 dated 01-Feb-2026 with data to 2025-12-31, 8 older
# files of stations whose record ends earlier), plus the stations list, the v2
# dataset description PDF and the CDC terms of use. Only BFGL01_AG is used by
# build.sh, but DWD publishes no per-column product, so the whole station file
# is fetched. AMBETI.pdf (model paper, 1.8 MB) and the stations map PNG are not
# fetched. The rolling recent/ directory is never fetched.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FILE_DIR="$DL_DIR/historical"
mkdir -p "$LOG_DIR" "$FILE_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

HIST="https://opendata.dwd.de/climate_environment/CDC/derived_germany/soil/daily/historical/"
STATIONS="derived_germany_soil_daily_historical_stations_list.txt"
DESC="BESCHREIBUNG_derived_ermany_soil_daily_historical_de_v2.pdf"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_FILE=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Documentation, license and listing.
"${CURL_SMALL[@]}" -o "$DL_DIR/Terms_of_use.txt" "https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/$DESC" "$HIST$DESC"
"${CURL_SMALL[@]}" -o "$DL_DIR/$STATIONS" "$HIST$STATIONS"
"${CURL_SMALL[@]}" -o "$DL_DIR/historical_listing.html" "$HIST"

grep -q 'Creative Commons BY 4.0' "$DL_DIR/Terms_of_use.txt" || { echo "Terms_of_use.txt does not state CC BY 4.0"; exit 1; }
echo "85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73  $DL_DIR/Terms_of_use.txt" | sha256sum -c - \
  || echo "WARNING: Terms_of_use.txt changed since 2026-12-20 (still states CC BY 4.0); review the license text"
head -c 5 "$DL_DIR/$DESC" | grep -q '%PDF-' || { echo "description is not a PDF"; exit 1; }
echo "164411957935e52b17099edee0919a2375a964560d5bf2f50cf5eab723c22b4d  $DL_DIR/$DESC" | sha256sum -c - \
  || echo "WARNING: dataset description PDF changed since 2026-12-20 (v2, last edited 2024-03-13)"
head -c 14 "$DL_DIR/$STATIONS" | grep -q '^Stationsindex;' || { echo "stations list header unexpected"; exit 1; }
echo "3d11f8491507864f8bf5617fb2c61f1e0100e994322ff92e14903764eca6dd42  $DL_DIR/$STATIONS" | sha256sum -c - \
  || echo "WARNING: stations list changed since 2026-12-20 (labels only, not used for selection)"

# 2. Discover station files from the listing and compare to the pin (name and size).
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$DL_DIR/historical_listing.html" "$DL_DIR/$STATIONS" \
  "$DL_DIR/discovered_files.tsv" "$PINNED"
PLAN="$PINNED"
if ! cmp -s <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv"); then
  echo "Listing differs from scripts/pinned_files.tsv (annual or monthly re-issue?):"
  diff <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv") | head -40 || true
  if [[ "${ALLOW_LISTING_DRIFT:-0}" == "1" ]]; then
    echo "ALLOW_LISTING_DRIFT=1: using the discovered list instead of the pin"
    PLAN="$DL_DIR/discovered_files.tsv"
  else
    echo "Refusing to continue; rerun with ALLOW_LISTING_DRIFT=1 to take the new issue (then update the pin and manifest)."
    exit 1
  fi
fi
cp "$PLAN" "$DL_DIR/plan.tsv"

# 3. Fetch station files (resumable .part), check exact size and the pinned sha256 where present.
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
  if [[ -n "${sha:-}" && "$sha" != "-" ]]; then
    echo "$sha  $target" | sha256sum -c --quiet - || { echo "sha256 mismatch for $name"; rm -f "$target"; exit 1; }
  fi
  n=$((n + 1)); total=$((total + size))
  (( n % 100 == 0 )) && echo "[$(date -Is)] fetched $n files ($total bytes)"
done < "$DL_DIR/plan.tsv"
echo "files_present=$n file_bytes=$total"

# 4. Semantic validation of every file: gzip integrity, header with BFGL01_AG (by name),
#    station id and 'eor' in the first and last rows, every BFGL01_AG token an integer
#    0..255 or a missing marker; sha256 inventory.
python3 -I - "$DL_DIR" <<'PY'
import gzip, hashlib, sys
from pathlib import Path

MISSING = {"", "-9999", "-9999.0", "-999", "-99", "-99.9", "-999.0"}
dl = Path(sys.argv[1])
plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
inv = ["file_name\tsize_bytes\tsha256\trows\tfirst_date\tlast_date\tbfgl01_missing"]
for name, size, _m, sid, *_ in plan:
    raw = (dl / "historical" / name).read_bytes()
    if len(raw) != int(size):
        sys.exit(f"{name}: size {len(raw)} != {size}")
    try:
        lines = gzip.decompress(raw).decode("latin-1").splitlines()
    except Exception as exc:  # corrupt gzip or truncated payload
        sys.exit(f"{name}: gzip decode failed: {exc}")
    if not lines:
        sys.exit(f"{name}: empty")
    header = [h.strip() for h in lines[0].split(";")]
    if header[:2] != ["Stationsindex", "Datum"] or header[-1] != "eor" or header.count("BFGL01_AG") != 1:
        sys.exit(f"{name}: header lacks Stationsindex;Datum;...;BFGL01_AG;...;eor: {lines[0][:120]!r}")
    col = header.index("BFGL01_AG")
    if len(lines) < 2:
        sys.exit(f"{name}: no data rows")
    for probe in (lines[1], lines[-1]):
        f = probe.split(";")
        if len(f) != len(header) or f[-1].strip() != "eor" or int(f[0]) != int(sid) or len(f[1].strip()) != 8:
            sys.exit(f"{name}: row {probe[:80]!r} does not match station {sid} / header width")
    miss = 0
    for n, l in enumerate(lines[1:], start=2):
        t = l.split(";")[col].strip()
        if t in MISSING:
            miss += 1
        elif not (t.isascii() and t.isdigit() and int(t) <= 255):
            sys.exit(f"{name}:{n}: BFGL01_AG token {t!r} not an integer 0..255 or a missing marker")
    first, last = lines[1].split(";")[1].strip(), lines[-1].split(";")[1].strip()
    if len(lines) > 2 and not first < last:
        sys.exit(f"{name}: dates not increasing ({first}..{last})")
    inv.append(f"{name}\t{size}\t{hashlib.sha256(raw).hexdigest()}\t{len(lines) - 1}\t{first}\t{last}\t{miss}")
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n")
print(f"semantic_validation=ok files={len(plan)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
