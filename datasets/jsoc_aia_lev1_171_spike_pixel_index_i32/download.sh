#!/usr/bin/env bash
# Fetch the pinned SDO/AIA level-1 171 A `spikes` segment files (JSOC series aia.lev1_euv_12s)
# listed in sources.tsv: one record per 2-day grid slot (00:00 UTC every 2nd day from 2010-05-01
# to 2026-11-30) that passed the author-time selection rule (QUALITY 0, full ~2 s exposure,
# LVL_NUM 1, dims == NSPIKES x 3).
#
# 1. sanity-check sources.tsv against its pinned sha256 / counts;
# 2. best-effort rights evidence (JSOC CC0 notice) and the spikes-row documentation page;
# 3. liveness: one-byte range GET (-L) on the first pinned file;
# 4. paced plain GETs (http://jsoc.stanford.edu/SUMxx/... -> 302 -> jsoc1) of every file, each
#    validated by scripts/check_payload.py (FITS signature, header regime, DATASUM, HDU CHECKSUM,
#    full Rice decode, decoded length == pinned NSPIKES, address range, despike run structure).
#    JSOC answers HTTP 200 with its HTML home page for a bad path, so the payload check, not the
#    HTTP code, decides. Files whose SUMS unit is being staged from tape answer 503 / time out:
#    they stay pending and are retried in later passes (up to 4, 5 min apart). A 404 or an invalid
#    payload triggers one single-record jsoc_info metadata query to re-resolve the record's current
#    SUMS directory (units move when re-staged; FSN and NSPIKES must still match the pin).
#    No export requests are ever issued.
# The run fails if more than 5% of the pinned records are missing at the end. Re-runs resume:
# valid cached files are kept. SHA-256 and size of every file go to downloads/<id>/fetch_status.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jsoc_aia_lev1_171_spike_pixel_index_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
JSOC="http://jsoc.stanford.edu"
SOURCES_SHA256="9dfcd4a92aea7ff9f009ad88814e1085785f96e30d01ea8cd01c255749521160"
EXPECTED_RECORDS=2941
EXPECTED_SPIKES=19063823
PACE_SECONDS=0.2
MAX_PASSES=4
PASS_SLEEP_SECONDS=300
DEADLINE_SECONDS="${DOWNLOAD_DEADLINE_SECONDS:-19800}"   # stop starting new fetches after 5.5 h
UA="openzl-public-datasets-aia-spikes/1.0"

mkdir -p "$FITS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
START_EPOCH=$(date +%s)

# 1. Inventory sanity.
if [[ "$(sha256sum "$SOURCES" | awk '{print $1}')" != "$SOURCES_SHA256" ]]; then
  echo "FATAL sources.tsv changed (sha256 mismatch); re-pin SOURCES_SHA256 deliberately" >&2
  exit 1
fi
SOURCES="$SOURCES" EXPECTED_RECORDS="$EXPECTED_RECORDS" EXPECTED_SPIKES="$EXPECTED_SPIKES" python3 - <<'PY'
import csv, os, re
rows = list(csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t"))
if len(rows) != int(os.environ["EXPECTED_RECORDS"]) or len({r["t_rec"] for r in rows}) != len(rows):
    raise SystemExit("pinned record count changed or duplicated")
if sum(int(r["nspikes"]) for r in rows) != int(os.environ["EXPECTED_SPIKES"]):
    raise SystemExit("pinned NSPIKES total changed")
for r in rows:
    if not re.fullmatch(r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ", r["t_rec"]) or not r["fsn"].isdigit():
        raise SystemExit(f"malformed pin {r}")
    if not re.fullmatch(r"/SUM\d+(/D\d+)+/S\d{5}", r["sums_dir_at_discovery"]) or int(r["nspikes"]) < 1:
        raise SystemExit(f"malformed pin {r}")
    if not 1.99 <= float(r["exptime"]) <= 2.01:
        raise SystemExit(f"pin outside the full-exposure rule {r}")
print(f"source_inventory=ok records={len(rows)} years={rows[0]['t_rec'][:4]}..{rows[-1]['t_rec'][:4]}")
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
fetch_evidence "https://vsolar.mssl.ucl.ac.uk/JSPWiki/Wiki.jsp?page=AIARespike" \
  "$DOWNLOAD_DIR/evidence/mssl_AIARespike.html" "original value"

# 3. Liveness: one-byte range GET on the first pinned file.
first_dir="$(awk -F'\t' 'NR==2 {print $6}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 120 --retry 3 --retry-delay 20 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$JSOC$first_dir/spikes.fits"
echo "liveness_ok path=$first_dir/spikes.fits"

# 4. Fetch and validate.
tag() { local t="${1//-/}"; echo "${t//:/}"; }

resolve_current() {   # t_rec fsn nspikes -> prints current SUMS file path or nothing
  local t="$1" fsn="$2" nsp="$3" js="$DOWNLOAD_DIR/resolve.json"
  if curl --globoff --fail --silent --show-error --retry 2 --retry-delay 10 --max-time 180 \
       --user-agent "$UA" --output "$js" \
       "$JSOC/cgi-bin/ajax/jsoc_info?ds=aia.lev1_euv_12s[$t][171]&op=rs_list&key=T_REC,FSN,NSPIKES&seg=spikes" </dev/null; then
    python3 - "$js" "$t" "$fsn" "$nsp" <<'PY' || true
import json, re, sys
d = json.load(open(sys.argv[1]))
if d.get("status") != 0 or d.get("count") != 1:
    sys.exit(1)
kw = {k["name"]: k["values"][0] for k in d["keywords"]}
path, dims = d["segments"][0]["values"][0], d["segments"][0]["dims"][0]
if kw["T_REC"] != sys.argv[2] or kw["FSN"] != sys.argv[3] or kw["NSPIKES"] != sys.argv[4] or dims != f"{sys.argv[4]}x3":
    sys.exit(1)
if re.fullmatch(r"/SUM\d+(/D\d+)+/S\d{5}/spikes\.fits", path):
    print(path)
PY
  fi
  rm -f "$js"
}

declare -A STATE DETAIL SHA SIZE URLPATH
# try_fetch t_rec path nspikes -> sets STATE[t] to ok | pending | invalid
try_fetch() {
  local t="$1" path="$2" nsp="$3" target="$FITS_DIR/aia171_$(tag "$1").fits" code res
  rm -f "$target.part"
  code="$(curl --silent --show-error --location --retry 2 --retry-delay 15 --max-time 120 \
      --max-filesize 20000000 --user-agent "$UA" --write-out '%{http_code}' \
      --output "$target.part" "$JSOC$path" </dev/null || true)"
  sleep "$PACE_SECONDS"
  if [[ "$code" == "200" ]] && res="$(python3 "$CHECK" "$target.part" "$nsp" </dev/null 2>&1)"; then
    mv "$target.part" "$target"
    read -r SHA["$t"] SIZE["$t"] _ <<< "$res"
    STATE["$t"]=ok; DETAIL["$t"]="fetched"; URLPATH["$t"]="$path"
    return
  fi
  rm -f "$target.part"
  URLPATH["$t"]="$path"
  if [[ "$code" == "200" || "$code" == "404" ]]; then
    STATE["$t"]=invalid; DETAIL["$t"]="http_${code}_${res:-}"
  else
    STATE["$t"]=pending; DETAIL["$t"]="http_${code}"
  fi
}

mapfile -t PINS < <(awk -F'\t' 'NR>1 {print $1"\t"$3"\t"$5"\t"$6}' "$SOURCES")
pending=()
for line in "${PINS[@]}"; do
  IFS=$'\t' read -r t fsn nsp dir <<< "$line"
  target="$FITS_DIR/aia171_$(tag "$t").fits"
  if [[ -s "$target" ]] && res="$(python3 "$CHECK" "$target" "$nsp" </dev/null 2>/dev/null)"; then
    read -r SHA["$t"] SIZE["$t"] _ <<< "$res"
    STATE["$t"]=ok; DETAIL["$t"]="cached"; URLPATH["$t"]="$dir/spikes.fits"
    continue
  fi
  rm -f "$target"
  STATE["$t"]=pending; DETAIL["$t"]="not_tried"; URLPATH["$t"]="$dir/spikes.fits"
  pending+=("$line")
done
echo "cached_ok=$(( ${#PINS[@]} - ${#pending[@]} )) to_fetch=${#pending[@]}"

deadline_hit=0
for (( pass = 1; pass <= MAX_PASSES && ${#pending[@]} > 0; pass++ )); do
  if (( pass > 1 )); then
    echo "[$(date -Is)] pass $pass: ${#pending[@]} pending; sleeping ${PASS_SLEEP_SECONDS}s for tape staging"
    sleep "$PASS_SLEEP_SECONDS"
  fi
  next=(); done_now=0
  for line in "${pending[@]}"; do
    IFS=$'\t' read -r t fsn nsp dir <<< "$line"
    if (( $(date +%s) - START_EPOCH > DEADLINE_SECONDS )); then
      deadline_hit=1; next+=("$line"); continue
    fi
    try_fetch "$t" "${URLPATH[$t]}" "$nsp"
    if [[ "${STATE[$t]}" == "invalid" ]]; then
      cur="$(resolve_current "$t" "$fsn" "$nsp")"
      if [[ -n "$cur" && "$cur" != "${URLPATH[$t]}" ]]; then
        echo "re-resolved t_rec=$t ${URLPATH[$t]} -> $cur"
        try_fetch "$t" "$cur" "$nsp"
      fi
      [[ "${STATE[$t]}" == "invalid" ]] && STATE["$t"]=pending
    fi
    if [[ "${STATE[$t]}" == "ok" ]]; then
      done_now=$((done_now + 1))
    else
      echo "pending t_rec=$t detail=${DETAIL[$t]} path=${URLPATH[$t]}"
      next+=("$line")
    fi
    if (( done_now > 0 && done_now % 200 == 0 )); then echo "[$(date -Is)] pass $pass fetched=$done_now"; fi
  done
  pending=("${next[@]+"${next[@]}"}")
  echo "[$(date -Is)] pass $pass done fetched=$done_now still_pending=${#pending[@]}"
  (( deadline_hit )) && { echo "WARNING soft deadline reached; stopping passes"; break; }
done

status="$DOWNLOAD_DIR/fetch_status.tsv"
{
  printf 't_rec\tfilename\tstatus\tdetail\tsize_bytes\tsha256\turl_path\n'
  for line in "${PINS[@]}"; do
    IFS=$'\t' read -r t fsn nsp dir <<< "$line"
    st="${STATE[$t]}"; [[ "$st" == "ok" ]] || st="skip"
    printf '%s\taia171_%s.fits\t%s\t%s\t%s\t%s\t%s\n' "$t" "$(tag "$t")" "$st" "${DETAIL[$t]}" \
      "${SIZE[$t]:-}" "${SHA[$t]:-}" "${URLPATH[$t]}"
  done
} > "$status.part"
mv "$status.part" "$status"

# Drop FITS files in this recipe's own download directory that are not pinned.
SOURCES="$SOURCES" FITS_DIR="$FITS_DIR" python3 - <<'PY'
import csv, os
from pathlib import Path
want = {"aia171_" + r["t_rec"].replace("-", "").replace(":", "") + ".fits"
        for r in csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t")}
for p in sorted(Path(os.environ["FITS_DIR"]).iterdir()):
    if p.name not in want:
        print(f"removing_unpinned file={p.name}")
        p.unlink()
PY

ok=$(awk -F'\t' 'NR>1 && $3=="ok"' "$status" | wc -l)
skipped=$(( ${#PINS[@]} - ok ))
bytes=$(awk -F'\t' 'NR>1 && $3=="ok" {s+=$5} END {print s+0}' "$status")
echo "[$(date -Is)] summary files_ok=$ok skipped=$skipped of ${#PINS[@]} bytes_ok=$bytes"
if (( skipped * 20 > ${#PINS[@]} )); then
  echo "FATAL more than 5% of the pinned records are unavailable ($skipped of ${#PINS[@]}); re-run later to resume (see $status)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
