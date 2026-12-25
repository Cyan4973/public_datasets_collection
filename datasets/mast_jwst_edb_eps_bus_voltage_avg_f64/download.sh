#!/usr/bin/env bash
# Fetch one UTC day of the JWST EDB mnemonic SE_ZBUSVLT (Electrical Power
# Subsystem main bus voltage, average of the three bus-voltage readings, volts)
# from the public MAST JWST EDB API for each of the 159 nominal days in
# days.tsv (1st, 11th and 21st of every month, 2022-08-01 .. 2026-12-21). Each
# day is one whole CSV export (~5.48 MB, 84,375 rows at 1.024 s cadence).
#
# Every export is validated with scripts/edb_day.py: exact header, every row
# sqldataType == float, parsable time, time order, MJD consistent with theTime,
# finite values (malformed -> re-fetched once, then fatal). A semantically
# unusable day is replaced by the next calendar day, up to 10 days later
# (deterministic rule; replacements are logged in download_plan.tsv and
# rejected_days.tsv): fewer than 50,000 or more than 86,000 rows dated the
# requested day, fewer than 99% of spacings at 1.024 s (another sampling
# regime), fewer than 3 distinct values, one value over 80% of the day, any
# value outside 30..33 V, or any value off the averaged-ADC lattice
# v = k * 0.0024415552707065 V (|v - k*step| > 6e-11 V; the 10-decimal export
# rounds to 5e-11).
#
# When days.tsv carries pinned source_day / csv_bytes / csv_sha256 values
# (frozen after the first download), only the pinned day is fetched and its
# size and SHA-256 must match exactly: the EDB export may be regenerated
# upstream, and a changed payload must fail loudly.
#
# The EDB download endpoint ignores HTTP Range requests (a `-r 0-99` request
# returns HTTP 200 with the full body, probed 2026-12-24), so `curl -C -`
# cannot resume; an interrupted day is re-fetched whole into a .part file
# (stall-bounded with --speed-limit/--speed-time, no --max-time) and renamed
# only after it completes. Days are fetched serially with a short pause, since
# MAST throttles bursts.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="mast_jwst_edb_eps_bus_voltage_avg_f64"
MNEMONIC="SE_ZBUSVLT"
API="https://mast.stsci.edu/jwst/api/v0.1/Download/file"
INVOKE="https://mast.stsci.edu/api/v0/invoke"
POLICY_URL="https://archive.stsci.edu/publishing/data-use"
DAYS="${SCRIPT_DIR}/days.tsv"
HELPER="${SCRIPT_DIR}/scripts/edb_day.py"
DL="${DATA_DIR}/downloads/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
MAX_SHIFT=10
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${DL}/days" "${DL}/evidence" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=${DATASET_ID}"

python3 -I "${SCRIPT_DIR}/scripts/selftest.py"

day_url() {
  local compact="${1//-/}"
  printf '%s?uri=mast:jwstedb/%s-%sT000000-%sT235959.csv' "${API}" "${MNEMONIC}" "${compact}" "${compact}"
}

# Liveness: a one-minute window (the endpoint ignores Range, so no 1-byte GET).
probe_body="$(curl -fsS -L --connect-timeout 30 --max-time 120 \
  "${API}?uri=mast:jwstedb/${MNEMONIC}-20230615T120000-20230615T120100.csv")"
probe="${probe_body%%$'\n'*}"
probe="${probe%$'\r'}"
if [ "${probe}" != "theTime,MJD,euvalue,sqldataType" ]; then
  echo "FATAL: EDB liveness probe returned header '${probe}'" >&2
  exit 1
fi
echo "EDB API reachable"

# Evidence (small): mnemonic dictionary record and MAST data-use policy.
# A transport failure only warns; a reachable but changed record is fatal.
if curl -fsS -L --connect-timeout 30 --max-time 120 -o "${DL}/evidence/dictionary.json.part" "${INVOKE}" \
     --data-urlencode "request={\"service\":\"Mast.JwstEdb.Dictionary\",\"params\":{\"mnemonic\":\"${MNEMONIC}\"},\"format\":\"json\"}"; then
  mv "${DL}/evidence/dictionary.json.part" "${DL}/evidence/dictionary.json"
  python3 -I - "${DL}/evidence/dictionary.json" <<'PY'
import json, sys
rec = json.load(open(sys.argv[1]))["data"]
assert len(rec) == 1, rec
rec = rec[0]
want = {"subsystem": "EPS", "tlmMnemonic": "SE_ZBUSVLT", "sqlDataType": "float",
        "unit": "V", "description": "Bus Voltage (average of 1; 2; 3)"}
for k, v in want.items():
    if rec.get(k) != v:
        sys.exit(f"FATAL: dictionary field {k}={rec.get(k)!r}, expected {v!r}")
print("dictionary record OK:", rec["description"], "/", rec["sqlDataType"])
PY
else
  rm -f "${DL}/evidence/dictionary.json.part"
  echo "WARNING: dictionary record not reachable; continuing" >&2
fi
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

# fetch_day DAY OUT: whole-body transfer into OUT.part, then rename.
fetch_day() {
  local day="$1" out="$2" part="$2.part" attempt
  for attempt in 1 2 3 4 5; do
    rm -f "${part}"
    if curl -fL --retry 10 --retry-delay 5 --retry-connrefused --connect-timeout 30 \
         --speed-limit 1024 --speed-time 120 -sS -o "${part}" "$(day_url "${day}")"; then
      mv "${part}" "${out}"
      sleep 2
      return 0
    fi
    echo "curl attempt ${attempt} for ${day} failed; retrying in 30 s" >&2
    sleep 30
  done
  rm -f "${part}"
  echo "FATAL: could not fetch ${day} after 5 attempts" >&2
  return 1
}

PLAN="${DL}/download_plan.tsv"
REJ="${DL}/rejected_days.tsv"
printf 'nominal_day\tsource_day\trows_kept\tcsv_bytes\tcsv_sha256\n' > "${PLAN}.part"
printf 'nominal_day\tcandidate_day\treason\n' > "${REJ}.part"
n_days=0
n_replaced=0
total_bytes=0

while IFS=$'\t' read -r nominal pin_day pin_rows pin_bytes pin_sha <&3; do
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
    out="${DL}/days/${MNEMONIC}_${cand}.csv"
    marker="${out%.csv}.rejected"
    if [ "${pin_day}" = "-" ] && [ -f "${marker}" ]; then
      printf '%s\t%s\t%s\n' "${nominal}" "${cand}" "$(cat "${marker}")" >> "${REJ}.part"
      continue
    fi
    malformed_retry=0
    while :; do
      [ -f "${out}" ] || fetch_day "${cand}" "${out}"
      set +e
      info="$(python3 -I "${HELPER}" check "${out}" "${cand}" 2> "${DL}/check.err")"
      rc=$?
      set -e
      [ "${rc}" -eq 2 ] && [ "${malformed_retry}" -eq 0 ] && {
        echo "malformed export for ${cand}: $(cat "${DL}/check.err"); re-fetching once" >&2
        rm -f "${out}"; malformed_retry=1; continue; }
      break
    done
    if [ "${rc}" -eq 0 ]; then
      read -r rows bytes sha < <(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print(d["rows_kept"], d["csv_bytes"], d["csv_sha256"])' "${info}")
      if [ "${pin_day}" != "-" ]; then
        if [ "${bytes}" != "${pin_bytes}" ] || [ "${sha}" != "${pin_sha}" ] || [ "${rows}" != "${pin_rows}" ]; then
          echo "FATAL: ${cand} changed upstream: rows ${rows}/${pin_rows} bytes ${bytes}/${pin_bytes} sha256 ${sha}/${pin_sha}" >&2
          exit 1
        fi
      fi
      chosen="${cand}"
      printf '%s\t%s\t%s\t%s\t%s\n' "${nominal}" "${cand}" "${rows}" "${bytes}" "${sha}" >> "${PLAN}.part"
      total_bytes=$((total_bytes + bytes))
      break
    elif [ "${rc}" -eq 3 ]; then
      reason="$(tr '\t\n' '  ' < "${DL}/check.err")"
      if [ "${pin_day}" != "-" ]; then
        echo "FATAL: pinned day ${cand} is now unusable: ${reason}" >&2
        exit 1
      fi
      echo "replacing ${cand} (nominal ${nominal}): ${reason}"
      printf '%s\n' "${reason}" > "${marker}"
      rm -f "${out}"
      printf '%s\t%s\t%s\n' "${nominal}" "${cand}" "${reason}" >> "${REJ}.part"
    else
      echo "FATAL: ${cand}: $(cat "${DL}/check.err")" >&2
      exit 1
    fi
  done
  if [ -z "${chosen}" ]; then
    echo "FATAL: no usable day within ${MAX_SHIFT} days after ${nominal}" >&2
    exit 1
  fi
  [ "${chosen}" != "${nominal}" ] && n_replaced=$((n_replaced + 1))
  n_days=$((n_days + 1))
  echo "[$(date -u -Is)] ${nominal} -> ${chosen} ok (${n_days} days, ${total_bytes} bytes)"
done 3< "${DAYS}"

rm -f "${DL}/check.err"
mv "${PLAN}.part" "${PLAN}"
mv "${REJ}.part" "${REJ}"
# Drop stale day files not in the plan (e.g. from an earlier schedule).
python3 -I - "${PLAN}" "${DL}/days" "${MNEMONIC}" <<'PY'
import csv, os, sys
keep = {f"{sys.argv[3]}_{r['source_day']}.csv" for r in csv.DictReader(open(sys.argv[1]), delimiter="\t")}
for name in os.listdir(sys.argv[2]):
    if name.endswith(".csv") and name not in keep:
        os.remove(os.path.join(sys.argv[2], name))
        print("removed stale", name)
PY
echo "[$(date -u -Is)] download complete: ${n_days} days (${n_replaced} replaced), ${total_bytes} CSV bytes"
