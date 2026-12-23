#!/usr/bin/env bash
# Fetch the pinned SDO/HMI full-disk Milne-Eddington inversion segment file `src_continuum`
# (VFISV source-function continuum term S0, int32 codes at BSCALE 0.1; JSOC series hmi.ME_720s_fd10)
# for the 14 epochs listed in sources.tsv: 00:00:00 TAI on day 1 of every 9th month, 2017-01 ..
# 2026-10 (first day 1..7 of the month with QUALITY 0 and the pinned 'vfisvcombine' processing
# regime; day 2 was taken for 2017-01 and 2019-04, whose day-1 records have QUALITY != 0).
#
# 1. sanity-check sources.tsv against its pinned sha256 / counts / sizes / regime / epochs;
# 2. best-effort rights evidence (JSOC CC0 notice) and pipeline documentation;
# 3. one jsoc_info op=rs_list metadata query to resolve the *current* SUMS directory of each
#    pinned record (directories move when JSOC re-stages storage units) and to confirm QUALITY,
#    processing DATE, version keywords and INVNPRCS are unchanged (fatal otherwise: re-pin with
#    discover.sh). Falls back to the directory recorded at discovery time if the query fails.
#    Never exports;
# 4. resumable GETs of each file (http://jsoc.stanford.edu/SUMxx/... -> 302 -> jsoc1) into .part
#    files, then the pinned size and scripts/check_payload.py (header regime incl. BSCALE 0.1 /
#    BZERO 0 / BLANK INT_MIN, DATASUM and CHECKSUM equal to the pins and self-consistent, full
#    RICE_1 decode, BLANK corners, non-BLANK count within 1% of INVNPRCS, upper bytes in use).
#    All 14 files are required: any file that stays unavailable or invalid fails the run, and a
#    re-run resumes.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jsoc_hmi_me720s_fd10_src_continuum_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
JSOC="http://jsoc.stanford.edu"
SOURCES_SHA256="4667bba8f07db566231651b689504869172d2b802beeb536bca46feacf25d2a1"
EXPECTED_RECORDS=14
EXPECTED_BYTES=326407680
PACE_SECONDS=0.5
UA="openzl-public-datasets-hmi-me720s-src-continuum/1.0"

mkdir -p "$FITS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Inventory sanity.
if [[ "$(sha256sum "$SOURCES" | awk '{print $1}')" != "$SOURCES_SHA256" ]]; then
  echo "FATAL sources.tsv changed (sha256 mismatch); re-pin SOURCES_SHA256 deliberately" >&2
  exit 1
fi
SOURCES="$SOURCES" EXPECTED_RECORDS="$EXPECTED_RECORDS" EXPECTED_BYTES="$EXPECTED_BYTES" python3 - <<'PY'
import csv, os, re
rows = list(csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t"))
if len(rows) != int(os.environ["EXPECTED_RECORDS"]) or len({r["t_rec"] for r in rows}) != len(rows):
    raise SystemExit("pinned record count changed or duplicated")
if sum(int(r["src_continuum_bytes"]) for r in rows) != int(os.environ["EXPECTED_BYTES"]):
    raise SystemExit("pinned aggregate size changed")
regime = {(r["invcodev"], r["codever4"]) for r in rows}
if len(regime) != 1:
    raise SystemExit(f"pinned records span {len(regime)} processing regimes")
for r in rows:
    if not re.fullmatch(r"20\d\d\.\d\d\.0[1-7]_00:00:00_TAI", r["t_rec"]) or r["quality"] != "0x00000000":
        raise SystemExit(f"malformed pin {r}")
    if not (r["datasum"].isdigit() and len(r["checksum"]) == 16 and r["invnprcs"].isdigit()):
        raise SystemExit(f"malformed DATASUM/CHECKSUM/INVNPRCS pin {r}")
print(f"source_inventory=ok records={len(rows)} regime={sorted(regime)[0]}")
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
fetch_evidence "$JSOC/cgi-bin/ajax/jsoc_info?ds=hmi.ME_720s_fd10&op=series_struct" \
  "$DOWNLOAD_DIR/evidence/hmi.ME_720s_fd10_series_struct.json" "src_continuum"
fetch_evidence "https://arxiv.org/abs/1404.1881" "$DOWNLOAD_DIR/evidence/arxiv_1404.1881_abs.html" "Vector Magnetic Field Pipeline"
fetch_evidence "https://arxiv.org/abs/1403.3677" "$DOWNLOAD_DIR/evidence/arxiv_1403.3677_abs.html" "Spectral Line Inversion"

# 3. Resolve current SUMS paths with one jsoc_info rs_list query (metadata only).
info_url="$(SOURCES="$SOURCES" python3 - <<'PY'
import csv, os, urllib.parse
recs = [r["t_rec"] for r in csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t")]
q = {"ds": f"hmi.ME_720s_fd10[{','.join(recs)}]", "op": "rs_list",
     "key": "T_REC,QUALITY,DATE,INVCODEV,CODEVER4,CALVER64,INVNPRCS", "seg": "src_continuum"}
print("http://jsoc.stanford.edu/cgi-bin/ajax/jsoc_info?" + urllib.parse.urlencode(q, safe=":,"))
PY
)"
info_json="$DOWNLOAD_DIR/jsoc_info_records.json"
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

# 4. Fetch and validate each src_continuum file.
status="$DOWNLOAD_DIR/fetch_status.tsv"
printf 'filename\tstatus\tdetail\tsha256\n' > "$status.part"
ok=0; failed=0; fetched=0; bytes=0
while IFS=$'\t' read -r name path size datasum checksum crpix1 crpix2 cdelt1 rsun invnprcs t_rec source; do
  target="$FITS_DIR/$name"
  check_args=("$datasum" "$checksum" "$invnprcs")
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" == "$size" ]] && res="$(python3 "$CHECK" "$target" "${check_args[@]}" </dev/null)"; then
      printf '%s\tok\tcached\t%s\n' "$name" "${res%% *}" >> "$status.part"
      ok=$((ok + 1)); bytes=$((bytes + size))
      continue
    fi
    echo "stale_or_invalid_cache file=$name; refetching"
    rm -f "$target"
  fi
  # A .part larger than the pinned size cannot be resumed.
  if [[ -f "$target.part" ]] && (( $(stat -c %s "$target.part") > size )); then rm -f "$target.part"; fi
  if [[ -f "$target.part" ]] && (( $(stat -c %s "$target.part") == size )); then
    echo "resume_complete file=$name (validating the finished .part)"
  elif ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 --max-filesize 40000000 --user-agent "$UA" \
      --output "$target.part" "$JSOC$path" </dev/null; then
    echo "fail file=$name transfer_error path=$path source=$source (partial kept for resume)"
    printf '%s\tfail\ttransfer\t\n' "$name" >> "$status.part"
    failed=$((failed + 1)); sleep "$PACE_SECONDS"; continue
  fi
  sleep "$PACE_SECONDS"
  actual="$(stat -c %s "$target.part")"
  if [[ "$actual" != "$size" ]]; then
    echo "fail file=$name size=$actual pinned=$size path=$path"
    printf '%s\tfail\tsize_%s_pinned_%s\t\n' "$name" "$actual" "$size" >> "$status.part"
    rm -f "$target.part"; failed=$((failed + 1)); continue
  fi
  if ! res="$(python3 "$CHECK" "$target.part" "${check_args[@]}" </dev/null 2>&1)"; then
    echo "fail file=$name invalid_payload: $res"
    printf '%s\tfail\tinvalid_payload\t\n' "$name" >> "$status.part"
    rm -f "$target.part"; failed=$((failed + 1)); continue
  fi
  mv "$target.part" "$target"
  printf '%s\tok\tfetched_%s\t%s\n' "$name" "$source" "${res%% *}" >> "$status.part"
  echo "ok file=$name t_rec=$t_rec bytes=$size valid_pixels=${res##* }"
  ok=$((ok + 1)); fetched=$((fetched + 1)); bytes=$((bytes + size))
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
planned |= {n + ".part" for n in planned}
for p in sorted(Path(os.environ["FITS_DIR"]).iterdir()):
    if p.name not in planned:
        print(p)
PY
)

echo "[$(date -Is)] summary files_ok=$ok failed=$failed of $EXPECTED_RECORDS fetched_now=$fetched bytes_ok=$bytes (pinned $EXPECTED_BYTES)"
if (( failed > 0 )); then
  echo "FATAL $failed src_continuum files are unavailable or invalid; see $status (re-run to resume)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
