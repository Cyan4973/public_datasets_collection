#!/usr/bin/env bash
# Download the NCEI HPD v2 (COOP Hourly Precipitation Data, rev 02) period-of-
# record archive (one tar.gz with one CSV per station, 335,205,662 bytes,
# created 2026-12-08), the matching station inventory, the readme and the
# NCEI ISO metadata record (license / citation evidence).
# Then check size, gzip integrity, tar member names and every CSV header.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="ncei_hpd_v2_coop_hourly_precip_hundredths_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://www.ncei.noaa.gov/data/coop-hourly-precipitation/v2"
ARCHIVE="HPD_v02r02_POR_s19400101_e20261112_c20261208.tar.gz"
ARCHIVE_SIZE=335205662
INVENTORY="HPD_v02r02_stationinv_c20261208.csv.gz"
INVENTORY_SIZE=97847
INVENTORY_SHA256="de44e76c2cec62bcff853f8313c87fe95b7d6024e98461db6adb9f22ac004558"
README_SHA256="03d014d8b71f99e4b429ea6036de55fee02e58e7d0fd10e98187ea748297aeaa"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncdc%3AC00988/xml"

CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120 --no-progress-meter)

# 1. Documentation and license evidence.
"${CURL_SMALL[@]}" -o "$DL_DIR/readme.csv.txt" "$BASE/doc/readme.csv.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/iso_metadata_C00988.xml" "$ISO_URL"
grep -q 'HPCP = Hourly Precipitation total (hundredths of in)' "$DL_DIR/readme.csv.txt" \
  || { echo "readme does not describe HPCP in hundredths of an inch"; exit 1; }
echo "$README_SHA256  $DL_DIR/readme.csv.txt" | sha256sum -c - \
  || echo "WARNING: readme.csv.txt changed since 2026-12-20; review the format notes"
grep -q 'doi:10.25921/p7j8-2170' "$DL_DIR/iso_metadata_C00988.xml" \
  || { echo "ISO metadata record does not carry the HPD v2 citation"; exit 1; }
grep -q 'NOAA and NCEI make no warranty' "$DL_DIR/iso_metadata_C00988.xml" \
  || { echo "ISO metadata record lacks the expected liability statement"; exit 1; }

# 2. Station inventory (byte-pinned).
"${CURL_SMALL[@]}" -o "$DL_DIR/$INVENTORY" "$BASE/archive/$INVENTORY"
[[ "$(stat -c %s "$DL_DIR/$INVENTORY")" == "$INVENTORY_SIZE" ]] || { echo "inventory size mismatch"; exit 1; }
echo "$INVENTORY_SHA256  $DL_DIR/$INVENTORY" | sha256sum -c -
# Read only the first line in Python: a zcat|head|grep -q pipeline trips
# pipefail when zcat gets SIGPIPE.
inv_header="$(python3 -I -c 'import gzip,sys; print(gzip.open(sys.argv[1], "rt", encoding="utf-8").readline().rstrip("\r\n"))' "$DL_DIR/$INVENTORY")"
[[ "$inv_header" == "StnID,Lat,Lon,Elev,State/Province,Name,WMO_ID,Sample_Interval (min),"* ]] \
  || { echo "inventory header unexpected: $inv_header"; exit 1; }

# 3. POR archive (resumable).
target="$DL_DIR/$ARCHIVE"
if [[ -f "$target" && "$(stat -c %s "$target")" == "$ARCHIVE_SIZE" ]]; then
  echo "archive already present"
else
  rm -f "$target"
  if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$ARCHIVE_SIZE" ]]; then rm -f "$target.part"; fi
  if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$ARCHIVE_SIZE" ]]; then
    echo "partial file already complete"
  else
    "${CURL_BIG[@]}" -o "$target.part" "$BASE/archive/$ARCHIVE"
  fi
  got="$(stat -c %s "$target.part")"
  [[ "$got" == "$ARCHIVE_SIZE" ]] || { echo "archive size mismatch: got $got expected $ARCHIVE_SIZE"; exit 1; }
  mv "$target.part" "$target"
fi
echo "[$(date -Is)] archive bytes=$(stat -c %s "$target")"

# 4. Integrity: gzip CRC, then a streamed tar pass checking member names and CSV headers.
gzip -t "$target" || { echo "gzip integrity check failed"; exit 1; }
echo "[$(date -Is)] gzip -t ok"
python3 -I - "$DL_DIR" "$ARCHIVE" "$INVENTORY" <<'PY'
import gzip, hashlib, re, sys, tarfile
from pathlib import Path

dl, archive, inventory = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
cols = ["STATION", "NAME", "LATITUDE", "LONGITUDE", "ELEVATION", "DATE"]
for h in range(24):
    cols += [f"HR{h:02d}{s}" for s in ("Val", "MF", "QF", "S1", "S2")]
cols += ["DlySum", "DlySumMF", "DlySumQF", "DlySumS1", "DlySumS2"]
header = ",".join(f'"{c}"' for c in cols).encode()
name_re = re.compile(r"^([A-Z]{2}[CW][0-9]{8})\.csv$")
inv = {l.split(",", 1)[0] for l in gzip.open(dl / inventory, "rt", encoding="utf-8").read().splitlines()[1:] if l}
members, raw_bytes, names = 0, 0, []
with tarfile.open(dl / archive, "r|gz", bufsize=1 << 20) as tf:
    for m in tf:
        if m.isdir():
            continue
        mm = name_re.match(m.name)
        if not m.isfile() or not mm:
            sys.exit(f"unexpected tar member {m.name!r}")
        data = tf.extractfile(m).read()
        first = data.split(b"\n", 2)
        if first[0].rstrip(b"\r") != header:
            sys.exit(f"{m.name}: unexpected CSV header")
        # NAME is sometimes an empty unquoted field ("USC00018325",,"31.8351",...).
        if len(first) < 2 or not first[1].startswith(f'"{mm.group(1)}",'.encode()):
            sys.exit(f"{m.name}: first data row does not belong to the station")
        members += 1
        raw_bytes += len(data)
        names.append(mm.group(1))
if len(set(names)) != len(names):
    sys.exit("duplicate station members")
if members < 1900:
    sys.exit(f"only {members} station members; expected about 2,100")
not_in_inv = sorted(set(names) - inv)
print(f"tar_members={members} raw_csv_bytes={raw_bytes} inventory_stations={len(inv)} members_not_in_inventory={len(not_in_inv)} {not_in_inv[:10]}")
h = hashlib.sha256()
with open(dl / archive, "rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 22), b""):
        h.update(chunk)
(dl / "download_inventory.tsv").write_text(
    "file_name\tsize_bytes\tsha256\ttar_members\traw_csv_bytes\n"
    f"{archive}\t{(dl / archive).stat().st_size}\t{h.hexdigest()}\t{members}\t{raw_bytes}\n")
print(f"archive_sha256={h.hexdigest()}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
