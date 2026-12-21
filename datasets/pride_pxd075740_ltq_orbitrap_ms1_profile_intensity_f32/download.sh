#!/usr/bin/env bash
# PRIDE PXD075740 (CC0, Thermo LTQ Orbitrap XL): fetch, for each of 24 pinned mzML
# runs, the 32 KiB header, the indexedmzML <indexList> tail and ONE byte range made
# of the complete <spectrum> elements with index in [floor(0.40 N), floor(0.50 N)).
# Whole runs (0.43-1.68 GB each, 52.9 GB for the project) are never downloaded.
# Pins (scripts/runs.tsv): file size (PRIDE v3 files API), indexListOffset and the
# ProteoWizard-embedded whole-file SHA-1 (read from the tail), SHA-256 of header and
# index tail, the spectrum window and its exact byte offsets (recomputed from the
# index tail on every run), and - once recorded - the SHA-256 of each range.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
case "${DATA_DIR}" in /*) ;; *) DATA_DIR="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="pride_pxd075740_ltq_orbitrap_ms1_profile_intensity_f32"
ROOT="${DATA_DIR}/downloads/${ID}"
LOG_DIR="${DATA_DIR}/logs/${ID}"
RUNS="${SCRIPT_DIR}/scripts/runs.tsv"
PY="${SCRIPT_DIR}/scripts/ltq_ms1.py"
PROJECT_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD075740"
FILES_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD075740/files?pageSize=300&page=0"
# Plain HTTP: the EBI FTP host over HTTPS answered '503 from proxy after CONNECT'
# during probing. Integrity comes from the pins above, not from TLS.
BASE="http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/08/PXD075740"
UA="openzl-public-datasets-collection/1.0"
EXPECTED_RUNS=24

mkdir -p "${ROOT}/heads" "${ROOT}/index" "${ROOT}/ranges" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=${ID}"

# ---------------------------------------------------------------- 1. metadata gates
for pair in "project.json|${PROJECT_URL}" "files.json|${FILES_URL}"; do
  name="${pair%%|*}"
  url="${pair#*|}"
  rm -f "${ROOT}/${name}.part"
  curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --max-time 300 \
    --max-filesize 5000000 -A "${UA}" -H "Accept: application/json" \
    -o "${ROOT}/${name}.part" "${url}"
  mv "${ROOT}/${name}.part" "${ROOT}/${name}"
done

python3 -I - "${ROOT}/project.json" "${ROOT}/files.json" "${RUNS}" <<'PY'
import json, sys
project = json.load(open(sys.argv[1], encoding="utf-8"))
files = json.load(open(sys.argv[2], encoding="utf-8"))
if project.get("accession") != "PXD075740":
    raise SystemExit(f"FATAL: unexpected accession {project.get('accession')!r}")
lic = str(project.get("license", ""))
if lic != "Creative Commons Public Domain (CC0)":
    raise SystemExit(f"FATAL: license changed: {lic!r}")
inst = [str(i.get("name", "")) for i in project.get("instruments", [])]
if inst != ["LTQ Orbitrap"]:
    raise SystemExit(f"FATAL: instrument list changed: {inst!r}")
sizes = {f.get("fileName"): int(f.get("fileSizeBytes") or -1) for f in files}
mzml = sorted(n for n in sizes if n.endswith(".mzML"))
if len(mzml) != 48:
    raise SystemExit(f"FATAL: expected 48 mzML files in the listing, got {len(mzml)}")
pinned = []
for line in open(sys.argv[3]):
    if line.startswith("#") or not line.strip():
        continue
    name, cond, size = line.split("\t")[:3]
    if sizes.get(name) != int(size):
        raise SystemExit(f"FATAL: PRIDE size for {name} is {sizes.get(name)}, pinned {size}")
    pinned.append(name)
# selection rule: every other mzML file sorted by name (first replicate of each pair)
if pinned != mzml[0::2]:
    raise SystemExit("FATAL: pinned runs are not mzML[0::2] of the current listing")
print(f"metadata ok: accession=PXD075740 license={lic!r} instruments={inst} mzml={len(mzml)} pinned_runs={len(pinned)}")
PY

# ---------------------------------------------------------------- 2. liveness
first="$(awk -F'\t' '!/^#/ && NF {print $1; exit}' "${RUNS}")"
code=000
for _ in 1 2 3 4 5 6; do
  code="$(curl -sS -L --max-time 60 -r 0-0 -A "${UA}" -o /dev/null -w '%{http_code}' "${BASE}/${first}" || true)"
  case "${code}" in 200|206) break ;; esac
  sleep 10
done
case "${code}" in 200|206) echo "liveness ok: ${first} http=${code}" ;; *) echo "FATAL: liveness HTTP ${code}"; exit 1 ;; esac

# ---------------------------------------------------------------- 3. range fetcher
# Resumable byte-range fetch: curl cannot combine -C with -r, so resume is manual.
# Each attempt requests the missing suffix into a chunk file and appends it only on
# HTTP 206; --max-filesize makes curl refuse a server that ignores Range (a 200
# response would announce the whole file length, larger than the remainder).
fetch_range() {
  local url="$1" start="$2" end="$3" out="$4"
  local expected=$((end - start + 1)) part="${out}.part" chunk="${out}.chunk"
  local attempt have rem code csize
  if [ -f "${out}" ] && [ "$(stat -c %s "${out}")" = "${expected}" ]; then
    return 0
  fi
  rm -f "${out}"
  for attempt in $(seq 1 60); do
    have=0
    [ -f "${part}" ] && have="$(stat -c %s "${part}")"
    if [ "${have}" -gt "${expected}" ]; then rm -f "${part}"; have=0; fi
    [ "${have}" -eq "${expected}" ] && break
    rem=$((expected - have))
    rm -f "${chunk}"
    code="$(curl -sS -L --retry 5 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --max-filesize "${rem}" -A "${UA}" \
      -r "$((start + have))-${end}" -o "${chunk}" -w '%{http_code}' "${url}" || true)"
    csize=0
    [ -f "${chunk}" ] && csize="$(stat -c %s "${chunk}")"
    if [ "${code}" = "206" ] && [ "${csize}" -le "${rem}" ]; then
      cat "${chunk}" >> "${part}"
    else
      echo "  attempt ${attempt}: http=${code} got=${csize} (discarded); retrying"
      sleep 15
    fi
    rm -f "${chunk}"
  done
  have=0
  [ -f "${part}" ] && have="$(stat -c %s "${part}")"
  if [ "${have}" -ne "${expected}" ]; then
    echo "FATAL: ${url} bytes ${start}-${end}: have ${have} of ${expected}"
    exit 1
  fi
  mv "${part}" "${out}"
}

# A piece that fails validation is moved aside (*.rejected) so a re-run refetches it.
reject() { mv -f "$1" "$1.rejected"; echo "FATAL: rejected $1"; exit 1; }

# ---------------------------------------------------------------- 4. per-run pieces
: > "${ROOT}/range_checksums.tsv.part"
n=0
while IFS=$'\t' read -r -u 3 name cond fsize ilo fsha1 nspec hsha isha first_s last_s rstart rend rsha; do
  case "${name}" in ''|'#'*) continue ;; esac
  stem="${name%.mzML}"
  url="${BASE}/${name}"
  head="${ROOT}/heads/${stem}.head.xml"
  idx="${ROOT}/index/${stem}.indexList.xml"
  rng="${ROOT}/ranges/${stem}.spectra_${first_s}_${last_s}.xml"
  echo "[$(date -Is)] ${name} (${cond}): spectra ${first_s}-${last_s} of ${nspec}, bytes ${rstart}-${rend}"
  fetch_range "${url}" 0 32767 "${head}"
  python3 -I "${PY}" check-head "${head}" "${name}" || reject "${head}"
  fetch_range "${url}" "${ilo}" "$((fsize - 1))" "${idx}"
  python3 -I "${PY}" check-index "${idx}" "${name}" || reject "${idx}"
  fetch_range "${url}" "${rstart}" "${rend}" "${rng}"
  info="$(python3 -I "${PY}" check-range "${rng}" "${idx}" "${name}")" || reject "${rng}"
  echo "  ${info}"
  printf '%s\t%s\t%s\n' "${name}" "$(sha256sum "${rng}" | cut -d' ' -f1)" "${info#range ok: ${name} }" >> "${ROOT}/range_checksums.tsv.part"
  n=$((n + 1))
done 3< "${RUNS}"

[ "${n}" -eq "${EXPECTED_RUNS}" ] || { echo "FATAL: expected ${EXPECTED_RUNS} runs, have ${n}"; exit 1; }
mv "${ROOT}/range_checksums.tsv.part" "${ROOT}/range_checksums.tsv"
echo "[$(date -Is)] download done runs=${n} bytes=$(du -cb "${ROOT}"/heads "${ROOT}"/index "${ROOT}"/ranges | tail -1 | cut -f1)"
