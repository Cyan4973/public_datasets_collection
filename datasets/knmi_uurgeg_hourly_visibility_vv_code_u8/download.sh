#!/usr/bin/env bash
# Download the 50 KNMI uurgegevens station-decade zips for 2011-2020
# (63,078,671 bytes, all last modified 2022-02-01), plus the landing page used
# to resolve them and the KNMI copyright page (CC0 statement).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="knmi_uurgeg_hourly_visibility_vv_code_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DL_DIR/uurgeg_2011-2020"
mkdir -p "$LOG_DIR" "$ZIP_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

LANDING="https://www.knmi.nl/nederland-nu/klimatologie/uurgegevens"
COPYRIGHT="https://www.knmi.nl/copyright"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. License page and landing page.
"${CURL_SMALL[@]}" -o "$DL_DIR/copyright.html" "$COPYRIGHT"
"${CURL_SMALL[@]}" -o "$DL_DIR/uurgegevens_landing.html" "$LANDING"
grep -q 'Creative Commons zero verklaring (CC0)' "$DL_DIR/copyright.html" \
  || { echo "KNMI copyright page no longer states the CC0 declaration; review the license"; exit 1; }
grep -q 'bron: KNMI' "$DL_DIR/copyright.html" \
  || echo "WARNING: copyright page no longer shows the 'bron: KNMI' attribution text"

# 2. Resolve the 2011-2020 files from the landing page and compare to the pin.
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$DL_DIR/uurgegevens_landing.html" "$DL_DIR/discovered_files.tsv"
if ! cmp -s <(tail -n +2 "$PINNED" | cut -f1,2) <(tail -n +2 "$DL_DIR/discovered_files.tsv" | cut -f1,2); then
  echo "Landing page 2011-2020 file list differs from scripts/pinned_files.tsv:"
  diff <(tail -n +2 "$PINNED" | cut -f1,2) <(tail -n +2 "$DL_DIR/discovered_files.tsv" | cut -f1,2) || true
  echo "Refusing to continue; update the pin (and manifest) after reviewing the change."
  exit 1
fi
cp "$PINNED" "$DL_DIR/plan.tsv"

# 3. Fetch zips (resumable), check exact size and MD5 (S3 single-part ETag pinned 2026-12-20).
BASE="https://cdn.knmi.nl/knmi/map/page/klimatologie/gegevens/uurgegevens"
n=0; total=0
while IFS=$'\t' read -r name stn _sname size md5 _lm; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$ZIP_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] && echo "$md5  $target" | md5sum -c --status -; then
    :
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then rm -f "$target.part"; fi
    "${CURL_BIG[@]}" -o "$target.part" "$BASE/$name"
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1
    fi
    if ! echo "$md5  $target.part" | md5sum -c --status -; then
      echo "md5 mismatch for $name (expected $md5): file regenerated upstream?"; rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
  fi
  n=$((n + 1)); total=$((total + size))
done < "$DL_DIR/plan.tsv"
echo "zips_present=$n zip_bytes=$total"
[[ "$n" == "50" && "$total" == "63078671" ]] || { echo "expected 50 zips / 63078671 bytes"; exit 1; }

# 4. Semantic validation: zip CRC, single member, KNMI header with VV definition,
#    '# STN,...' column header containing VV, rows for the zip's station only.
python3 -I - "$DL_DIR" <<'PY'
import hashlib, sys, zipfile
from pathlib import Path

dl = Path(sys.argv[1])
zdir = dl / "uurgeg_2011-2020"
plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
inv = ["file_name\tstation_id\tsize_bytes\tsha256\tmember\tdata_rows"]
for name, stn, _sname, size, md5, *_ in plan:
    p = zdir / name
    data = p.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    with zipfile.ZipFile(p) as z:
        bad = z.testzip()
        if bad:
            sys.exit(f"{name}: CRC error in {bad}")
        members = z.namelist()
        if members != [name[:-4] + ".txt"]:
            sys.exit(f"{name}: unexpected members {members}")
        text = z.read(members[0]).decode("latin-1")
    if "KONINKLIJK NEDERLANDS METEOROLOGISCH INSTITUUT" not in text[:400]:
        sys.exit(f"{name}: KNMI source banner missing")
    if "VV        = Horizontaal zicht" not in text:
        sys.exit(f"{name}: VV definition missing from header")
    lines = text.splitlines()
    hdr = [i for i, l in enumerate(lines) if l.startswith("# STN,")]
    if len(hdr) != 1:
        sys.exit(f"{name}: expected one '# STN,' header, got {len(hdr)}")
    cols = [c.strip() for c in lines[hdr[0]][1:].split(",")]
    if cols[:3] != ["STN", "YYYYMMDD", "HH"] or cols.count("VV") != 1:
        sys.exit(f"{name}: column header {cols}")
    rows = [l for l in lines[hdr[0] + 1:] if l.strip()]
    if len(rows) < 1000:
        sys.exit(f"{name}: only {len(rows)} data rows")
    for l in (rows[0], rows[-1]):
        f = l.split(",")
        if len(f) != len(cols) or f[0].strip() != stn:
            sys.exit(f"{name}: data row {l!r} inconsistent with station {stn}")
    y0, y1 = int(rows[0].split(",")[1][:4]), int(rows[-1].split(",")[1][:4])
    if not (2011 <= y0 <= y1 <= 2020):
        sys.exit(f"{name}: rows fall outside 2011..2020: {rows[0][:20]!r} .. {rows[-1][:20]!r}")
    inv.append(f"{name}\t{stn}\t{size}\t{sha}\t{members[0]}\t{len(rows)}")
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n", encoding="utf-8")
print(f"semantic_validation=ok zips={len(plan)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
