#!/usr/bin/env bash
# Download the pinned RCSB Mol* VolumeServer full-unit-cell X-ray density
# responses (one BinaryCIF document per PDB entry, both 2Fo-Fc and Fo-Fc maps).
# Sequential, polite requests to maps.rcsb.org only (never the EBI mirror).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="rcsb_volserver_xray_2fofc_density_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ENTRIES="$RECIPE_DIR/entries.tsv"
BASE="https://maps.rcsb.org"
DETAIL=6
UA="openzl-public-datasets-rcsb-volserver/1.0 (sequential; contact via repository)"
SLEEP_S="${SLEEP_S:-1}"

mkdir -p "$DL/cells" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID entries=$(($(wc -l < "$ENTRIES") - 1))"

small_get() {  # url output max_bytes
  curl --fail --silent --show-error --location --compressed \
    --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License evidence (CC0 sentence covering RCSB programmatic APIs) and the
#    RCSB web-API overview that lists the VolumeServer API at maps.rcsb.org.
small_get "https://www.rcsb.org/pages/usage-policy" "$DL/rcsb_usage_policy.html" 5000000
small_get "https://www.rcsb.org/docs/programmatic-access/web-apis-overview" "$DL/rcsb_web_apis_overview.html" 5000000
python3 -I - "$DL/rcsb_usage_policy.html" "$DL/rcsb_web_apis_overview.html" <<'PY'
import html, re, sys
def text(p):
    t = open(p, encoding="utf-8", errors="replace").read()
    links = t
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t), links
pol, _ = text(sys.argv[1])
for needle in ("available under the CC0 1.0 Universal (CC0 1.0) Public Domain Dedication",
               "All data provided by RCSB PDB programmatic APIs are available under the same license"):
    if needle not in pol:
        raise SystemExit(f"FATAL: usage policy no longer contains: {needle!r}")
api, raw = text(sys.argv[2])
if "VolumeServer API" not in api or "maps.rcsb.org" not in raw:
    raise SystemExit("FATAL: RCSB web-API overview no longer lists the VolumeServer API at maps.rcsb.org")
print("license_evidence=ok CC0-1.0 (RCSB usage policy; VolumeServer listed as RCSB web API)")
PY

# 2. Server identity: the pinned VolumeServer version.
small_get "$BASE/openapi.json" "$DL/volserver_openapi.json" 2000000
python3 -I - "$DL/volserver_openapi.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
v = d.get("info", {}).get("version")
if v != "0.9.8":
    raise SystemExit(f"FATAL: VolumeServer version changed: {v!r} != '0.9.8'")
print("server_version=0.9.8")
PY

# 3. One full-unit-cell response per pinned entry (detail=6 allows up to
#    25.17M voxels; every pinned entry is <= 3,000,000 voxels so the server
#    returns sample rate 1, which the validator enforces).
LEDGER="$DL/codes_sha256.tsv"
: > "$LEDGER.new"
n_ok=0; n_cached=0; n_fetched=0
while IFS=$'\t' read -r -u 3 pid _rest; do
  [ "$pid" = "pdb_id" ] && continue
  out="$DL/cells/$pid.bcif"
  if [ -s "$out" ] && python3 -I "$RECIPE_DIR/scripts/volserver_entry.py" check "$ENTRIES" "$pid" "$out" "$LEDGER.new" >/dev/null; then
    n_cached=$((n_cached + 1)); n_ok=$((n_ok + 1)); continue
  fi
  rm -f "$out" "$out.part"
  ok=0
  for attempt in 1 2 3; do
    if curl --fail --silent --show-error --location --compressed \
         --retry 5 --retry-delay 10 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
         --user-agent "$UA" --output "$out.part" \
         "$BASE/x-ray/$pid/cell?detail=$DETAIL"; then
      if python3 -I "$RECIPE_DIR/scripts/volserver_entry.py" check "$ENTRIES" "$pid" "$out.part" "$LEDGER.new"; then
        mv "$out.part" "$out"; ok=1; break
      fi
      echo "FATAL: semantic validation failed for $pid" >&2
      rm -f "$out.part"
      exit 1
    fi
    echo "transport failure for $pid (attempt $attempt); retrying" >&2
    sleep 30
  done
  if [ "$ok" != 1 ]; then echo "FATAL: could not fetch $pid" >&2; exit 1; fi
  n_fetched=$((n_fetched + 1)); n_ok=$((n_ok + 1))
  sleep "$SLEEP_S"
done 3< "$ENTRIES"
mv "$LEDGER.new" "$LEDGER"

expected=$(($(wc -l < "$ENTRIES") - 1))
if [ "$n_ok" != "$expected" ] || [ "$(wc -l < "$LEDGER")" != "$expected" ]; then
  echo "FATAL: validated $n_ok responses, expected $expected" >&2; exit 1
fi
echo "responses_ok=$n_ok cached=$n_cached fetched=$n_fetched bytes=$(du -sb "$DL/cells" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
