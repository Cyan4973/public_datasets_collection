#!/usr/bin/env bash
# Download the pinned USDA AMS FGIS yearly export grain inspection CSVs
# (CY1983..CY2025) from fgisonline.ams.usda.gov.
#
# Every file is pinned in resources.tsv by exact byte size and the HTTP
# Last-Modified stamp observed on 2026-12-20; SHA-256 digests are pinned in
# checksums.sha256. CY2026 (the current year, rewritten weekly) is excluded.
# FGIS occasionally republishes past years (CY2022, CY2024 and CY2025 were
# touched in 2025-2026); drift fails loudly and is never accepted without a
# deliberate re-pin.
#
# The server ignores Range requests (probed 2026-12-20: a ranged GET returns
# the full 200 body), so `curl -C -` on a leftover partial would fail with
# "server doesn't support byte ranges". Files are 3-13 MB, so any partial is
# discarded and the file is re-fetched whole; stalls are bounded by
# --speed-limit/--speed-time (no --max-time) and retried by curl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usda_fgis_export_grain_lot_weight_lb_u32"
BASE_URL="https://fgisonline.ams.usda.gov/ExportGrainReport"
PINS="$RECIPE_DIR/resources.tsv"
CHECKSUMS="$RECIPE_DIR/checksums.sha256"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-fgis-export-grain/1.0"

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
    rm -f "$out" "$part"
    echo "downloading file=$name expected_bytes=$size"
    rm -f "$hdr"
    curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --dump-header "$hdr" \
      --output "$part" "$BASE_URL/$name"
    got_lm="$(tr -d '\r' < "$hdr" | grep -i '^last-modified:' | tail -n 1 | cut -d' ' -f2- || true)"
    # FGIS is served by two load-balanced IIS backends (X-Usda-Info WEB-P1 /
    # WEB-P2) whose copies carry Last-Modified stamps a few seconds apart
    # (probed 2026-12-20: CY2023 alternates 16:00:16 / 16:00:19 with the same
    # Content-Length). Only a skew beyond LM_TOLERANCE_S counts as a
    # republish; content identity is enforced by size + SHA-256 below.
    if [ -n "$got_lm" ] && [ "$got_lm" != "$last_modified" ]; then
      got_s="$(date -u -d "$got_lm" +%s 2>/dev/null || echo 0)"
      pin_s="$(date -u -d "$last_modified" +%s 2>/dev/null || echo 0)"
      skew=$((got_s - pin_s)); skew=${skew#-}
      if [ "$got_s" = 0 ] || [ "$pin_s" = 0 ] || [ "$skew" -gt "${LM_TOLERANCE_S:-600}" ]; then
        rm -f "$part" "$hdr"
        echo "FATAL: upstream drift for $name: Last-Modified '$got_lm' != pinned '$last_modified' (skew ${skew}s)" >&2
        echo "FATAL: FGIS republished this file; re-pin resources.tsv and checksums.sha256 deliberately" >&2
        exit 1
      fi
      echo "last_modified_backend_skew file=$name got='$got_lm' pinned='$last_modified' skew_s=$skew (within tolerance)"
    fi
    echo "last_modified file=$name value='${got_lm:-<absent>}'"
    actual="$(file_size "$part")"
    if [ "$actual" != "$size" ]; then
      rm -f "$part" "$hdr"
      echo "FATAL: size mismatch for $name: got $actual bytes, pinned $size" >&2
      exit 1
    fi
    mv "$part" "$out"
  fi
  total=$((total + size))
  count=$((count + 1))
done < "$PINS"

echo "transport_ok files=$count bytes=$total"

# Semantic validation: CSV text (not an HTML error page), the expected
# 112-column header with exactly one 'Pounds' column, a consistent field
# count, Cert Date in the file's year, and digit-only Pounds on early rows.
python3 -I - "$PINS" "$DOWNLOAD_DIR" <<'PY'
import csv, re, sys
from pathlib import Path

pins, ddir = Path(sys.argv[1]), Path(sys.argv[2])
for line in pins.read_text(encoding="ascii").splitlines():
    if not line or line.startswith("#"):
        continue
    name = line.split("\t")[0]
    m = re.fullmatch(r"CY(\d{4})\.csv", name)
    if not m:
        raise SystemExit(f"unexpected resource name {name}")
    year = m.group(1)
    path = ddir / name
    head = path.read_bytes()[:4096].lower()
    if b"<html" in head or b"<!doctype" in head:
        raise SystemExit(f"{name}: payload is HTML, not CSV")
    with path.open("r", encoding="latin-1", newline="") as fh:
        reader = csv.reader(fh)
        header = [h.strip() for h in next(reader)]
        if header[:2] != ["Thursday", "Serial No."] or header.count("Pounds") != 1 or "Metric Ton" not in header:
            raise SystemExit(f"{name}: unexpected header {header[:16]}")
        if len(header) != 112:
            raise SystemExit(f"{name}: header has {len(header)} columns, expected 112")
        p, c = header.index("Pounds"), header.index("Cert Date")
        rows = 0
        for row in reader:
            if not row:
                continue
            rows += 1
            if len(row) != len(header):
                raise SystemExit(f"{name}: row {rows} has {len(row)} fields")
            if not row[c].strip().startswith(year):
                raise SystemExit(f"{name}: row {rows} Cert Date {row[c]!r} not in {year}")
            v = row[p].strip()
            if v and not v.isdigit():
                raise SystemExit(f"{name}: row {rows} Pounds {v!r} not digits")
            if rows >= 2000:
                break
        if rows < 1000:
            raise SystemExit(f"{name}: only {rows} data rows")
    print(f"semantic_ok file={name} columns={len(header)}")
PY

# Checksums: verify every pinned digest; always record what we hold.
( cd "$DOWNLOAD_DIR" && grep -v '^#' "$PINS" | cut -f1 | grep . | xargs sha256sum ) > "$DOWNLOAD_DIR/SHA256SUMS.computed"
if [ -s "$CHECKSUMS" ]; then
  pinned_n="$(grep -c . "$CHECKSUMS")"
  ( cd "$DOWNLOAD_DIR" && sha256sum --check --strict "$CHECKSUMS" ) || {
    echo "FATAL: SHA-256 drift against pinned checksums.sha256 (FGIS republished content)" >&2
    exit 1
  }
  echo "sha256_pin=verified pinned=$pinned_n files=$count"
  if [ "$pinned_n" != "$count" ]; then
    echo "WARNING: only $pinned_n of $count files carry a SHA-256 pin; complete checksums.sha256 from SHA256SUMS.computed"
  fi
else
  echo "WARNING: checksums.sha256 not pinned yet; computed digests in $DOWNLOAD_DIR/SHA256SUMS.computed"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
