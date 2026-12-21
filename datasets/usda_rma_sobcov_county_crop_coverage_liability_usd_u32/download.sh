#!/usr/bin/env bash
# Download the pinned USDA RMA Summary of Business "State/County/Crop with
# Coverage Level" yearly archives sobcov_1989.zip .. sobcov_2025.zip from
# pubfs-rma.fpac.usda.gov (37 files, 80,001,729 bytes).
#
# Pins (resources.tsv): exact byte size, plus the HTTP Last-Modified and ETag
# observed on 2026-12-21. SHA-256 digests live in checksums.sha256.
# Drift policy: size and SHA-256 are the content pins and drift is fatal.
# RMA re-posts old archives from time to time (1989, 2019 and 2020 on
# 2025-05-23, 2021 on 2025-11-24) and republishes the most recent crop years
# weekly (2022 on 2026-12-07, 2023-2025 on 2026-12-14). A changed
# Last-Modified with identical size is therefore logged as a warning, and the
# SHA-256 check decides. A changed size fails before the transfer. Re-pin
# deliberately (resources.tsv + checksums.sha256 + manifest totals), never
# silently. sobcov_2026.zip and sobcov_2027.zip, which are in progress, are
# never fetched.
#
# The server honours Range (Accept-Ranges: bytes), so partial .part files are
# resumed with curl -C -. Stalls are bounded by --speed-limit/--speed-time,
# never by --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usda_rma_sobcov_county_crop_coverage_liability_usd_u32"
BASE_URL="https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/state_county_crop"
PINS="$RECIPE_DIR/resources.tsv"
CHECKSUMS="$RECIPE_DIR/checksums.sha256"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-rma-sobcov/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

file_size() { wc -c < "$1" | tr -d ' '; }

total=0
count=0
while IFS=$'\t' read -r name size last_modified _etag; do
  case "$name" in ''|'#'*) continue ;; esac
  case "$name" in sobcov_19[89][0-9].zip|sobcov_20[0-2][0-9].zip) ;; *) echo "FATAL: unexpected pin $name" >&2; exit 1 ;; esac
  out="$DOWNLOAD_DIR/$name"
  part="$out.part"
  if [ -f "$out" ] && [ "$(file_size "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit file=$name bytes=$size"
  else
    rm -f "$out"
    # Pre-flight HEAD: refuse a republished file of a different size before
    # spending bandwidth; log (do not fail on) a Last-Modified change.
    head_hdr="$(curl --fail --location --silent --show-error --head \
      --retry 10 --retry-delay 5 --retry-all-errors --max-time 60 \
      --user-agent "$UA" "$BASE_URL/$name" | tr -d '\r')"
    got_size="$(printf '%s\n' "$head_hdr" | grep -i '^content-length:' | tail -n 1 | awk '{print $2}' || true)"
    got_lm="$(printf '%s\n' "$head_hdr" | grep -i '^last-modified:' | tail -n 1 | cut -d' ' -f2- || true)"
    if [ "$got_size" != "$size" ]; then
      echo "FATAL: upstream drift for $name: Content-Length '$got_size' != pinned $size" >&2
      echo "FATAL: RMA republished this archive; re-pin resources.tsv, checksums.sha256 and manifest totals deliberately" >&2
      exit 1
    fi
    if [ "$got_lm" != "$last_modified" ]; then
      echo "WARNING: Last-Modified for $name is '$got_lm', pinned '$last_modified' (same size; SHA-256 decides)"
    fi
    if [ -f "$part" ] && [ "$(file_size "$part")" -gt "$size" ]; then
      rm -f "$part"
    fi
    echo "downloading file=$name expected_bytes=$size resume_from=$( [ -f "$part" ] && file_size "$part" || echo 0)"
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$BASE_URL/$name"
    actual="$(file_size "$part")"
    if [ "$actual" != "$size" ]; then
      rm -f "$part"
      echo "FATAL: size mismatch for $name: got $actual bytes, pinned $size" >&2
      exit 1
    fi
    mv "$part" "$out"
  fi
  total=$((total + size))
  count=$((count + 1))
done < "$PINS"

if [ "$count" != 37 ]; then
  echo "FATAL: expected 37 pinned archives (1989-2025), found $count" >&2
  exit 1
fi
echo "transport_ok files=$count bytes=$total"

# Semantic validation: a real ZIP (not an HTML error page) holding exactly one
# sobcovYY.txt / sobcov_YYYY.txt member whose CRC checks out, whose rows all
# have 28 pipe-delimited fields, Commodity Year equal to the file year, and an
# integer Liability Amount (element 21) and signed integer Indemnity Amount
# (element 27). Liability may be blank only on placeholder lines whose Total
# Premium is also blank and indemnity is 0 (1-6 rows/year from 2011; cap 10).
# Full-file checks; the archives are small.
python3 -I - "$PINS" "$DOWNLOAD_DIR" <<'PY'
import re, sys, zipfile
from pathlib import Path

pins, ddir = Path(sys.argv[1]), Path(sys.argv[2])
for line in pins.read_text(encoding="ascii").splitlines():
    if not line or line.startswith("#"):
        continue
    name = line.split("\t")[0]
    year = int(re.fullmatch(r"sobcov_(\d{4})\.zip", name).group(1))
    path = ddir / name
    head = path.read_bytes()[:4]
    if head != b"PK\x03\x04":
        raise SystemExit(f"{name}: not a ZIP archive (starts {head!r})")
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) != 1:
            raise SystemExit(f"{name}: expected 1 member, found {[i.filename for i in infos]}")
        member = infos[0].filename
        if member not in (f"sobcov{year % 100:02d}.txt", f"sobcov_{year}.txt"):
            raise SystemExit(f"{name}: unexpected member {member!r}")
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"{name}: CRC failure in {bad}")
        text = zf.read(member).decode("latin-1")
    lines = text.split("\n")
    while lines and lines[-1].strip() == "":
        lines.pop()
    if len(lines) < 10000:
        raise SystemExit(f"{name}: only {len(lines)} rows")
    blank = 0
    for i, ln in enumerate(lines, 1):
        f = ln.rstrip("\r").split("|")
        if len(f) != 28:
            raise SystemExit(f"{name}: row {i} has {len(f)} fields")
        if f[0].strip() != str(year):
            raise SystemExit(f"{name}: row {i} Commodity Year {f[0]!r}")
        if not re.fullmatch(r"-?\d+", f[26].strip()):
            raise SystemExit(f"{name}: row {i} Indemnity {f[26]!r} not an integer")
        liab = f[20].strip()
        if liab == "":
            # 2011+ "Not Reported" placeholder lines: liability AND premium are
            # blank and indemnity is 0. Tolerated (skipped by build), capped.
            if f[21].strip() != "" or int(f[26]) != 0:
                raise SystemExit(f"{name}: row {i} blank Liability on a non-placeholder line")
            blank += 1
        elif not re.fullmatch(r"\d+", liab):
            raise SystemExit(f"{name}: row {i} Liability {f[20]!r} not a non-negative integer")
    if blank > 10:
        raise SystemExit(f"{name}: {blank} blank-liability placeholder rows (cap 10)")
    print(f"semantic_ok file={name} member={member} rows={len(lines)} blank_liability={blank}")
PY

# Checksums: verify every pinned digest; always record what we hold.
( cd "$DOWNLOAD_DIR" && grep -v '^#' "$PINS" | cut -f1 | grep . | xargs sha256sum ) > "$DOWNLOAD_DIR/SHA256SUMS.computed"
if [ -s "$CHECKSUMS" ]; then
  pinned_n="$(grep -c . "$CHECKSUMS")"
  ( cd "$DOWNLOAD_DIR" && sha256sum --check --strict "$CHECKSUMS" ) || {
    echo "FATAL: SHA-256 drift against pinned checksums.sha256 (RMA republished content)" >&2
    exit 1
  }
  echo "sha256_pin=verified pinned=$pinned_n files=$count"
  if [ "$pinned_n" != "$count" ]; then
    echo "FATAL: only $pinned_n of $count files carry a SHA-256 pin" >&2
    exit 1
  fi
else
  echo "WARNING: checksums.sha256 not pinned yet; computed digests in $DOWNLOAD_DIR/SHA256SUMS.computed"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
