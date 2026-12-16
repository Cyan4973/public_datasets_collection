#!/usr/bin/env bash
# Fetch the pinned SDO/HMI SHARP `conf_disambig` segment files (hmi.sharp_720s,
# CCD-coordinate cutouts) for every HARP record listed in sources.tsv: the 62 quarterly epochs
# 00:00:00 TAI on 1 Jan/Apr/Jul/Oct, 2010-07-01 .. 2025-10-01 (61 of them have HARPs; none at the
# 2018-07-01 solar-minimum epoch).
#
# 1. sanity-check sources.tsv against its pinned sha256 / counts;
# 2. best-effort rights evidence (JSOC CC0 notice) and SHARP documentation;
# 3. one jsoc_info op=rs_list metadata query to resolve the *current* SUMS directory of each pinned
#    record (directories move when JSOC re-stages storage units; falls back to the directory
#    recorded at discovery time). Never issues export requests;
# 4. paced plain GETs of each segment file (http://jsoc.stanford.edu/SUMxx/... -> 302 -> jsoc1),
#    each checked for the pinned size and decoded (header regime, DATASUM, CHECKSUM, RICE_1,
#    dims, code set) by scripts/check_payload.py. Non-200, non-FITS, wrong-size or undecodable
#    responses are skipped and logged (offline SUMS units), never retried with an export request.
#    The run fails if more than 5% of the pinned files are missing at the end.
# The `bitmap` segment (also pinned in sources.tsv for provenance) is NOT fetched: it was dropped
# in the build phase because ~3% of its files carry codes (17, 18, 32) not documented in sharp.htm.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jsoc_hmi_sharp_patch_masks_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
JSOC="http://jsoc.stanford.edu"
SOURCES_SHA256="c7352a0acb11b42ff34c0f2521bca9df682672fa021f2530f10e223807eda300"
EXPECTED_RECORDS=565
EXPECTED_BYTES=20787840
EXPECTED_EPOCHS=61
PACE_SECONDS=0.2
UA="openzl-public-datasets-hmi-sharp-masks/1.0"

mkdir -p "$FITS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Inventory sanity.
if [[ "$(sha256sum "$SOURCES" | awk '{print $1}')" != "$SOURCES_SHA256" ]]; then
  echo "FATAL sources.tsv changed (sha256 mismatch); re-pin SOURCES_SHA256 deliberately" >&2
  exit 1
fi
SOURCES="$SOURCES" EXPECTED_RECORDS="$EXPECTED_RECORDS" EXPECTED_BYTES="$EXPECTED_BYTES" \
EXPECTED_EPOCHS="$EXPECTED_EPOCHS" python3 - <<'PY'
import csv, os, re
rows = list(csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t"))
keys = {(r["t_rec"], r["harpnum"]) for r in rows}
if len(rows) != int(os.environ["EXPECTED_RECORDS"]) or len(keys) != len(rows):
    raise SystemExit("pinned record count changed or duplicated")
if sum(int(r["conf_disambig_bytes"]) for r in rows) != int(os.environ["EXPECTED_BYTES"]):
    raise SystemExit("pinned aggregate size changed")
eps = {r["t_rec"] for r in rows}
if len(eps) != int(os.environ["EXPECTED_EPOCHS"]):
    raise SystemExit(f"pinned epochs {len(eps)}")
for r in rows:
    if not re.fullmatch(r"20\d\d\.(01|04|07|10)\.01_00:00:00_TAI", r["t_rec"]) or not r["harpnum"].isdigit():
        raise SystemExit(f"malformed pin {r}")
    if int(r["nx"]) < 1 or int(r["ny"]) < 1:
        raise SystemExit(f"bad dims {r}")
print(f"source_inventory=ok records={len(rows)} epochs={len(eps)} files={len(rows)}")
PY

# 2. Rights / documentation evidence (best effort, warn-only).
fetch_evidence() {
  local url="$1" out="$2" phrase="$3"
  if curl --fail --silent --show-error --location --retry 2 --retry-delay 3 \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"; then
    mv "$out.part" "$out"
    if grep -qi "$phrase" "$out"; then
      echo "evidence_ok url=$url phrase='$phrase' sha256=$(sha256sum "$out" | awk '{print $1}')"
    else
      echo "WARNING evidence fetched but the phrase '$phrase' was not found; review $out"
    fi
  else
    rm -f "$out.part"
    echo "WARNING evidence_unavailable url=$url"
  fi
}
fetch_evidence "$JSOC/JSOC_Data_Policy.html" "$DOWNLOAD_DIR/evidence/JSOC_Data_Policy.html" "CC0"
fetch_evidence "$JSOC/doc/data/hmi/sharp/sharp.htm" "$DOWNLOAD_DIR/evidence/sharp.htm" "conf_disambig"

# 3. Resolve current SUMS paths with one jsoc_info rs_list query (metadata only).
info_url="$(SOURCES="$SOURCES" python3 - <<'PY'
import csv, os, urllib.parse
eps = sorted({r["t_rec"] for r in csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t")})
q = {"ds": f"hmi.sharp_720s[][{','.join(eps)}]", "op": "rs_list",
     "key": "HARPNUM,T_REC,NPIX,QUALITY", "seg": "conf_disambig"}
print("http://jsoc.stanford.edu/cgi-bin/ajax/jsoc_info?" + urllib.parse.urlencode(q, safe=":,"))
PY
)"
info_json="$DOWNLOAD_DIR/jsoc_info_quarterly.json"
plan="$DOWNLOAD_DIR/download_plan.tsv"
if curl --fail --silent --show-error --retry 3 --retry-delay 10 --max-time 600 \
     --user-agent "$UA" --output "$info_json.part" "$info_url" \
   && python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("status")==0 and d.get("count",0)>0 else 1)' "$info_json.part"; then
  mv "$info_json.part" "$info_json"
  python3 "$RECIPE_DIR/scripts/resolve_plan.py" "$SOURCES" "$info_json" "$plan"
else
  rm -f "$info_json.part"
  echo "WARNING jsoc_info query failed; using the SUMS directories recorded at discovery time"
  python3 "$RECIPE_DIR/scripts/resolve_plan.py" "$SOURCES" - "$plan"
fi

# Liveness: one-byte range GET on the first planned file.
first_path="$(awk -F'\t' 'NR==1 {print $2}' "$plan")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$JSOC$first_path"
echo "liveness_ok path=$first_path"

# 4. Fetch and validate each segment file.
status="$DOWNLOAD_DIR/fetch_status.tsv"
printf 'filename\tstatus\tdetail\tsha256\n' > "$status.part"
ok=0; skipped=0; fetched=0; bytes=0
while IFS=$'\t' read -r name path size seg nx ny source; do
  target="$FITS_DIR/$name"
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" == "$size" ]] && res="$(python3 "$CHECK" "$target" "$seg" "$nx" "$ny" </dev/null)"; then
      printf '%s\tok\tcached\t%s\n' "$name" "${res%% *}" >> "$status.part"
      ok=$((ok + 1)); bytes=$((bytes + size))
      continue
    fi
    echo "stale_or_invalid_cache file=$name; refetching"
    rm -f "$target"
  fi
  rm -f "$target.part"
  http_code="$(curl --silent --show-error --location --retry 3 --retry-delay 5 \
      --max-time 300 --max-filesize 50000000 --user-agent "$UA" \
      --write-out '%{http_code}' --output "$target.part" "$JSOC$path" </dev/null || true)"
  sleep "$PACE_SECONDS"
  if [[ "$http_code" != "200" ]]; then
    echo "skip file=$name http=$http_code path=$path source=$source"
    printf '%s\tskip\thttp_%s\t\n' "$name" "$http_code" >> "$status.part"
    rm -f "$target.part"; skipped=$((skipped + 1)); continue
  fi
  actual="$(stat -c %s "$target.part")"
  if [[ "$actual" != "$size" ]]; then
    echo "skip file=$name size=$actual pinned=$size path=$path"
    printf '%s\tskip\tsize_%s_pinned_%s\t\n' "$name" "$actual" "$size" >> "$status.part"
    rm -f "$target.part"; skipped=$((skipped + 1)); continue
  fi
  if ! res="$(python3 "$CHECK" "$target.part" "$seg" "$nx" "$ny" </dev/null 2>&1)"; then
    echo "skip file=$name invalid_payload: $res"
    printf '%s\tskip\tinvalid_payload\t\n' "$name" >> "$status.part"
    rm -f "$target.part"; skipped=$((skipped + 1)); continue
  fi
  mv "$target.part" "$target"
  printf '%s\tok\tfetched_%s\t%s\n' "$name" "$source" "${res%% *}" >> "$status.part"
  ok=$((ok + 1)); fetched=$((fetched + 1)); bytes=$((bytes + size))
  if (( fetched % 100 == 0 )); then echo "progress fetched=$fetched ok=$ok skipped=$skipped"; fi
done < "$plan"
mv "$status.part" "$status"

# Drop FITS files in this recipe's own download directory that are no longer planned.
while IFS= read -r stale; do
  echo "removing_unplanned file=$(basename "$stale")"
  rm -f "$stale"
done < <(PLAN="$plan" FITS_DIR="$FITS_DIR" python3 - <<'PY'
import os
from pathlib import Path
planned = {line.split("\t", 1)[0] for line in open(os.environ["PLAN"]) if line.strip()}
for p in sorted(Path(os.environ["FITS_DIR"]).iterdir()):
    if p.name not in planned:
        print(p)
PY
)

total=$EXPECTED_RECORDS
echo "[$(date -Is)] summary files_ok=$ok skipped=$skipped of $total fetched_now=$fetched bytes_ok=$bytes (pinned $EXPECTED_BYTES)"
if (( skipped * 20 > total )); then
  echo "FATAL more than 5% of the pinned segment files are unavailable ($skipped of $total); see $status" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
