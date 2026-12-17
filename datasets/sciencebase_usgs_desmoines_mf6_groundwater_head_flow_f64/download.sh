#!/usr/bin/env bash
# Download the pinned ScienceBase objects of the USGS Des Moines River alluvial
# aquifer MODFLOW 6 data release (doi:10.5066/P13ZDDVY): item JSON (license +
# file inventory), FGDC metadata, readme, model.zip (dis.grb grid) and
# output.zip (head + budget binaries). ScienceBase ignores HTTP Range, so the
# archives are fetched whole into .part files and re-fetched from zero on
# failure; nothing is extracted here.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ITEM_ID="6601d849d34e64ff1548e2ad"
ITEM_URL="https://www.sciencebase.gov/catalog/item/$ITEM_ID?format=json"
FILE_BASE="https://www.sciencebase.gov/catalog/file/get/$ITEM_ID?f=__disk__"
UA="openzl-public-datasets-mf6-desmoines/1.0"

# name | size | md5 | ScienceBase disk key
RESOURCES=(
  "DesMoinesMODFLOW2024.xml|24687|894d179fc8c4bda586f7d26d5c8bf819|77%2F92%2Fbc%2F7792bc3efe3ef9b073d9ae1a9d430858067ff191"
  "readme.txt|46149|6ca4201279e5dcf7fd781cde810817dc|ac%2F3c%2Fe9%2Fac3ce935d7cfe828b9fc8c1e8e3f6d53e5743ea5"
  "model.zip|23583184|aff82fe6009c83f29f53cd2a44be45bd|be%2F60%2F44%2Fbe6044364e5897bfd556958e27867f28ee124f64"
  "output.zip|798572839|488217cfb61e7724b59d23d52e187b34|58%2F65%2F54%2F5865545ea094787bedc97283a7ead96e370fcd2a"
)

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Item JSON: identity, CC0 rights statement, pinned file sizes and MD5s.
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DL/item.json.part" "$ITEM_URL"
mv "$DL/item.json.part" "$DL/item.json"
python3 -I - "$DL/item.json" "${RESOURCES[@]}" <<'PY'
import json, sys
item = json.load(open(sys.argv[1], encoding="utf-8"))
title = item.get("title", "")
if "MODFLOW 6" not in title or "Des Moines River Alluvial Aquifer" not in title:
    raise SystemExit(f"unexpected item title {title!r}")
rights = item.get("rights", "")
if "Creative Commons Zero" not in rights and "publicdomain/zero" not in rights:
    raise SystemExit(f"item rights statement changed: {rights!r}")
files = {f.get("name"): f for f in item.get("files", [])}
for spec in sys.argv[2:]:
    name, size, md5, _ = spec.split("|")
    f = files.get(name)
    if f is None:
        raise SystemExit(f"{name} no longer listed on the item")
    if int(f.get("size", -1)) != int(size) or (f.get("checksum") or {}).get("value", "").lower() != md5:
        raise SystemExit(f"{name} changed upstream: size={f.get('size')} checksum={f.get('checksum')}")
print(f"item_validation=ok title={title!r} rights=CC0 files={len(sys.argv) - 2}")
PY

md5_of() { md5sum "$1" | cut -d' ' -f1; }

fetch() {
  local name="$1" size="$2" md5="$3" key="$4"
  local out="$DL/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "$(md5_of "$out")" = "$md5" ]; then
    echo "cache_hit $name"
    return 0
  fi
  rm -f "$out"
  local attempt
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"   # no Range support upstream: every attempt restarts at byte 0
    echo "[$(date -Is)] fetch $name attempt=$attempt expected_bytes=$size"
    if curl --fail --silent --show-error --location --retry 3 --retry-delay 10 --retry-connrefused \
        --connect-timeout 60 --speed-limit 1024 --speed-time 300 \
        --max-filesize "$((size + 1))" --user-agent "$UA" \
        --output "$out.part" "$FILE_BASE$key"; then
      local got; got="$(stat -c %s "$out.part")"
      if [ "$got" = "$size" ] && [ "$(md5_of "$out.part")" = "$md5" ]; then
        mv "$out.part" "$out"
        echo "fetched $name bytes=$size md5=$md5"
        return 0
      fi
      echo "WARN: $name size/md5 mismatch (bytes=$got)"
    fi
    sleep $((attempt * 15))
  done
  rm -f "$out.part"
  echo "FATAL: could not fetch $name" >&2
  return 1
}

for spec in "${RESOURCES[@]}"; do
  IFS='|' read -r name size md5 key <<<"$spec"
  fetch "$name" "$size" "$md5" "$key"
done

# 2. Semantic checks: license text in FGDC metadata, readme names the members,
#    archives are intact zips (CRC-tested by Info-ZIP, which also decodes
#    Deflate64/Zip64) holding the expected MODFLOW 6 files.
grep -q "<accconst>None\." "$DL/DesMoinesMODFLOW2024.xml" || { echo "FATAL: accconst changed" >&2; exit 1; }
grep -q "<useconst>None\." "$DL/DesMoinesMODFLOW2024.xml" || { echo "FATAL: useconst changed" >&2; exit 1; }
grep -q "output_dmww_tr6.hds" "$DL/readme.txt" || { echo "FATAL: readme does not list the head file" >&2; exit 1; }
for z in model.zip output.zip; do
  echo "[$(date -Is)] unzip -tqq $z"
  unzip -tqq "$DL/$z" || { echo "FATAL: $z failed the zip integrity test" >&2; exit 1; }
done
unzip -Z1 "$DL/output.zip" > "$DL/output.zip.members.txt"
unzip -Z1 "$DL/model.zip" > "$DL/model.zip.members.txt"
# Observed layout (2026-12-16): members are output.tr_mf6_sim/output__dmww_tr6.hds
# and .cbb (double underscore; the readme spells them output_dmww_tr6.*).
if grep -qx "output.tr_mf6_sim/output__dmww_tr6.hds" "$DL/output.zip.members.txt" && grep -qx "output.tr_mf6_sim/output__dmww_tr6.cbb" "$DL/output.zip.members.txt"; then
  echo "output.zip holds output.tr_mf6_sim/output__dmww_tr6.hds and .cbb directly"
else
  echo "FATAL: output.zip lacks output.tr_mf6_sim/output__dmww_tr6.hds/.cbb" >&2
  exit 1
fi
if ! grep -qx "tr_mf6_sim/dmww_tr6.dis.grb" "$DL/model.zip.members.txt"; then
  echo "FATAL: model.zip has no dmww_tr6.dis.grb" >&2
  exit 1
fi
du -sb "$DL"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
