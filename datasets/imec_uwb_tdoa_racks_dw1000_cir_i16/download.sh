#!/usr/bin/env bash
# Download the imec-IDLab UWB TDoA "Racks" run processed.csv (DW1000 CIRs)
# plus the dataset card that licenses and links it. Network I/O is curl only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imec_uwb_tdoa_racks_dw1000_cir_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

HF_REPO="iwine-ugent/uwb-positioning-datasets"
HF_REV="d813ce72783241142102723b77c09c0f5fa165d1"
HF_README_URL="https://huggingface.co/datasets/$HF_REPO/resolve/$HF_REV/README.md"
HF_README_LIVE_URL="https://huggingface.co/datasets/$HF_REPO/raw/main/README.md"
HF_README_BYTES=26862
HF_README_SHA256="bb3c27062843cef9278f692b96c4b389e3eb9233674f95a17e332f46385428cd"

SHARE_ID="7FpmH2WqGNYdjcE"
DAV_ROOT="https://cloud.ilabt.imec.be/public.php/dav/files/$SHARE_ID"
CSV_URL="$DAV_ROOT/processed.csv"
CSV_BYTES=254771020
CSV_ETAG="c476647a9a6937c10c4823016d44b5b5"
CSV_LASTMOD="Thu, 30 Nov 2023 16:12:36 GMT"
# SHA-256 of processed.csv. The share exposes no checksum (oc:checksums is
# 404); this value was recorded from the first complete download
# (2026-11-30) and is enforced on every run.
CSV_SHA256="33b46be3893b81ea555d8c695d4318acd685e6806b00b36ff8385c78677b9293"
UA="openzl-public-datasets-imec-uwb-cir/1.0"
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

# 1. Dataset card at the pinned revision: exact bytes, license and the Racks row.
small_get "$HF_README_URL" "$DOWNLOAD_DIR/hf_README.md"
small_get "$HF_README_LIVE_URL" "$DOWNLOAD_DIR/hf_README.live.md"
python3 -I - "$DOWNLOAD_DIR/hf_README.md" "$DOWNLOAD_DIR/hf_README.live.md" \
  "$HF_README_BYTES" "$HF_README_SHA256" "$SHARE_ID" <<'PY'
import hashlib, re, sys
pinned, live, size, sha, token = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5]
data = open(pinned, "rb").read()
if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
    raise SystemExit(f"pinned README changed: bytes={len(data)} sha256={hashlib.sha256(data).hexdigest()}")
row = re.compile(r"^\|\s*Racks\s*\|\s*15\s*\|\s*15505\s*\|\s*NLOS\s*\|\s*\[Download\]\(https://cloud\.ilabt\.imec\.be/index\.php/s/"
                 + re.escape(token) + r"\)\s*\|\s*$", re.M)
for name, path in (("pinned", pinned), ("live", live)):
    text = open(path, encoding="utf-8").read()
    if not re.match(r"^---\s*\nlicense:\s*apache-2\.0\s*\n", text):
        raise SystemExit(f"{name} README: front matter no longer declares 'license: apache-2.0'")
    if not row.search(text):
        raise SystemExit(f"{name} README: Racks row linking share {token} not found")
    for needle in ("Qorvo DW1000", "a superframe indicates one transmission by the tag (received by multiple anchors)"):
        if needle not in text:
            raise SystemExit(f"{name} README: missing {needle!r}")
print("readme_validation=ok license=apache-2.0 racks_row=ok share=" + token)
PY

# 2. Share listing: processed.csv must still be the pinned object.
rm -f "$DOWNLOAD_DIR/share_propfind.xml.part"
curl --fail --silent --show-error --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" -X PROPFIND -H "$XHR" -H "Depth: 1" \
  -H "Content-Type: application/xml" \
  --data '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/><d:getlastmodified/><d:getcontentlength/></d:prop></d:propfind>' \
  --output "$DOWNLOAD_DIR/share_propfind.xml.part" "$DAV_ROOT/"
mv "$DOWNLOAD_DIR/share_propfind.xml.part" "$DOWNLOAD_DIR/share_propfind.xml"
python3 -I - "$DOWNLOAD_DIR/share_propfind.xml" "$SHARE_ID" "$CSV_BYTES" "$CSV_ETAG" "$CSV_LASTMOD" <<'PY'
import sys, xml.etree.ElementTree as ET
path, token, size, etag, lastmod = sys.argv[1:6]
ns = {"d": "DAV:"}
root = ET.parse(path).getroot()
hit = None
for resp in root.findall("d:response", ns):
    href = resp.findtext("d:href", default="", namespaces=ns)
    if href.rstrip("/").endswith(f"/{token}/processed.csv"):
        hit = resp
if hit is None:
    raise SystemExit("processed.csv not listed in the share")
props = {el.tag.split("}")[1]: (el.text or "") for el in hit.iter() if el.tag.startswith("{DAV:}get")}
if props.get("getcontentlength") != size:
    raise SystemExit(f"processed.csv size changed: {props.get('getcontentlength')} != {size}")
if props.get("getetag", "").strip('"') != etag or props.get("getlastmodified") != lastmod:
    print(f"WARNING: etag/last-modified differ from pinned ({props}); relying on size + sha256")
print(f"share_validation=ok processed.csv bytes={size} etag={props.get('getetag')}")
PY

# 3. processed.csv: resumable download; restart from zero if resume is refused.
OUT="$DOWNLOAD_DIR/processed.csv"
if [ -f "$OUT" ] && [ "$(stat -c %s "$OUT")" = "$CSV_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit processed.csv"
else
  rm -f "$OUT"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$OUT.part"
  ok=0
  for attempt in 1 2 3 4; do
    if [ -f "$OUT.part" ] && [ "$(stat -c %s "$OUT.part")" -ge "$CSV_BYTES" ]; then
      [ "$(stat -c %s "$OUT.part")" = "$CSV_BYTES" ] && { ok=1; break; }
      rm -f "$OUT.part"
    fi
    echo "attempt=$attempt resume_from=$( [ -f "$OUT.part" ] && stat -c %s "$OUT.part" || echo 0 )"
    set +e
    curl --fail --location --show-error --silent -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((CSV_BYTES + 1024)) \
      --user-agent "$UA" -H "$XHR" --output "$OUT.part" "$CSV_URL"
    rc=$?
    set -e
    if [ "$rc" = 0 ] && [ "$(stat -c %s "$OUT.part")" = "$CSV_BYTES" ]; then ok=1; break; fi
    echo "curl rc=$rc size=$( [ -f "$OUT.part" ] && stat -c %s "$OUT.part" || echo 0 )"
    case "$rc" in
      33|36|22) echo "resume refused or failed; restarting from zero"; rm -f "$OUT.part" ;;
    esac
    sleep 5
  done
  [ "$ok" = 1 ] || { echo "FATAL: processed.csv download did not complete" >&2; exit 1; }
  mv "$OUT.part" "$OUT"
fi

actual_sha="$(sha256sum "$OUT" | cut -d' ' -f1)"
echo "processed.csv sha256=$actual_sha bytes=$(stat -c %s "$OUT")"
if [ -n "$CSV_SHA256" ] && [ "$actual_sha" != "$CSV_SHA256" ]; then
  echo "FATAL: processed.csv sha256 mismatch (expected $CSV_SHA256)" >&2
  exit 1
fi
printf '%s  processed.csv\n' "$actual_sha" > "$DOWNLOAD_DIR/processed.csv.sha256"

# 4. Semantic check: exact header, complete final line, well-formed first and last rows.
python3 -I - "$OUT" "$RECIPE_DIR/scripts" <<'PY'
import csv, io, sys
path, scripts = sys.argv[1], sys.argv[2]
sys.path.insert(0, scripts)
import common as C
C.raise_field_limit()
with open(path, "rb") as fh:
    head = fh.read(20000)
    fh.seek(-6000, 2)
    tail = fh.read()
if not tail.endswith(b"\n"):
    raise SystemExit("processed.csv does not end with a newline (truncated?)")
lines = head.decode("ascii").split("\n")
header = next(csv.reader([lines[0].rstrip("\r")]))
if header != C.EXPECTED_HEADER:
    raise SystemExit(f"unexpected header {header}")
last = tail.decode("ascii").rstrip("\n").split("\n")[-1]
for label, line in (("first", lines[1]), ("last", last)):
    row = next(csv.reader([line.rstrip("\r")]))
    if len(row) != len(header) or len(row[-1]) != C.CIR_HEX_CHARS:
        raise SystemExit(f"{label} data row malformed")
    bytes.fromhex(row[-1])
    if C.superframe_id(row[3]) is None or C.anchor_id(row[4]) is None:
        raise SystemExit(f"{label} data row has bad superframe/anchor")
    if [row[C.COL[k]].strip() for k in C.EXPECTED_PHY] != list(C.EXPECTED_PHY.values()):
        raise SystemExit(f"{label} data row PHY config differs: {row[5:9]}")
print("csv_validation=ok header=21 columns, cir=2400 hex chars, PHY ch5/110kbps/tx30")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
