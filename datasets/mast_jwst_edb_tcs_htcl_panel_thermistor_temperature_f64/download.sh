#!/usr/bin/env bash
# Fetch one UTC day of each of the seven heater-cycled A-side JWST TCS
# heater-control-loop (HTCL) instrument-panel thermistor mnemonics
# (ST_ZTC1FGSIA ST_ZTC1MIRIA ST_ZTC2FGSIA ST_ZTC2MIRIA ST_ZTC2NRCDA
# ST_ZTC3FGSIA ST_ZTC3NRCDA) from the public MAST JWST EDB API, for each of the
# 159 nominal days in days.tsv (1st, 11th and 21st of every month,
# 2022-08-01 .. 2026-12-21): 1,113 mnemonic-days, each one whole CSV export
# (~174 KB, ~2,637 rows at 32.768 s cadence), ~194 MB in total.
#
# Every export is validated with scripts/edb_day.py: exact header, every row
# sqldataType == float, parsable time, time order, MJD consistent with theTime,
# finite values (malformed -> re-fetched once, then fatal). A semantically
# unusable mnemonic-day is replaced by the same mnemonic on the next calendar
# day, up to 10 days later (deterministic rule; replacements are logged in
# download_plan.tsv and rejected_days.tsv): fewer than 2,000 or more than 2,700
# rows dated the requested day, fewer than 99% of spacings at 32.768 s, fewer
# than 8 distinct values or one value on >= 80% of rows (heater idle /
# fill-like), any value outside 270..295 K or with more than 10 decimals, or
# adjacent levels not a whole number of calibration-lattice steps apart.
#
# The B-side redundant twins (ST_ZTC*B) and the three passive A-side panels
# (ST_ZTC1NRCDA, ST_ZTC1NRSPA, ST_ZTC2NRSPA: 3-6 levels per day, 30-76% mode
# share in every probe) are excluded as groups and never fetched.
#
# When days.tsv carries pinned source_day / rows_kept / csv_bytes / csv_sha256
# values (frozen after the first download), only the pinned day is fetched and
# its size and SHA-256 must match exactly: the EDB export may be regenerated
# upstream, and a changed payload must fail loudly.
#
# The EDB download endpoint ignores HTTP Range requests (a ranged GET returns
# HTTP 200 with the full body), so `curl -C -` cannot resume; an interrupted
# day is re-fetched whole into a .part file (stall-bounded with
# --speed-limit/--speed-time, no --max-time) and renamed only after it
# completes. Completed day files are kept, so a re-run resumes at the first
# missing day. Requests are serial with a short pause, since MAST throttles
# bursts.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="mast_jwst_edb_tcs_htcl_panel_thermistor_temperature_f64"
API="https://mast.stsci.edu/jwst/api/v0.1/Download/file"
INVOKE="https://mast.stsci.edu/api/v0/invoke"
POLICY_URL="https://archive.stsci.edu/publishing/data-use"
DAYS="${SCRIPT_DIR}/days.tsv"
HELPER="${SCRIPT_DIR}/scripts/edb_day.py"
DL="${DATA_DIR}/downloads/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
MAX_SHIFT=10
PAUSE_S=1
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${DL}/days" "${DL}/evidence" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=${DATASET_ID}"

python3 -I "${SCRIPT_DIR}/scripts/selftest.py"

day_url() {
  local mn="$1" compact="${2//-/}"
  printf '%s?uri=mast:jwstedb/%s-%sT000000-%sT235959.csv' "${API}" "${mn}" "${compact}" "${compact}"
}

# Liveness: a one-minute window (the endpoint ignores Range, so no 1-byte GET).
probe_body="$(curl -fsS -L --connect-timeout 30 --max-time 120 \
  "${API}?uri=mast:jwstedb/ST_ZTC1MIRIA-20250615T120000-20250615T120100.csv")"
probe="${probe_body%%$'\n'*}"
probe="${probe%$'\r'}"
if [ "${probe}" != "theTime,MJD,euvalue,sqldataType" ]; then
  echo "FATAL: EDB liveness probe returned header '${probe}'" >&2
  exit 1
fi
echo "EDB API reachable"

# Evidence (small): the dictionary records of the seven mnemonics, and the
# MAST data-use policy. A transport failure only warns; a reachable but
# changed record is fatal.
for mn in ST_ZTC1FGSIA ST_ZTC1MIRIA ST_ZTC2FGSIA ST_ZTC2MIRIA ST_ZTC2NRCDA ST_ZTC3FGSIA ST_ZTC3NRCDA; do
  out="${DL}/evidence/dictionary_${mn}.json"
  if curl -fsS -L --connect-timeout 30 --max-time 120 -o "${out}.part" "${INVOKE}" \
       --data-urlencode "request={\"service\":\"Mast.JwstEdb.Dictionary\",\"params\":{\"mnemonic\":\"${mn}\"},\"format\":\"json\"}"; then
    mv "${out}.part" "${out}"
    python3 -I - "${out}" "${mn}" <<'PY'
import json, sys
want_desc = {
    "ST_ZTC1FGSIA": (61285, "HTCL17 Thermistor #1 - FGS/IRSU Panel Temperature A"),
    "ST_ZTC1MIRIA": (61287, "HTCL14 Thermistor #1 - MIRI/DITCE Panel Temperature A"),
    "ST_ZTC2FGSIA": (61293, "HTCL23 Thermistor #2 - FGS/IRSU Panel Temperature A"),
    "ST_ZTC2MIRIA": (61295, "HTCL22 Thermistor #2 - MIRI/DITCE Panel Temperature A"),
    "ST_ZTC2NRCDA": (61297, "HTCL20 Thermistor #2 - NIRCam Panel Temperature A"),
    "ST_ZTC3FGSIA": (61301, "HTCL19 Thermistor #3 - FGS/IRSU Panel Temperature A"),
    "ST_ZTC3NRCDA": (61303, "HTCL18 Thermistor #3 - NIRCam Panel Temperature A"),
}
mn = sys.argv[2]
rec = json.load(open(sys.argv[1]))["data"]
assert len(rec) == 1, rec
rec = rec[0]
tid, desc = want_desc[mn]
want = {"subsystem": "TCS", "tlmMnemonic": mn, "sqlDataType": "float", "description": desc}
for k, v in want.items():
    if rec.get(k) != v:
        sys.exit(f"FATAL: {mn} dictionary field {k}={rec.get(k)!r}, expected {v!r}")
if int(rec.get("tlmIdentifier", -1)) != tid:
    sys.exit(f"FATAL: {mn} tlmIdentifier {rec.get('tlmIdentifier')!r}, expected {tid}")
print(f"dictionary record OK: {mn} / {rec['description']} / {rec['sqlDataType']} / unit {rec.get('unit')!r}")
PY
  else
    rm -f "${out}.part"
    echo "WARNING: dictionary record for ${mn} not reachable; continuing" >&2
  fi
done
if curl -fsS -L --connect-timeout 30 --max-time 120 -o "${DL}/evidence/mast_data_use.html.part" "${POLICY_URL}"; then
  mv "${DL}/evidence/mast_data_use.html.part" "${DL}/evidence/mast_data_use.html"
  python3 -I - "${DL}/evidence/mast_data_use.html" <<'PY'
import html, re, sys
t = open(sys.argv[1], encoding="utf-8", errors="replace").read()
t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
if "Most data hosted at MAST are in the public domain" not in t:
    sys.exit("FATAL: MAST data-use page no longer states the public-domain policy")
print("MAST data-use policy OK (public-domain sentence present)")
PY
else
  rm -f "${DL}/evidence/mast_data_use.html.part"
  echo "WARNING: MAST data-use page not reachable; continuing" >&2
fi

# fetch_day MNEMONIC DAY OUT: whole-body transfer into OUT.part, then rename.
fetch_day() {
  local mn="$1" day="$2" out="$3" part="$3.part" attempt
  for attempt in 1 2 3 4 5; do
    rm -f "${part}"
    if curl -fL --retry 10 --retry-delay 5 --retry-connrefused --connect-timeout 30 \
         --speed-limit 1024 --speed-time 120 -sS -o "${part}" "$(day_url "${mn}" "${day}")"; then
      mv "${part}" "${out}"
      sleep "${PAUSE_S}"
      return 0
    fi
    echo "curl attempt ${attempt} for ${mn} ${day} failed; retrying in 30 s" >&2
    sleep 30
  done
  rm -f "${part}"
  echo "FATAL: could not fetch ${mn} ${day} after 5 attempts" >&2
  return 1
}

PLAN="${DL}/download_plan.tsv"
REJ="${DL}/rejected_days.tsv"
printf 'nominal_day\tmnemonic\tsource_day\trows_kept\tcsv_bytes\tcsv_sha256\n' > "${PLAN}.part"
printf 'nominal_day\tmnemonic\tcandidate_day\treason\n' > "${REJ}.part"
n_days=0
n_replaced=0
total_bytes=0

while IFS=$'\t' read -r nominal mn pin_day pin_rows pin_bytes pin_sha <&3; do
  [ "${nominal}" = "nominal_day" ] && continue
  if [ "${pin_day}" != "-" ]; then
    candidates=("${pin_day}")
  else
    candidates=()
    for shift in $(seq 0 "${MAX_SHIFT}"); do
      candidates+=("$(date -u -d "${nominal} + ${shift} day" +%F)")
    done
  fi
  chosen=""
  for cand in "${candidates[@]}"; do
    out="${DL}/days/${mn}_${cand}.csv"
    marker="${out%.csv}.rejected"
    if [ "${pin_day}" = "-" ] && [ -f "${marker}" ]; then
      printf '%s\t%s\t%s\t%s\n' "${nominal}" "${mn}" "${cand}" "$(cat "${marker}")" >> "${REJ}.part"
      continue
    fi
    malformed_retry=0
    while :; do
      [ -f "${out}" ] || fetch_day "${mn}" "${cand}" "${out}"
      set +e
      info="$(python3 -I "${HELPER}" check "${out}" "${cand}" 2> "${DL}/check.err")"
      rc=$?
      set -e
      [ "${rc}" -eq 2 ] && [ "${malformed_retry}" -eq 0 ] && {
        echo "malformed export for ${mn} ${cand}: $(cat "${DL}/check.err"); re-fetching once" >&2
        rm -f "${out}"; malformed_retry=1; continue; }
      break
    done
    if [ "${rc}" -eq 0 ]; then
      read -r rows bytes sha < <(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print(d["rows_kept"], d["csv_bytes"], d["csv_sha256"])' "${info}")
      if [ "${pin_day}" != "-" ]; then
        if [ "${bytes}" != "${pin_bytes}" ] || [ "${sha}" != "${pin_sha}" ] || [ "${rows}" != "${pin_rows}" ]; then
          echo "FATAL: ${mn} ${cand} changed upstream: rows ${rows}/${pin_rows} bytes ${bytes}/${pin_bytes} sha256 ${sha}/${pin_sha}" >&2
          exit 1
        fi
      fi
      chosen="${cand}"
      printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${nominal}" "${mn}" "${cand}" "${rows}" "${bytes}" "${sha}" >> "${PLAN}.part"
      total_bytes=$((total_bytes + bytes))
      break
    elif [ "${rc}" -eq 3 ]; then
      reason="$(tr '\t\n' '  ' < "${DL}/check.err")"
      if [ "${pin_day}" != "-" ]; then
        echo "FATAL: pinned ${mn} ${cand} is now unusable: ${reason}" >&2
        exit 1
      fi
      echo "replacing ${mn} ${cand} (nominal ${nominal}): ${reason}"
      printf '%s\n' "${reason}" > "${marker}"
      rm -f "${out}"
      printf '%s\t%s\t%s\t%s\n' "${nominal}" "${mn}" "${cand}" "${reason}" >> "${REJ}.part"
    else
      echo "FATAL: ${mn} ${cand}: $(cat "${DL}/check.err")" >&2
      exit 1
    fi
  done
  if [ -z "${chosen}" ]; then
    echo "FATAL: no usable ${mn} day within ${MAX_SHIFT} days after ${nominal}" >&2
    exit 1
  fi
  [ "${chosen}" != "${nominal}" ] && n_replaced=$((n_replaced + 1))
  n_days=$((n_days + 1))
  if [ $((n_days % 7)) -eq 0 ]; then
    echo "[$(date -u -Is)] ${nominal} ok (${n_days} mnemonic-days, ${n_replaced} replaced, ${total_bytes} bytes)"
  fi
done 3< "${DAYS}"

rm -f "${DL}/check.err"
mv "${PLAN}.part" "${PLAN}"
mv "${REJ}.part" "${REJ}"
# Drop stale day files not in the plan (e.g. from an earlier schedule).
python3 -I - "${PLAN}" "${DL}/days" <<'PY'
import csv, os, sys
keep = {f"{r['mnemonic']}_{r['source_day']}.csv" for r in csv.DictReader(open(sys.argv[1]), delimiter="\t")}
for name in os.listdir(sys.argv[2]):
    if name.endswith(".csv") and name not in keep:
        os.remove(os.path.join(sys.argv[2], name))
        print("removed stale", name)
PY
echo "[$(date -u -Is)] download complete: ${n_days} mnemonic-days (${n_replaced} replaced), ${total_bytes} CSV bytes"
