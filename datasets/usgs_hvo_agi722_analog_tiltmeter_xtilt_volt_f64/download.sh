#!/usr/bin/env bash
# Fetch the pinned USGS HVO tiltmeter files (AGI 722 analog stations only) from
# ScienceBase: 21 yearly/half-year release zips (2020-2025H1), 37 monthly
# station-month zips (POC, KAE, IKI; July 2025 - Sept 2026), the 3 monthly-item
# station readmes and 9 FGDC metadata XMLs (license evidence).
# The inventory lives in scripts/resources.tsv (item id, file name, size, MD5,
# SHA-256 where known, URL). The live item JSON of each release is fetched too
# and checked for the CC0 rights statement (or, for the 2020 item, which has
# no rights field, the FGDC useconst 'None.').
#
# ScienceBase ignores HTTP Range (always 200 + full body), so curl -C - cannot
# resume; each file (<= 9.5 MB) is fetched whole into a .part, size + MD5
# (+ SHA-256 if pinned) checked, semantically validated, then renamed. A valid
# final file is never re-fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_hvo_agi722_analog_tiltmeter_xtilt_volt_f64"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets-usgs-hvo-tilt/1.0"
RES="$RECIPE_DIR/scripts/resources.tsv"
TOOL="$RECIPE_DIR/scripts/hvo_tilt.py"

# 1. Live item JSON per release item (bytes not pinned: lastUpdated drifts).
mkdir -p "$DL_DIR/item_json"
for item in $(awk -F'\t' 'NR>1{print $3}' "$RES" | sort -u); do
  curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" -o "$DL_DIR/item_json/$item.json.part" \
    "https://www.sciencebase.gov/catalog/item/${item}?format=json"
  python3 -I - "$DL_DIR/item_json/$item.json.part" "$item" "$RES" <<'EOF'
import json, sys
path, item, res = sys.argv[1], sys.argv[2], sys.argv[3]
d = json.load(open(path))
if d.get("id") != item:
    raise SystemExit(f"ERROR: item JSON id {d.get('id')} != {item}")
title = d.get("title", "")
if "Tiltmeter data" not in title:
    raise SystemExit(f"ERROR: unexpected item title {title!r}")
rights = d.get("rights") or ""
if rights and "CC0" not in rights and "Creative Commons Zero" not in rights:
    raise SystemExit(f"ERROR: item {item} rights changed: {rights!r}")
files = {f.get("name"): f for f in d.get("files", [])}
missing = []
with open(res) as fh:
    header = fh.readline().rstrip("\n").split("\t")
    for line in fh:
        row = dict(zip(header, line.rstrip("\n").split("\t")))
        if row["item_id"] != item:
            continue
        f = files.get(row["file_name"])
        if f is None or f.get("size") != int(row["size_bytes"]) or (f.get("checksum") or {}).get("value") != row["md5"]:
            missing.append(row["file_name"])
if missing:
    # Pinned URLs are content-addressed; the byte checks below stay authoritative.
    print(f"WARNING: item {item} no longer lists pinned {missing}")
print(f"item ok {item}: rights={rights[:60]!r} title={title[:70]!r}")
EOF
  mv "$DL_DIR/item_json/$item.json.part" "$DL_DIR/item_json/$item.json"
done

check_sums() {  # path size md5 sha256
  local path="$1" size="$2" md5="$3" sha="$4"
  [[ -f "$path" && "$(stat -c %s "$path")" == "$size" ]] || return 1
  printf '%s  %s\n' "$md5" "$path" | md5sum --check --status || return 1
  if [[ "$sha" != "-" && -n "$sha" ]]; then
    printf '%s  %s\n' "$sha" "$path" | sha256sum --check --status || return 1
  fi
  return 0
}

# 2. Pinned files.
n=0; fetched=0; bytes=0
while IFS=$'\t' read -r tag kind item fname size md5 sha url; do
  [[ "$tag" == "release_tag" ]] && continue
  n=$((n + 1))
  target="$DL_DIR/${tag}__${fname}"
  if check_sums "$target" "$size" "$md5" "$sha"; then
    echo "cache_hit ${tag}__${fname} bytes=$size"
  else
    rm -f "$target.part"
    echo "fetch ${tag}__${fname} bytes=$size"
    # No -C - (server ignores Range) and no --max-time (stall-based abort only).
    curl -fL --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -o "$target.part" "$url"
    if ! check_sums "$target.part" "$size" "$md5" "$sha"; then
      echo "ERROR: size/checksum mismatch ${tag}__${fname} (got $(stat -c %s "$target.part") bytes, pinned $size)" >&2
      exit 1
    fi
    python3 -I "$TOOL" check-file --kind "$kind" --path "$target.part"
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  fi
  bytes=$((bytes + size))
done < "$RES"

# 3. Re-validate every cached file semantically too (cheap).
while IFS=$'\t' read -r tag kind item fname size md5 sha url; do
  [[ "$tag" == "release_tag" ]] && continue
  python3 -I "$TOOL" check-file --kind "$kind" --path "$DL_DIR/${tag}__${fname}" >/dev/null
done < "$RES"

# SHA-256 of every pinned file in resources.tsv order (ScienceBase publishes
# only MD5; this table fills the resources.tsv sha256 column).
while IFS=$'\t' read -r tag kind item fname size md5 sha url; do
  [[ "$tag" == "release_tag" ]] && continue
  printf '%s\t%s\t%s\n' "$tag" "$fname" "$(sha256sum -- "$DL_DIR/${tag}__${fname}" | cut -d' ' -f1)"
done < "$RES" > "$LOG_DIR/resources.sha256.tsv"
echo "sha256 table: $LOG_DIR/resources.sha256.tsv ($(wc -l < "$LOG_DIR/resources.sha256.tsv") files)"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n fetched=$fetched pinned_bytes=$bytes"
