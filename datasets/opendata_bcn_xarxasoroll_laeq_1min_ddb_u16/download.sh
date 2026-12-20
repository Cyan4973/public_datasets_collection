#!/usr/bin/env bash
# Download the 12 pinned calendar-2025 monthly 1-minute noise-level ZIPs of the
# Barcelona environmental noise monitoring network (Open Data BCN,
# xarxasoroll-equipsmonitor-dades, CC BY 4.0) plus the small installation
# register CSV (xarxasoroll-equipsmonitor-instal, CC BY 4.0, annotation only),
# and validate them semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opendata_bcn_xarxasoroll_laeq_1min_ddb_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bcn-xarxasoroll-download/1.0"
EXPECTED_FILES=12
EXPECTED_BYTES=663717881
INSTAL_URL="https://opendata-ajuntament.barcelona.cat/data/dataset/cbecfbef-c925-4838-94ff-0c88e7a7b5f5/resource/f4562942-1fd8-48fb-9e9d-d41088f97a03/download"
INSTAL_FILE="XarxaSoroll_EquipsMonitor_Soroll.csv"
INSTAL_PINNED_SIZE=112516
INSTAL_PINNED_SHA="b0bc66d75c8f628b433886cf28e925d872e0d6a3951a1399519561c451c0d8ed"
INSTAL_HEADER="Id_Instal,Codi_Carrer,Tipus_Via,Nom_Carrer,Num_Carrer,Codi_Barri,Nom_Barri,Codi_Districte,Nom_Districte,Latitud,Longitud,Data_Instalacio,Data_DesInstalacio,Font"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

command -v curl >/dev/null || { echo "FATAL: curl is required" >&2; exit 1; }
command -v python3 >/dev/null || { echo "FATAL: python3 is required" >&2; exit 1; }

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'month\tfilename\tsize_bytes\tsha256\trows\tfirst_utc\tlast_utc\turl\n' > "$PLAN.tmp"

count=0
total=0
while IFS=$'\t' read -r month filename resource_id size_bytes member member_size member_crc last_modified url; do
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
      part_size=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
      if (( part_size >= size_bytes )); then
        # A complete (or oversized) partial makes curl -C - fail with 416; stop retrying.
        break
      fi
      if (( attempt >= 5 )); then
        echo "FATAL: repeated curl failure for $filename" >&2
        exit 1
      fi
      echo "retry $attempt month=$month partial=$part_size"
      sleep 10
    done
    part_size=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
    if (( part_size != size_bytes )); then
      echo "FATAL: size mismatch $filename expected=$size_bytes actual=$part_size" >&2
      mv "$target.part" "$target.bad" 2>/dev/null || true
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  # Semantic validation: single pinned CSV member with pinned uncompressed size
  # and CRC-32; full decompression (zipfile re-checks the CRC at end of
  # stream); exact header; LF termination; first/last rows parse as
  # Timestamp_UTC,Timestamp_local,Id_Instal,level and the first/last UTC
  # timestamps fall inside the local calendar month (+-1 day margin).
  if ! info="$(python3 -I -B - "$target" "$month" "$member" "$member_size" "$member_crc" <<'PY'
import re, sys, zipfile, datetime
path, month, member, msize, mcrc = sys.argv[1:6]
with zipfile.ZipFile(path) as z:
    infos = z.infolist()
    if len(infos) != 1 or infos[0].filename != member:
        sys.exit(f"unexpected members {[i.filename for i in infos]}")
    zi = infos[0]
    if zi.file_size != int(msize) or f"{zi.CRC:08x}" != mcrc:
        sys.exit(f"member size/crc {zi.file_size}/{zi.CRC:08x} != pinned {msize}/{mcrc}")
    n_lf = 0
    total = 0
    head = b""
    tail = b""
    with z.open(zi) as f:
        while True:
            chunk = f.read(1 << 24)
            if not chunk:
                break
            if not head:
                head = chunk[:4096]
            n_lf += chunk.count(b"\n")
            total += len(chunk)
            tail = (tail + chunk)[-4096:]
if total != int(msize):
    sys.exit(f"decompressed {total} bytes != {msize}")
lines = head.split(b"\n")
if lines[0].rstrip(b"\r") != b"Timestamp_UTC,Timestamp_local,Id_Instal,Nivell_LAeq_1min":
    sys.exit(f"bad header {lines[0][:100]!r}")
if not tail.endswith(b"\n"):
    sys.exit("CSV does not end with LF (truncated?)")
row = re.compile(rb"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ),\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d,[1-9]\d{0,5},\d{1,3}(\.\d)?")
last_line = tail.split(b"\n")[-2].rstrip(b"\r")
first = row.fullmatch(lines[1].rstrip(b"\r"))
last = row.fullmatch(last_line)
if not first or not last:
    sys.exit(f"bad first/last row {lines[1]!r} / {last_line!r}")
y, m = int(month[:4]), int(month[5:7])
lo = datetime.datetime(y, m, 1) - datetime.timedelta(days=1)
hi = datetime.datetime(y + (m == 12), m % 12 + 1, 1) + datetime.timedelta(days=1)
for g in (first, last):
    t = datetime.datetime.strptime(g.group(1).decode(), "%Y-%m-%dT%H:%M:%SZ")
    if not (lo <= t < hi):
        sys.exit(f"timestamp {t} outside month {month}")
print(n_lf - 1, first.group(1).decode(), last.group(1).decode())
PY
  )"; then
    echo "FATAL: semantic validation failed for $filename" >&2
    mv "$target" "$target.bad"
    exit 1
  fi
  read -r rows first_utc last_utc <<<"$info"
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$filename" "$size_bytes" "$sha" "$rows" "$first_utc" "$last_utc" "$url" >> "$PLAN.tmp"
  echo "ok month=$month rows=$rows first=$first_utc last=$last_utc sha256=$sha"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES files, got $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "FATAL: expected $EXPECTED_BYTES bytes, got $total" >&2; exit 1; }

# Installation register (~110 KB, living file; used only to annotate the index
# with street/district/noise-source category). Header is enforced; a size or
# checksum change relative to the 2026-12-19 pin is logged, not fatal.
echo "fetch installation register url=$INSTAL_URL"
curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5 \
  --retry-all-errors --max-time 300 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/$INSTAL_FILE.part" "$INSTAL_URL"
first_line="$(head -n 1 "$DOWNLOAD_DIR/$INSTAL_FILE.part" | tr -d '\r\n' | sed 's/^\xEF\xBB\xBF//')"
if [[ "$first_line" != "$INSTAL_HEADER" ]]; then
  echo "FATAL: installation register header changed: $first_line" >&2
  mv "$DOWNLOAD_DIR/$INSTAL_FILE.part" "$DOWNLOAD_DIR/$INSTAL_FILE.bad"
  exit 1
fi
mv "$DOWNLOAD_DIR/$INSTAL_FILE.part" "$DOWNLOAD_DIR/$INSTAL_FILE"
isize="$(stat -c %s "$DOWNLOAD_DIR/$INSTAL_FILE")"
isha="$(sha256sum "$DOWNLOAD_DIR/$INSTAL_FILE" | awk '{print $1}')"
if [[ "$isize" != "$INSTAL_PINNED_SIZE" || "$isha" != "$INSTAL_PINNED_SHA" ]]; then
  echo "WARNING: installation register differs from pin (size=$isize sha256=$isha); annotation only"
fi
printf 'register\t%s\t%s\t%s\t\t\t\t%s\n' "$INSTAL_FILE" "$isize" "$isha" "$INSTAL_URL" >> "$PLAN.tmp"

mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total register_bytes=$isize"
