#!/usr/bin/env bash
# Download the AcmeTrace Kalos per-GPU DCGM frame-buffer-used CSV (FB_USED.csv,
# 1,150,709,917 bytes)
# plus the dataset LICENSE.txt (CC BY 4.0 legal code) and README.md, all pinned
# to Hugging Face commit a484f7763a7812fc72eb49b8ba865b12fe7638e1 via
# resolve/<sha>/ URLs. Network I/O is curl only; Python only inspects files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_acmetrace_kalos_dcgm_fb_used_mib_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-acmetrace/1.0"

REV="a484f7763a7812fc72eb49b8ba865b12fe7638e1"
BASE="https://huggingface.co/datasets/Qinghao/AcmeTrace/resolve/$REV"
CSV_URL="$BASE/data/utilization/kalos/FB_USED.csv"
CSV_BYTES=1150709917
CSV_SHA256="59d90dc68a17eab03cba32453d26959b209c88ef394642c555200c5d8f26de3b"  # HF LFS oid (sha256), not the xetHash 960b105d...
LICENSE_URL="$BASE/LICENSE.txt"
LICENSE_BYTES=18653
LICENSE_SHA256="9bbc1ea9fe5c96df01b311a2ac864d5b18fc87b9948bfd14770e4b44db755ee9"
README_URL="$BASE/README.md"
README_BYTES=18432
README_SHA256="46ef7330ea121b407d505d75d40454fafad8195b3532ff7fc03e4159b0d74a74"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

sha_ok() {  # path bytes sha256
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] \
    && printf '%s  %s\n' "$3" "$1" | sha256sum --check --status
}

small_get() {  # url output bytes sha256
  local url="$1" out="$2" bytes="$3" sha="$4"
  if sha_ok "$out" "$bytes" "$sha"; then echo "cache_hit $(basename "$out")"; return 0; fi
  rm -f "$out" "$out.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --max-filesize 1000000 --user-agent "$UA" \
    --output "$out.part" "$url"
  sha_ok "$out.part" "$bytes" "$sha" || { echo "FATAL: size/sha256 mismatch for $url" >&2; exit 1; }
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$bytes"
}

# 1. License and dataset card (content pinned by commit and sha256).
small_get "$LICENSE_URL" "$DOWNLOAD_DIR/LICENSE.txt" "$LICENSE_BYTES" "$LICENSE_SHA256"
grep -q "Attribution 4.0 International" "$DOWNLOAD_DIR/LICENSE.txt" \
  && grep -q "Creative Commons Attribution 4.0 International Public License" "$DOWNLOAD_DIR/LICENSE.txt" \
  || { echo "FATAL: LICENSE.txt is not the CC BY 4.0 legal code" >&2; exit 1; }
small_get "$README_URL" "$DOWNLOAD_DIR/README.md" "$README_BYTES" "$README_SHA256"
for needle in "Characterization of Large Language Model Development in the Datacenter" \
              "collected from DCGM & Prometheus" "interval is 15 seconds"; do
  grep -qF "$needle" "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README.md lacks: $needle" >&2; exit 1; }
done
echo "license_validation=ok CC-BY-4.0"

# 2. FB_USED.csv. Always re-invoke curl on the stable resolve/<sha> URL (the
#    302 target is a signed, expiring CDN URL) and resume the .part file.
target="$DOWNLOAD_DIR/FB_USED.csv"
if sha_ok "$target" "$CSV_BYTES" "$CSV_SHA256"; then
  echo "cache_hit FB_USED.csv"
else
  rm -f "$target"
  attempt=0
  while :; do
    if [[ -f "$target.part" ]] && [[ "$(stat -c %s "$target.part")" -ge "$CSV_BYTES" ]]; then
      if sha_ok "$target.part" "$CSV_BYTES" "$CSV_SHA256"; then
        break
      fi
      echo "discarding full-size or oversized .part with wrong sha256"
      rm -f "$target.part"
    fi
    attempt=$((attempt + 1))
    if (( attempt > 30 )); then
      echo "FATAL: giving up on FB_USED.csv after 30 attempts" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetch attempt=$attempt have=$(stat -c %s "$target.part" 2>/dev/null || echo 0)/$CSV_BYTES"
    curl --fail --silent --show-error --location \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$CSV_URL" \
      || { echo "curl exit $? ; retrying"; sleep 10; }
  done
  mv "$target.part" "$target"
fi
sha_ok "$target" "$CSV_BYTES" "$CSV_SHA256" || { echo "FATAL: sha256 mismatch for FB_USED.csv" >&2; exit 1; }

# 3. Semantic check: header 'Time,' + 2,344 '172.31.x.y-<gpu>' columns, first
#    data row timestamp, and a last row with 2,345 fields and integer MiB in
#    0..81,920 (A100 80GB); a larger value means wrong units or mixed GPU types.
python3 -I - "$target" <<'PY'
import re
import sys

path = sys.argv[1]
with open(path, "rb") as fh:
    header = fh.readline()
    first = fh.readline()
    fh.seek(-200000, 2)
    tail = fh.read()
if not header.startswith(b"Time,172.31.") or not header.endswith(b"\n"):
    raise SystemExit("FATAL: header does not start with 'Time,172.31.'")
cols = header[:-1].split(b",")
if len(cols) != 2345 or len(set(cols)) != 2345:
    raise SystemExit(f"FATAL: header has {len(cols)} fields (expected 2345 unique)")
bad = [c for c in cols[1:] if not re.fullmatch(rb"172\.31\.\d{1,3}\.\d{1,3}-[0-7]", c)]
if bad:
    raise SystemExit(f"FATAL: unexpected GPU column names {bad[:3]!r}")
if not first.startswith(b"2023-08-15 15:30:15+08:00,"):
    raise SystemExit(f"FATAL: unexpected first row {first[:40]!r}")
if not tail.endswith(b"\n"):
    raise SystemExit("FATAL: file does not end with a newline")
last = tail[:-1].rsplit(b"\n", 1)[-1].split(b",")
if len(last) != 2345 or last[0] != b"2023-08-31 08:00:00+08:00":
    raise SystemExit(f"FATAL: unexpected last row ({len(last)} fields, {last[0][:40]!r})")
vals = [float(x) for x in last[1:] if x]
if len(vals) < 2000 or any(v != int(v) or not 0 <= v <= 81920 for v in vals):
    raise SystemExit("FATAL: last row values are not integer MiB in 0..81920")
if max(vals) <= 65535:
    raise SystemExit("FATAL: last row has no value above 65535 MiB (unexpected unit)")
print(f"csv_validation=ok columns={len(cols) - 1} last_row_reporting={len(vals)}")
PY
echo "file_validation=ok FB_USED.csv bytes=$CSV_BYTES sha256=$CSV_SHA256"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
