#!/usr/bin/env bash
# Fetch two pinned PRIDE PXD077146 mzML runs (Orbitrap Exploris 240, CC0).
# Pins: byte size from the PRIDE v3 files API + the SHA-1 embedded by
# ProteoWizard in each indexedmzML <fileChecksum> (PRIDE publishes no checksums).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
case "${DATA_DIR}" in /*) ;; *) DATA_DIR="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="pride_pxd077146_exploris_ms1_profile_mz_f64"
ROOT="${DATA_DIR}/downloads/${ID}"
LOG_DIR="${DATA_DIR}/logs/${ID}"
RUNS="${SCRIPT_DIR}/scripts/runs.tsv"
PY="${SCRIPT_DIR}/scripts/pride_ms1_profile.py"
PROJECT_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD077146"
FILES_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD077146/files?pageSize=200&page=0"
BASE="https://ftp.pride.ebi.ac.uk/pride/data/archive/2026/05/PXD077146"
UA="openzl-public-datasets-collection/1.0"

mkdir -p "${ROOT}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=${ID}"

# 1. Project record (license gate) and file listing (size pins).
for pair in "project.json|${PROJECT_URL}" "files.json|${FILES_URL}"; do
  name="${pair%%|*}"
  url="${pair#*|}"
  rm -f "${ROOT}/${name}.part"
  curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 \
    --max-filesize 5000000 -A "${UA}" -H "Accept: application/json" \
    -o "${ROOT}/${name}.part" "${url}"
  mv "${ROOT}/${name}.part" "${ROOT}/${name}"
done

python3 -I - "${ROOT}/project.json" "${ROOT}/files.json" "${RUNS}" <<'PY'
import json, sys
project = json.load(open(sys.argv[1], encoding="utf-8"))
files = json.load(open(sys.argv[2], encoding="utf-8"))
if project.get("accession") != "PXD077146":
    raise SystemExit(f"FATAL: unexpected accession {project.get('accession')!r}")
lic = str(project.get("license", ""))
if lic != "Creative Commons Public Domain (CC0)":
    raise SystemExit(f"FATAL: license changed: {lic!r}")
inst = " ".join(str(i.get("name", "")) for i in project.get("instruments", [])).lower()
if "orbitrap" not in inst:
    raise SystemExit(f"FATAL: instrument changed: {inst!r}")
sizes = {f.get("fileName"): int(f.get("fileSizeBytes") or -1) for f in files}
n = 0
for line in open(sys.argv[3]):
    if line.startswith("#") or not line.strip():
        continue
    name, size, sha1, count, cond = line.rstrip("\n").split("\t")
    if sizes.get(name) != int(size):
        raise SystemExit(f"FATAL: PRIDE size for {name} is {sizes.get(name)}, pinned {size}")
    n += 1
print(f"metadata ok: accession=PXD077146 license={lic!r} instrument={inst!r} pinned_runs={n}")
PY

# 2. Liveness check (one-byte range GET).
first="$(awk -F'\t' '!/^#/ && NF {print $1; exit}' "${RUNS}")"
code="$(curl -sS -L --max-time 60 -r 0-0 -A "${UA}" -o /dev/null -w '%{http_code}' "${BASE}/${first}")"
case "${code}" in 200|206) echo "liveness ok: ${first} http=${code}" ;; *) echo "FATAL: liveness HTTP ${code}"; exit 1 ;; esac

# 3. Resumable fetch; size + embedded SHA-1 + index + full semantic validation per run.
n=0
while IFS=$'\t' read -r name size sha1 count cond; do
  case "${name}" in ''|'#'*) continue ;; esac
  out="${ROOT}/${name}"
  if [ -f "${out}" ] && [ "$(stat -c %s "${out}")" = "${size}" ]; then
    echo "present ${name}; re-validating"
    python3 -I "${PY}" validate "${out}"
    n=$((n + 1))
    continue
  fi
  rm -f "${out}"
  part="${out}.part"
  if [ -f "${part}" ] && [ "$(stat -c %s "${part}")" -gt "${size}" ]; then rm -f "${part}"; fi
  if [ -f "${part}" ] && [ "$(stat -c %s "${part}")" = "${size}" ]; then
    echo "complete partial ${name}; validating"
  else
    echo "[$(date -Is)] fetch ${name} (${size} bytes, ${cond})"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -A "${UA}" -sS \
      -o "${part}" "${BASE}/${name}"
  fi
  got="$(stat -c %s "${part}")"
  if [ "${got}" != "${size}" ]; then
    echo "FATAL: ${name} size ${got} != ${size}"; exit 1
  fi
  # The .part is kept on validation failure so a recipe fix does not refetch it.
  python3 -I "${PY}" validate "${part}"
  mv "${part}" "${out}"
  n=$((n + 1))
done < "${RUNS}"

[ "${n}" -eq 2 ] || { echo "FATAL: expected 2 runs, have ${n}"; exit 1; }
( cd "${ROOT}" && sha256sum ./*.mzML > checksums.sha256 )
cat "${ROOT}/checksums.sha256"
echo "[$(date -Is)] download done runs=${n} bytes=$(du -cb "${ROOT}"/*.mzML | tail -1 | cut -f1)"
