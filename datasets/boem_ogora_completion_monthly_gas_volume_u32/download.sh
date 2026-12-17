#!/usr/bin/env bash
# Download the pinned BOEM OGOR-A delimited production zips (1947-2025).
#
# Every resource is pinned in resources.tsv by exact byte size and the HTTP
# Last-Modified stamp observed on 2026-12-16. After the first successful
# download, the build phase also pins SHA-256 digests in checksums.sha256.
# BOEM republishes these yearly files when operators re-report. If a file
# drifts, this script fails loudly and never accepts the new content without
# a new pin.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="boem_ogora_completion_monthly_gas_volume_u32"
BASE_URL="${BOEM_OGORA_BASE_URL:-https://www.data.boem.gov/Production/Files}"
PINS="$RECIPE_DIR/resources.tsv"
CHECKSUMS="$RECIPE_DIR/checksums.sha256"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-boem-ogora/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

file_size() { wc -c < "$1" | tr -d ' '; }

total=0
count=0
while IFS=$'\t' read -r name size last_modified; do
  case "$name" in ''|'#'*) continue ;; esac
  out="$DOWNLOAD_DIR/$name"
  part="$out.part"
  hdr="$out.headers"
  if [ -f "$out" ] && [ "$(file_size "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit file=$name bytes=$size"
  else
    rm -f "$out"
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$part"
    if [ -f "$part" ] && [ "$(file_size "$part")" -gt "$size" ]; then
      echo "discarding oversize partial $part"
      rm -f "$part"
    fi
    if [ -f "$part" ] && [ "$(file_size "$part")" = "$size" ] && [ -f "$hdr" ]; then
      echo "partial already complete file=$name"
    else
      echo "downloading file=$name expected_bytes=$size"
      [ -f "$hdr" ] || rm -f "$part"   # never resume a partial whose headers were not recorded
      rm -f "$hdr"
      curl --fail --location --silent --show-error --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --dump-header "$hdr" \
        --output "$part" "$BASE_URL/$name"
    fi
    got_lm="$(tr -d '\r' < "$hdr" | grep -i '^last-modified:' | tail -n 1 | cut -d' ' -f2- || true)"
    if [ -n "$got_lm" ] && [ "$got_lm" != "$last_modified" ]; then
      rm -f "$part" "$hdr"
      echo "FATAL: upstream drift for $name: Last-Modified '$got_lm' != pinned '$last_modified'" >&2
      echo "FATAL: BOEM republished this file; re-pin resources.tsv and checksums.sha256 deliberately" >&2
      exit 1
    fi
    echo "last_modified file=$name value='${got_lm:-<absent>}'"
    actual="$(file_size "$part")"
    if [ "$actual" != "$size" ]; then
      rm -f "$part" "$hdr"
      echo "FATAL: size drift for $name: got $actual bytes, pinned $size" >&2
      echo "FATAL: BOEM republished this file; re-pin resources.tsv and checksums.sha256 deliberately" >&2
      exit 1
    fi
    mv "$part" "$out"
  fi
  total=$((total + size))
  count=$((count + 1))
done < "$PINS"

echo "transport_ok files=$count bytes=$total"

# Semantic validation: one delimited text member per zip, CRC-clean,
# 19 quoted fields per row, PRODUCTION_DATE years inside the file's span.
python3 -I - "$PINS" "$DOWNLOAD_DIR" <<'PY'
import csv, io, re, sys, zipfile
from pathlib import Path

pins, ddir = Path(sys.argv[1]), Path(sys.argv[2])
for line in pins.read_text(encoding="ascii").splitlines():
    if not line or line.startswith("#"):
        continue
    name = line.split("\t")[0]
    m = re.fullmatch(r"ogora(\d{4})(?:-(\d{4}))?delimit\.zip", name)
    if not m:
        raise SystemExit(f"unexpected resource name {name}")
    y0 = int(m.group(1)); y1 = int(m.group(2) or m.group(1))
    with zipfile.ZipFile(ddir / name) as zf:
        infos = zf.infolist()
        expected_member = name[:-4] + ".txt"
        if len(infos) != 1 or infos[0].filename != expected_member:
            raise SystemExit(f"{name}: expected single member {expected_member}, got {[i.filename for i in infos]}")
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"{name}: CRC failure in {bad}")
        with zf.open(infos[0]) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="ascii", newline=""))
            rows = 0
            for row in reader:
                rows += 1
                if len(row) != 19:
                    raise SystemExit(f"{name}: row {rows} has {len(row)} fields, expected 19")
                date = row[2]
                if not re.fullmatch(r"\d{6}", date) or not (y0 <= int(date[:4]) <= y1):
                    raise SystemExit(f"{name}: row {rows} PRODUCTION_DATE {date!r} outside {y0}-{y1}")
                if rows >= 2000:
                    break
            if rows < 1000:
                raise SystemExit(f"{name}: only {rows} rows")
    print(f"semantic_ok file={name} member={expected_member} uncompressed={infos[0].file_size}")
PY

# Checksums: verify against the recipe pin when present; always record what we hold.
( cd "$DOWNLOAD_DIR" && grep -v '^#' "$PINS" | cut -f1 | grep . | xargs sha256sum ) > "$DOWNLOAD_DIR/SHA256SUMS.computed"
if [ -s "$CHECKSUMS" ]; then
  pinned_n="$(grep -c . "$CHECKSUMS")"
  if [ "$pinned_n" != "$count" ]; then
    echo "FATAL: checksums.sha256 lists $pinned_n files, resources.tsv lists $count" >&2
    exit 1
  fi
  ( cd "$DOWNLOAD_DIR" && sha256sum --check --strict "$CHECKSUMS" ) || {
    echo "FATAL: SHA-256 drift against pinned checksums.sha256 (BOEM republished content)" >&2
    exit 1
  }
  echo "sha256_pin=verified files=$count"
else
  echo "WARNING: checksums.sha256 not pinned yet; computed digests in $DOWNLOAD_DIR/SHA256SUMS.computed"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
