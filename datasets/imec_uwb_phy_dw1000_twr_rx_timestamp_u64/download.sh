#!/usr/bin/env bash
# Download the 15 office_lab_node_NN_short.csv tag-node files of the imec-IDLab
# UWB PHY Settings dataset (Nextcloud share rFWMHfD5WaD6HWy) plus the dataset
# card that licenses and links it. Network I/O is curl only. The 0.37-1.75 GB
# full office_lab_node_NN.csv files (same rows + CIR hex) are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imec_uwb_phy_dw1000_twr_rx_timestamp_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

HF_REPO="iwine-ugent/uwb-positioning-datasets"
HF_REV="d813ce72783241142102723b77c09c0f5fa165d1"
HF_README_URL="https://huggingface.co/datasets/$HF_REPO/resolve/$HF_REV/README.md"
HF_README_LIVE_URL="https://huggingface.co/datasets/$HF_REPO/raw/main/README.md"
HF_README_BYTES=26862
HF_README_SHA256="bb3c27062843cef9278f692b96c4b389e3eb9233674f95a17e332f46385428cd"

SHARE_ID="rFWMHfD5WaD6HWy"
DAV_ROOT="https://cloud.ilabt.imec.be/public.php/dav/files/$SHARE_ID"
CSV_DIR_URL="$DAV_ROOT/Processed%20files%20(csv)"
DESC_URL="$DAV_ROOT/Experiment%20description.md"
DESC_BYTES=1403
UA="openzl-public-datasets-imec-uwb-phy/1.0"
XHR="X-Requested-With: XMLHttpRequest"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # url output [extra curl args...]
  local url="$1" out="$2"; shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" "$@" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1. Dataset card: pinned exact bytes, plus the live card; license and PHY section link.
small_get "$HF_README_URL" "$DOWNLOAD_DIR/hf_README.md"
small_get "$HF_README_LIVE_URL" "$DOWNLOAD_DIR/hf_README.live.md"
python3 -I - "$DOWNLOAD_DIR/hf_README.md" "$DOWNLOAD_DIR/hf_README.live.md" \
  "$HF_README_BYTES" "$HF_README_SHA256" "$SHARE_ID" <<'PY'
import hashlib, re, sys
pinned, live, size, sha, token = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5]
data = open(pinned, "rb").read()
if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
    raise SystemExit(f"pinned README changed: bytes={len(data)} sha256={hashlib.sha256(data).hexdigest()}")
link = "[The Dataset can be downloaded here](https://cloud.ilabt.imec.be/index.php/s/" + token + ")"
for name, path in (("pinned", pinned), ("live", live)):
    text = open(path, encoding="utf-8").read()
    if not re.match(r"^---\s*\nlicense:\s*apache-2\.0\s*\n", text):
        raise SystemExit(f"{name} README: front matter no longer declares 'license: apache-2.0'")
    sec = text.split("\n## UWB PHY Settings Dataset\n", 1)
    if len(sec) != 2:
        raise SystemExit(f"{name} README: 'UWB PHY Settings Dataset' section not found")
    body = sec[1].split("\n## ", 1)[0]
    for needle in (link, "Qorvo DW1000", "Asymmetric Double-Sided Two-Way Ranging (ADS-TWR)",
                   "| T1 -- T6     | Processed timestamps from the ADS-TWR protocol"):
        if needle not in body:
            raise SystemExit(f"{name} README PHY section: missing {needle!r}")
print("readme_validation=ok license=apache-2.0 phy_section_link=" + token)
PY

# 2. Experiment description on the share (small, documents the campaign).
small_get "$DESC_URL" "$DOWNLOAD_DIR/Experiment_description.md" -H "$XHR"
python3 -I - "$DOWNLOAD_DIR/Experiment_description.md" "$DESC_BYTES" <<'PY'
import sys
path, size = sys.argv[1], int(sys.argv[2])
text = open(path, "rb").read()
if len(text) != size or b"864k ranges are collected" not in text or b"anchors[15]" not in text:
    raise SystemExit(f"Experiment description.md unexpected (bytes={len(text)})")
print("experiment_description=ok")
PY

# 3. Share listing of 'Processed files (csv)/': every short file must keep its pinned size.
rm -f "$DOWNLOAD_DIR/csv_propfind.xml.part"
curl --fail --silent --show-error --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" -X PROPFIND -H "$XHR" -H "Depth: 1" \
  -H "Content-Type: application/xml" \
  --data '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/><d:getlastmodified/><d:getcontentlength/></d:prop></d:propfind>' \
  --output "$DOWNLOAD_DIR/csv_propfind.xml.part" "$CSV_DIR_URL/"
mv "$DOWNLOAD_DIR/csv_propfind.xml.part" "$DOWNLOAD_DIR/csv_propfind.xml"
python3 -I - "$DOWNLOAD_DIR/csv_propfind.xml" "$RECIPE_DIR/scripts" <<'PY'
import sys, urllib.parse, xml.etree.ElementTree as ET
path, scripts = sys.argv[1], sys.argv[2]
sys.path.insert(0, scripts); sys.dont_write_bytecode = True
import common as C
ns = {"d": "DAV:"}
listed = {}
for resp in ET.parse(path).getroot().findall("d:response", ns):
    href = urllib.parse.unquote(resp.findtext("d:href", default="", namespaces=ns))
    size = resp.findtext(".//d:getcontentlength", default="", namespaces=ns)
    listed[href.rstrip("/").rsplit("/", 1)[-1]] = size
for name, (size, _sha) in C.SHORT_FILES.items():
    if listed.get(name) != str(size):
        raise SystemExit(f"{name}: listed size {listed.get(name)} != pinned {size}")
print(f"share_validation=ok short_files={len(C.SHORT_FILES)} total_bytes={sum(s for s, _ in C.SHORT_FILES.values())}")
PY

# 4. The 15 tag-node short CSVs: resumable, size-checked, semantically checked.
python3 -I -c "
import sys; sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True
import common as C
for n, (s, h) in C.SHORT_FILES.items(): print(n, s, h or '-')
" "$RECIPE_DIR/scripts" > "$DOWNLOAD_DIR/.file_list"

fetch_csv() {  # name size
  local name="$1" size="$2" out="$DOWNLOAD_DIR/$1" url="$CSV_DIR_URL/$1" ok=0 rc attempt
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $name"; return 0
  fi
  rm -f "$out"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out.part"
  for attempt in 1 2 3 4; do
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -ge "$size" ]; then
      [ "$(stat -c %s "$out.part")" = "$size" ] && { ok=1; break; }
      rm -f "$out.part"
    fi
    echo "$name attempt=$attempt resume_from=$( [ -f "$out.part" ] && stat -c %s "$out.part" || echo 0 )"
    set +e
    curl --fail --location --show-error --silent -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1024)) \
      --user-agent "$UA" -H "$XHR" --output "$out.part" "$url"
    rc=$?
    set -e
    if [ "$rc" = 0 ] && [ "$(stat -c %s "$out.part")" = "$size" ]; then ok=1; break; fi
    echo "$name curl rc=$rc size=$( [ -f "$out.part" ] && stat -c %s "$out.part" || echo 0 )"
    case "$rc" in 33|36|22) echo "resume refused or failed; restarting from zero"; rm -f "$out.part" ;; esac
    sleep 5
  done
  [ "$ok" = 1 ] || { echo "FATAL: $name download did not complete" >&2; exit 1; }
  mv "$out.part" "$out"
}

: > "$DOWNLOAD_DIR/SHA256SUMS.part"
while read -r name size pinned_sha; do
  fetch_csv "$name" "$size"
  sha="$(sha256sum "$DOWNLOAD_DIR/$name" | cut -d' ' -f1)"
  echo "$name bytes=$(stat -c %s "$DOWNLOAD_DIR/$name") sha256=$sha"
  if [ "$pinned_sha" != "-" ] && [ "$sha" != "$pinned_sha" ]; then
    echo "FATAL: $name sha256 $sha != pinned $pinned_sha" >&2; exit 1
  fi
  printf '%s  %s\n' "$sha" "$name" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
done < "$DOWNLOAD_DIR/.file_list"
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"

# 5. Semantic check of every file: exact header (contains T4, not an HTML/error body),
#    complete final line, first and last data rows with an integral 40-bit T4.
python3 -I - "$DOWNLOAD_DIR" "$RECIPE_DIR/scripts" <<'PY'
import csv, sys
from pathlib import Path
dl, scripts = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, scripts); sys.dont_write_bytecode = True
import common as C
for name in C.SHORT_FILES:
    p = dl / name
    with p.open("rb") as fh:
        head = fh.read(8192)
        fh.seek(max(0, p.stat().st_size - 8192))
        tail = fh.read()
    if head.lstrip()[:1] == b"<" or b"T4" not in head.split(b"\n", 1)[0]:
        raise SystemExit(f"{name}: not a CSV with a T4 column (HTML/error body?)")
    if not tail.endswith(b"\n"):
        raise SystemExit(f"{name}: does not end with a newline (truncated?)")
    hl = head.decode("ascii").split("\n")
    header = next(csv.reader([hl[0].rstrip("\r")]))
    if header != C.EXPECTED_HEADER:
        raise SystemExit(f"{name}: unexpected header {header}")
    last = tail.decode("ascii").rstrip("\r\n").split("\n")[-1].rstrip("\r")
    for label, line in (("first", hl[1].rstrip("\r")), ("last", last)):
        row = next(csv.reader([line]))
        if len(row) != len(header):
            raise SystemExit(f"{name}: {label} data row has {len(row)} fields")
        v, kind = C.parse_tick(row[C.COL["T4"]])
        if v is None or not 0 <= v < C.COUNTER_MODULUS:
            raise SystemExit(f"{name}: {label} row T4 {row[C.COL['T4']]!r} invalid")
print(f"csv_validation=ok files={len(C.SHORT_FILES)} header=31 columns incl. T4")
PY
rm -f "$DOWNLOAD_DIR/.file_list"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
