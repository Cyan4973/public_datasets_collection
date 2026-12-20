#!/usr/bin/env bash
# Download the 34 pinned monthly archives (January and February of 2010-2026)
# of DWD CDC grids_germany/daily/frost_depth (59,999,757 bytes on 2026-12-20),
# plus the dataset description PDFs, the readme and the CDC terms of use.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_grids_germany_daily_frost_depth_cm_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ARC_DIR="$DL_DIR/archives"
mkdir -p "$LOG_DIR" "$ARC_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://opendata.dwd.de/climate_environment/CDC/grids_germany/daily/frost_depth"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Documentation and terms (hashes as of 2026-12-20; a change only warns, the CC BY text is required).
"${CURL_SMALL[@]}" -o "$DL_DIR/Terms_of_use.txt" "https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt"
for doc in DESCRIPTION_gridsgermany_daily_frost_depth_en.pdf BESCHREIBUNG_gridsgermany_daily_frost_depth_de.pdf readme.pdf; do
  "${CURL_SMALL[@]}" -o "$DL_DIR/$doc" "$BASE/$doc"
done
"${CURL_SMALL[@]}" -o "$DL_DIR/listing.html" "$BASE/"

grep -q 'Creative Commons BY 4.0' "$DL_DIR/Terms_of_use.txt" || { echo "Terms_of_use.txt does not state CC BY 4.0"; exit 1; }
while read -r sha file; do
  echo "$sha  $DL_DIR/$file" | sha256sum -c - || echo "WARNING: $file changed since 2026-12-20; review it"
done <<'EOF'
85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73 Terms_of_use.txt
aab3eecd72973ae76a722269db561098621f93d39d1fd454751e92fe7f9a9c59 DESCRIPTION_gridsgermany_daily_frost_depth_en.pdf
dabc2a451e2761c055bb5fff9df2575a75f5ee4e4d828a7059a28fc0ee60f0ef BESCHREIBUNG_gridsgermany_daily_frost_depth_de.pdf
6907481cfdbdfdcaef3aebe5ef1d468ec14217a44c3f3bc1baef4d4dba086567 readme.pdf
EOF
for doc in DESCRIPTION_gridsgermany_daily_frost_depth_en.pdf BESCHREIBUNG_gridsgermany_daily_frost_depth_de.pdf readme.pdf; do
  head -c 5 "$DL_DIR/$doc" | grep -q '%PDF-' || { echo "$doc is not a PDF"; exit 1; }
done

# 2. Re-derive the Jan/Feb archive list from the listing and compare it with the pin (name, size).
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$DL_DIR/listing.html" "$DL_DIR/discovered_files.tsv"
PLAN="$PINNED"
if ! cmp -s <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv"); then
  echo "Listing differs from scripts/pinned_files.tsv (DWD recomputed the archive?):"
  diff <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv") | head -40 || true
  if [[ "${ALLOW_LISTING_DRIFT:-0}" == "1" ]]; then
    echo "ALLOW_LISTING_DRIFT=1: using the discovered list (sha256 pins ignored); update the pin and manifest afterwards"
    PLAN="$DL_DIR/discovered_files.tsv"
  else
    echo "Refusing to continue; rerun with ALLOW_LISTING_DRIFT=1 to take the new version."
    exit 1
  fi
fi
cp "$PLAN" "$DL_DIR/plan.tsv"

# 3. Fetch the archives (resumable) and check exact sizes and, when pinned, sha256.
n=0; total=0
while IFS=$'\t' read -r name size _mtime sha; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$ARC_DIR/$name"
  if [[ ! -f "$target" || "$(stat -c %s "$target")" != "$size" ]]; then
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then rm -f "$target.part"; fi
    "${CURL_BIG[@]}" -o "$target.part" "$BASE/$name"
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
  fi
  if [[ -n "${sha:-}" && "$PLAN" == "$PINNED" ]]; then
    echo "$sha  $target" | sha256sum -c --quiet - || { echo "sha256 mismatch for $name"; rm -f "$target"; exit 1; }
  fi
  n=$((n + 1)); total=$((total + size))
done < "$DL_DIR/plan.tsv"
echo "archives_present=$n archive_bytes=$total"
[[ "$n" == 34 ]] || { echo "expected 34 archives, got $n"; exit 1; }

# 4. Semantic validation: gzip/tar integrity, exactly one grid member per calendar day,
#    fixed header (654x866, 1 km, same corner, NODATA -9999), 866 rows. sha256 inventory.
python3 -I - "$SCRIPT_DIR/scripts" "$DL_DIR" <<'PY'
import hashlib, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import frost_grid as fg

dl = Path(sys.argv[2])
plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
inv = ["file_name\tsize_bytes\tsha256\tgrid_members\tfirst_day\tlast_day"]
grids = 0
for name, size, *_ in plan:
    path = dl / "archives" / name
    m = fg.ARCHIVE_RE.match(name)
    year, month = int(m.group(1)), int(m.group(2))
    days = []
    for date, member, msize, raw in fg.iter_archive(str(path), year, month, parse=False):
        header, rows = fg.split_header(raw)
        try:
            fg.check_header(header)
        except fg.GridError as exc:
            sys.exit(f"{member}: {exc}")
        if len(rows) != fg.NROWS:
            sys.exit(f"{member}: {len(rows)} rows != {fg.NROWS}")
        days.append(date)
    grids += len(days)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    inv.append(f"{name}\t{size}\t{sha}\t{len(days)}\t{days[0]}\t{days[-1]}")
    print(f"ok {name}: {len(days)} grids {days[0]}..{days[-1]} sha256={sha}", flush=True)
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n", encoding="utf-8")
if grids != 1007:
    sys.exit(f"expected 1007 daily grids, found {grids}")
print(f"semantic_validation=ok archives={len(plan)} grids={grids}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
