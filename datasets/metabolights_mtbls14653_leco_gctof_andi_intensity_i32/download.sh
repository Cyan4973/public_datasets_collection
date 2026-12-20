#!/usr/bin/env bash
# MetaboLights MTBLS14653: fetch the 48 pinned LECO Pegasus IV GC-TOFMS
# ANDI-MS exports (FILES/DERIVED_FILES/<run>.cdf; 12 experimental-sample runs
# from each of the 4 sample batches, pooled-QC injections excluded, see
# README.md and runs.tsv).
#
# Each file is fetched whole (the point records are ~95% of the file), resumable
# into <run>.cdf.part, and accepted only after: exact pinned size, pinned
# SHA-256 (which also matches upstream HASHES/data_sha256.json), and a strict
# ANDI-MS decode (scripts/andi_cdf.py validate): netCDF classic header,
# experiment_type 'Centroided Mass Spectrum', raw_data_intensity_format 'Long',
# raw_data_mass_format 'Short', test_ionization_mode 'Electron Impact', exactly
# two record variables mass_values (NC_SHORT, padded vsize 4) + intensity_values
# (NC_INT, vsize 4) with recsize = sum of vsizes, file size = record start +
# numrecs * recsize, sum(point_count) == numrecs, scan_index cumulative,
# increasing scan times, one file-wide pad pair (0x0000 or NC_FILL_SHORT 0x8001)
# after every mass short, nominal m/z
# strictly ascending within 85..500 in every scan, every intensity >= 1, and
# every scan's total_intensity == sum of its point intensities.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RECIPE_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "${DATA_DIR}" in /*) DATA_ROOT="${DATA_DIR}" ;; *) DATA_ROOT="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="metabolights_mtbls14653_leco_gctof_andi_intensity_i32"
STUDY="https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS14653"
DERIVED="${STUDY}/FILES/DERIVED_FILES"
ROOT="${DATA_ROOT}/downloads/${ID}"
CDF_DIR="${ROOT}/cdf"
VAL_DIR="${ROOT}/validated"
META_DIR="${ROOT}/metadata"
LOG_DIR="${DATA_ROOT}/logs/${ID}"
RUNS="${RECIPE_DIR}/runs.tsv"
HELPER="${RECIPE_DIR}/scripts/andi_cdf.py"
UA="openzl-public-datasets-collection/1.0"
EXPECTED_RUNS=48
EXPECTED_BYTES=1523201448

mkdir -p "${CDF_DIR}" "${VAL_DIR}" "${META_DIR}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=${ID}"

small_get() {  # url out maxbytes
  local i
  for i in 1 2 3 4 5; do
    rm -f "$2.part"
    if curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
         --max-filesize "$3" -A "${UA}" -o "$2.part" "$1"; then
      mv "$2.part" "$2"
      return 0
    fi
    echo "small_get attempt ${i} failed for $1"
    sleep $((i * 10))
  done
  echo "FATAL: could not fetch $1"
  return 1
}

# 0. Parser self-test on synthetic CDF-1/CDF-2 files.
python3 -I "${HELPER}" selftest

# 1. Pinned table sanity.
n_rows=$(($(wc -l < "${RUNS}") - 1))
pinned_bytes="$(awk -F'\t' 'NR > 1 { s += $3 } END { print s }' "${RUNS}")"
if [ "${n_rows}" != "${EXPECTED_RUNS}" ] || [ "${pinned_bytes}" != "${EXPECTED_BYTES}" ]; then
  echo "FATAL: runs.tsv has ${n_rows} rows / ${pinned_bytes} bytes"; exit 1
fi

# 2. Study metadata: license gate, sample types, assay mapping, upstream hashes.
small_get "${STUDY}/i_Investigation.txt" "${META_DIR}/i_Investigation.txt" 5000000
small_get "${STUDY}/s_MTBLS14653.txt" "${META_DIR}/s_MTBLS14653.txt" 20000000
small_get "${STUDY}/a_MTBLS14653_GC-MS___metabolite_profiling.txt" \
  "${META_DIR}/a_MTBLS14653_GC-MS___metabolite_profiling.txt" 20000000
small_get "${STUDY}/HASHES/data_sha256.json" "${META_DIR}/data_sha256.json" 20000000
python3 -I - "${META_DIR}" "${RUNS}" <<'PY'
import csv, json, os, sys
meta, runs_path = sys.argv[1], sys.argv[2]
def tsv(name):
    with open(os.path.join(meta, name), encoding="utf-8", newline="") as f:
        return list(csv.reader(f, delimiter="\t"))
inv = open(os.path.join(meta, "i_Investigation.txt"), encoding="utf-8").read().splitlines()
lic = [l.split("\t", 1)[1].strip().strip('"') for l in inv if l.startswith("Comment[License]\t")]
if lic != ["CC0 1.0 Universal"]:
    raise SystemExit(f"FATAL: expected 'Comment[License]\\tCC0 1.0 Universal', got {lic!r}")
ident = [l.split("\t", 1)[1].strip().strip('"') for l in inv if l.startswith("Study Identifier\t")]
if ident != ["MTBLS14653"]:
    raise SystemExit(f"FATAL: unexpected Study Identifier {ident!r}")
lines = open(runs_path, encoding="utf-8").read().splitlines()
head = lines[0].split("\t")
runs = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l]
s = tsv("s_MTBLS14653.txt")
sh = s[0]
i_name, i_type = sh.index("Sample Name"), sh.index("Characteristics[Sample type]")
stype = {r[i_name]: r[i_type] for r in s[1:] if len(r) > i_type}
a = tsv("a_MTBLS14653_GC-MS___metabolite_profiling.txt")
ah = a[0]
a_name = ah.index("Sample Name")
a_der = ah.index("Derived Spectral Data File")
a_ins = ah.index("Parameter Value[Chromatography Instrument]")
amap = {r[a_name]: r for r in a[1:] if len(r) > a_der}
hashes = json.load(open(os.path.join(meta, "data_sha256.json"), encoding="utf-8"))
for r in runs:
    n = r["run"]
    if stype.get(n) != "experimental sample":
        raise SystemExit(f"FATAL: {n} sample type {stype.get(n)!r} (pooled QC / unknown not allowed)")
    ar = amap.get(n)
    if ar is None or ar[a_der] != f"FILES/DERIVED_FILES/{n}.cdf" or ar[a_ins] != "Pegasus IV":
        raise SystemExit(f"FATAL: {n} assay row missing or not Pegasus IV / derived .cdf")
    up = hashes.get(f"FILES/DERIVED_FILES/{n}.cdf")
    if up != r["sha256"]:
        raise SystemExit(f"FATAL: {n} upstream sha256 {up!r} != pinned {r['sha256']}")
print(f"metadata ok: CC0 1.0 Universal; MTBLS14653; {len(runs)} pinned runs are experimental samples, "
      "Pegasus IV, and match upstream HASHES/data_sha256.json")
PY
sha256sum "${META_DIR}"/*

# 3. Liveness (one-byte range GET with -L).
first="$(awk -F'\t' 'NR == 2 { print $1 }' "${RUNS}")"
curl -fsSL --retry 10 --retry-all-errors --retry-delay 5 --max-time 60 -r 0-0 -A "${UA}" \
  -o /dev/null "${DERIVED}/${first}.cdf"
echo "liveness ok: ${first}.cdf"

# 4. Whole-file fetches; validated files are kept across re-runs.
fetched=0
cached=0
while IFS=$'\t' read -r -u 3 run _batch size sha _numrecs _scans _rest; do
  [ "${run}" = "run" ] && continue
  out="${CDF_DIR}/${run}.cdf"
  val="${VAL_DIR}/${run}.json"
  check_file() {  # path -> 0 if size, sha256 and strict decode pass
    local got
    got="$(stat -c %s "$1")"
    if [ "${got}" != "${size}" ]; then echo "${run}: size ${got} != ${size}"; return 1; fi
    got="$(sha256sum "$1" | cut -d' ' -f1)"
    if [ "${got}" != "${sha}" ]; then echo "${run}: sha256 ${got} != ${sha}"; return 1; fi
    python3 -I "${HELPER}" validate "$1" > "${val}.tmp" || { echo "${run}: ANDI-MS validation failed"; return 1; }
    mv "${val}.tmp" "${val}"
  }
  if [ -s "${out}" ] && [ -s "${val}" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if [ "$(stat -c %s "${out}")" = "${size}" ] && [ "$(sha256sum "${out}" | cut -d' ' -f1)" = "${sha}" ]; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached ${run} failed size/sha256; refetching"
    rm -f "${out}" "${val}"
  fi
  ok=0
  for attempt in 1 2 3 4 5 6; do
    if [ -f "${out}.part" ] && [ "$(stat -c %s "${out}.part")" -gt "${size}" ]; then
      rm -f "${out}.part"
    fi
    if { [ -f "${out}.part" ] && [ "$(stat -c %s "${out}.part")" = "${size}" ]; } || \
       curl -fL -sS -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
         --speed-limit 1024 --speed-time 120 -A "${UA}" -o "${out}.part" "${DERIVED}/${run}.cdf"; then
      if check_file "${out}.part"; then
        mv "${out}.part" "${out}"
        ok=1
        break
      fi
      rm -f "${out}.part"   # complete but invalid: start over
    fi
    echo "attempt ${attempt} for ${run} failed; retrying"
    sleep $((attempt * 10))
  done
  if [ "${ok}" != 1 ]; then
    echo "FATAL: ${run} could not be fetched and validated"; exit 1
  fi
  fetched=$((fetched + 1))
  echo "ok ${run} $(cat "${val}" | python3 -I -c 'import json,sys; d=json.load(sys.stdin); print("numrecs=%d scans=%d max=%d above65535=%d" % (d["numrecs"], d["scans"], d["intensity_max"], d["n_above_65535"]))')"
done 3< "${RUNS}"

have="$(find "${CDF_DIR}" -name '*.cdf' | wc -l)"
bytes="$(find "${CDF_DIR}" -name '*.cdf' -printf '%s\n' | awk '{ s += $1 } END { print s + 0 }')"
if [ "${have}" != "${EXPECTED_RUNS}" ] || [ "${bytes}" != "${EXPECTED_BYTES}" ]; then
  echo "FATAL: have ${have} files / ${bytes} bytes, expected ${EXPECTED_RUNS} / ${EXPECTED_BYTES}"; exit 1
fi
( cd "${CDF_DIR}" && sha256sum ./*.cdf > ../cdf.sha256 )
echo "[$(date -Is)] download done files=${have} fetched=${fetched} cached=${cached} bytes=${bytes}"
