#!/usr/bin/env bash
# MetaboLights MTBLS13213 (CC0 1.0): fetch, for every pinned urine sample of
# the 700 MHz noesygppr1d assay, only two exact HTTP byte ranges of its
# per-sample ZIP RAW_FILES/Seasonality_upload/<id>.zip:
#   range A = local record of <id>/pdata/1/1r through the end of
#             <id>/pdata/1/procs (1r + auditp.txt + intrng + outd + proc +
#             procs, ~195 KB, contiguous in every archive)
#   range B = local record of <id>/acqus (~2.4 KB)
# Ranges, sizes, CRC32 and ETags are pinned in members.tsv (written by
# discover.sh from each archive's central directory; members use data
# descriptors, so the local headers carry no sizes).
#
# Every range is checked for HTTP 206 with the exact Content-Range (which also
# pins the archive size) and the pinned ETag; then the local headers (name,
# method), DEFLATE termination exactly at the central-directory compressed
# size, data descriptor, CRC32 and size of the inflated 1r/procs/acqus, the
# selection rule (SI=65536, DTYPP=0, BYTORDP=0, PULPROG=<noesygppr1d>,
# 700.0<=SFO1<=700.3, SOLVENT=<urine>) and a non-degenerate 1r. Ranges are
# kept as fetched; build.sh inflates them locally. Validated ranges are
# reused on re-runs (resumable per sample).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RECIPE_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "${DATA_DIR}" in /*) DATA_ROOT="${DATA_DIR}" ;; *) DATA_ROOT="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="metabolights_mtbls13213_bruker700_urine_noesy_1r_spectrum_i32"
STUDY="https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13213"
RAW="${STUDY}/FILES/RAW_FILES/Seasonality_upload"
ROOT="${DATA_ROOT}/downloads/${ID}"
RANGE_DIR="${ROOT}/ranges"
LOG_DIR="${DATA_ROOT}/logs/${ID}"
MEMBERS="${RECIPE_DIR}/members.tsv"
EXCLUDED="${RECIPE_DIR}/excluded.tsv"
HELPER="${RECIPE_DIR}/scripts/mtbls_nmr.py"
UA="openzl-public-datasets-collection/1.0"
JOBS="${DOWNLOAD_JOBS:-4}"
EXPECTED_MEMBERS=1620
EXPECTED_RANGE_BYTES=318379969
EXPECTED_ASSAY_ROWS=1620

# --------------------------------------------------------------------- main
mkdir -p "${ROOT}" "${RANGE_DIR}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=${ID}"

small_get() {  # url out maxbytes
  rm -f "$2.part"
  curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
    --max-filesize "$3" -A "${UA}" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# 0. Parser self-test on a synthetic data-descriptor ZIP.
python3 -I "${HELPER}" selftest --workdir "${ROOT}"

# 1. License gate (re-fetched every run).
small_get "${STUDY}/i_Investigation.txt" "${ROOT}/i_Investigation.txt" 2000000
python3 -I - "${ROOT}/i_Investigation.txt" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read().splitlines()
def field(key):
    return [l.split("\t", 1)[1].strip().strip('"') for l in t if l.startswith(key + "\t")]
if field("Comment[License]") != ["CC0 1.0 Universal"]:
    raise SystemExit(f"FATAL: expected 'Comment[License]\\tCC0 1.0 Universal', got {field('Comment[License]')!r}")
if field("Study Identifier") != ["MTBLS13213"]:
    raise SystemExit(f"FATAL: unexpected Study Identifier {field('Study Identifier')!r}")
print("license ok: CC0 1.0 Universal; study MTBLS13213; release", field("Study Public Release Date"))
PY
sha256sum "${ROOT}/i_Investigation.txt"

# 2. Sample list = assay table 'Free Induction Decay Data File' column; must
#    equal members.tsv + excluded.tsv exactly. Only the ids are used; no
#    assay or sample metadata columns are kept.
small_get "${STUDY}/a_MTBLS13213_NMR___metabolite_profiling.txt" "${ROOT}/assay.txt" 20000000
python3 -I - "${ROOT}/assay.txt" "${MEMBERS}" "${EXCLUDED}" "${EXPECTED_ASSAY_ROWS}" <<'PY'
import re, sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1], encoding="utf-8")]
head = [c.strip('"') for c in rows[0]]
col = head.index("Free Induction Decay Data File")
pcol = head.index("Parameter Value[Pulse sequence name]")
ids = set()
for r in rows[1:]:
    m = re.fullmatch(r"FILES/RAW_FILES/Seasonality_upload/(\d+)\.zip", r[col].strip('"'))
    if not m or r[pcol].strip('"') != "noesygppr1d":
        raise SystemExit(f"FATAL: unexpected assay row {r[col]!r} / {r[pcol]!r}")
    ids.add(m.group(1))
if len(ids) != len(rows) - 1 or len(ids) != int(sys.argv[4]):
    raise SystemExit(f"FATAL: {len(rows) - 1} assay rows, {len(ids)} unique FID files, expected {sys.argv[4]}")
pinned = set()
for path in sys.argv[2:4]:
    with open(path, encoding="utf-8") as fh:
        next(fh)
        pinned |= {l.split("\t", 1)[0] for l in fh if l.strip()}
if pinned != ids:
    raise SystemExit(f"FATAL: assay FID list differs from members.tsv+excluded.tsv: "
                     f"{sorted(ids - pinned)[:5]} new, {sorted(pinned - ids)[:5]} gone")
print(f"assay ok: {len(ids)} FID files == pinned members + exclusions")
PY
sha256sum "${ROOT}/assay.txt"

# 3. Pinned table sanity.
n_rows=$(($(wc -l < "${MEMBERS}") - 1))
range_total="$(awk -F'\t' 'NR > 1 { s += $5 - $4 + 1 + $13 - $12 + 1 } END { print s }' "${MEMBERS}")"
if [ "${n_rows}" != "${EXPECTED_MEMBERS}" ] || [ "${range_total}" != "${EXPECTED_RANGE_BYTES}" ]; then
  echo "FATAL: members.tsv has ${n_rows} rows / ${range_total} bytes"; exit 1
fi

# 4. Liveness (one-byte range GET with -L).
first="$(awk -F'\t' 'NR == 2 { print $1 }' "${MEMBERS}")"
curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 -r 0-0 -A "${UA}" -o /dev/null "${RAW}/${first}.zip"
echo "liveness ok: ${first}.zip"

# 5. Per-sample ranges A and B, fetched by curl from batched config files
#    (one kept-alive connection per config; EBI refuses many new connections
#    with 503), ${JOBS} configs in parallel, then validated; invalid or
#    missing samples are re-fetched in the next round (resumable per sample).
for round in 1 2 3 4 5 6 7 8 9 10; do
  python3 -I "${HELPER}" member-all --dir "${RANGE_DIR}" --members "${MEMBERS}" | tail -1
  python3 -I "${HELPER}" cfg --stage ranges --dir "${RANGE_DIR}" --ids /dev/null --base "${RAW}" \
    --members "${MEMBERS}" --out-prefix "${ROOT}/fetch" --chunks "${JOBS}"
  ls "${ROOT}"/fetch.*.cfg > /dev/null 2>&1 || break
  pids=()
  for cfg in "${ROOT}"/fetch.*.cfg; do
    curl -K "${cfg}" > /dev/null 2> "${LOG_DIR}/curl.$(basename "${cfg}").round${round}.err" &
    pids+=("$!")
  done
  # Wait on the curl PIDs only (a bare `wait` would also wait for the
  # `exec > >(tee ...)` log process substitution and never return).
  for pid in "${pids[@]}"; do wait "${pid}" || true; done
  pending="$(python3 -I "${HELPER}" member-all --dir "${RANGE_DIR}" --members "${MEMBERS}" | tail -1)"
  echo "[$(date -Is)] round ${round}: ${pending} (503 retries logged: $(cat "${LOG_DIR}"/curl.fetch.*.round${round}.err 2>/dev/null | grep -c 503 || true))"
  [ "${pending}" = "pending=0" ] && break
  sleep $((round * 30))
done
rm -f "${ROOT}"/fetch.*.cfg

have="$(find "${RANGE_DIR}" -name '*.ok.json' | wc -l)"
bytes="$(find "${RANGE_DIR}" \( -name '*.a' -o -name '*.b' \) -printf '%s\n' | awk '{ s += $1 } END { print s + 0 }')"
if [ "${have}" != "${EXPECTED_MEMBERS}" ] || [ "${bytes}" != "${EXPECTED_RANGE_BYTES}" ]; then
  echo "FATAL: have ${have} samples / ${bytes} bytes, expected ${EXPECTED_MEMBERS} / ${EXPECTED_RANGE_BYTES}"; exit 1
fi
( cd "${RANGE_DIR}" && find . -maxdepth 1 \( -name '*.a' -o -name '*.b' \) -printf '%f\n' | sort -V | xargs sha256sum > ../ranges.sha256 )
echo "[$(date -Is)] download done samples=${have} bytes=${bytes}"
