#!/usr/bin/env bash
# Download the pinned NIST mds2-3799 MAT files that hold the dual-comb
# time-transfer series (Fig5.mat clock offsets) plus the README, and validate them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_3799_dualcomb_time_transfer_offsets_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://data.nist.gov/od/ds/mds2-3799"
RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-3799"
UA="openzl-public-datasets-nist-mds2-3799/1.0"

# name size sha256 (from the PDR record components, version 1.0.0)
FILES=(
  "README.txt 6993 51b53b241e9dc7a574e9929aca17c6908bc7f060cf3502fa2771cd342d95b599"
  "Fig5.mat 635891729 7d78d0ab1887d50859b71bded178f5731bd29167db364767734cf34f7eaa25fb"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1) PDR record: identity, public access, NIST license, pinned file sizes/hashes.
record="$DOWNLOAD_DIR/pdr_record.json"
rm -f "$record.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --header "Accept: application/json" --output "$record.part" "$RMM_URL"
mv "$record.part" "$record"
python3 -I - "$record" "${FILES[@]}" <<'PY'
import json, sys
record = json.load(open(sys.argv[1], encoding="utf-8"))
items = record.get("ResultData") or []
if len(items) != 1:
    raise SystemExit(f"expected one PDR record, found {len(items)}")
r = items[0]
if "mds2-3799" not in str(r.get("@id", "")) + str(r.get("ediid", "")) + str(r.get("doi", "")):
    raise SystemExit(f"unexpected PDR record id {r.get('@id')!r}")
if "dual comb" not in str(r.get("title", "")).lower():
    raise SystemExit(f"unexpected title {r.get('title')!r}")
if r.get("accessLevel") != "public":
    raise SystemExit(f"accessLevel changed: {r.get('accessLevel')!r}")
if r.get("license") != "https://www.nist.gov/open/license":
    raise SystemExit(f"license changed: {r.get('license')!r}")
if r.get("version") != "1.0.0":
    raise SystemExit(f"version changed: {r.get('version')!r}")
comps = {c.get("filepath"): c for c in r.get("components", []) if c.get("filepath")}
for spec in sys.argv[2:]:
    name, size, sha = spec.split()
    c = comps.get(name)
    if c is None:
        raise SystemExit(f"{name} missing from PDR record")
    if int(c.get("size", -1)) != int(size) or (c.get("checksum") or {}).get("hash") != sha:
        raise SystemExit(f"{name}: PDR size/checksum changed: {c.get('size')} {c.get('checksum')}")
print(f"pdr_record_ok version=1.0.0 license={r['license']} files={len(sys.argv) - 2}")
PY

# 2) Resumable fetch with size + SHA-256 check (data.nist.gov 302s to S3).
fetch() {
  local name="$1" size="$2" sha="$3"
  local out="$DOWNLOAD_DIR/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && \
     printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "cache_hit file=$name bytes=$size"
    return
  fi
  rm -f "$out"
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
    rm -f "$out.part"
  fi
  local attempt
  for attempt in 1 2 3 4 5; do
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" = "$size" ]; then
      break
    fi
    if curl --fail --location --show-error --silent -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" "$BASE_URL/$name"; then
      break
    fi
    echo "curl attempt $attempt for $name failed; resuming" >&2
    sleep 10
  done
  local got
  got="$(stat -c %s "$out.part" 2>/dev/null || echo 0)"
  if [ "$got" != "$size" ]; then
    echo "FATAL: $name has $got bytes, expected $size" >&2
    exit 1
  fi
  if ! printf '%s  %s\n' "$sha" "$out.part" | sha256sum --check --status; then
    echo "FATAL: $name SHA-256 mismatch; removing partial file" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  echo "downloaded file=$name bytes=$size sha256=$sha"
}

for spec in "${FILES[@]}"; do
  # shellcheck disable=SC2086
  fetch $spec
done

# 3) Semantic checks: README identity and MAT v5 element layout of Fig5.mat.
grep -q "Clock_offset_4km" "$DOWNLOAD_DIR/README.txt" || { echo "FATAL: README does not document Clock_offset_4km" >&2; exit 1; }
grep -q "doi.org/10.18434/mds2-3799" "$DOWNLOAD_DIR/README.txt" || { echo "FATAL: README DOI mismatch" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/dualcomb.py" validate-source --downloads "$DOWNLOAD_DIR" --layout-only

echo "[$(date -Is)] download done dataset=$DATASET_ID"
