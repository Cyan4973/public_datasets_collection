#!/usr/bin/env bash
# Documentation / re-pinning aid (not part of the acceptance path).
#
# Resolves the pinned sample plan members.tsv for MTBLS13213:
#   1. samples = the 'Free Induction Decay Data File' column of the assay table
#      a_MTBLS13213_NMR___metabolite_profiling.txt (1,620 rows, one ZIP each);
#      the directory listing (1,622 hrefs) is NOT used.
#   2. per sample, a suffix range (last 8 KiB) of <id>.zip -> EOCD + central
#      directory (~1.7 KB) -> byte ranges, sizes and CRC32 of
#      <id>/pdata/1/1r, <id>/pdata/1/procs and <id>/acqus (members carry data
#      descriptors, so sizes and offsets come from the central directory).
#   3. per sample, the procs and acqus members (~1 KB + ~2.4 KB) by exact byte
#      range -> selection rule (SI=65536, DTYPP=0, BYTORDP=0,
#      PULPROG=<noesygppr1d>, 700.0<=SFO1<=700.3, SOLVENT=<urine>).
# Selected samples go to members.tsv, others to excluded.tsv with the reason.
# Ranges are fetched by curl from batched config files (connection reuse;
# EBI refuses many new connections with 503), in validation rounds.
#
# Usage: bash discover.sh [WORKDIR]   (default /tmp/autocollect/<id>/discover)
# Then review and copy WORKDIR/members.tsv and excluded.tsv into the recipe.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ID="metabolights_mtbls13213_bruker700_urine_noesy_1r_spectrum_i32"
STUDY="https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13213"
RAW="${STUDY}/FILES/RAW_FILES/Seasonality_upload"
HELPER="${RECIPE_DIR}/scripts/mtbls_nmr.py"
UA="openzl-public-datasets-collection/1.0"
JOBS="${DISCOVER_JOBS:-4}"
WORK="${1:-/tmp/autocollect/${ID}/discover}"
D="${WORK}/s"
mkdir -p "${D}"

curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 -A "${UA}" \
  -o "${WORK}/assay.txt" "${STUDY}/a_MTBLS13213_NMR___metabolite_profiling.txt"
sha256sum "${WORK}/assay.txt"
python3 -I - "${WORK}/assay.txt" > "${WORK}/ids.txt" <<'PY'
import re, sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1], encoding="utf-8")]
col = [c.strip('"') for c in rows[0]].index("Free Induction Decay Data File")
ids = []
for r in rows[1:]:
    m = re.fullmatch(r"FILES/RAW_FILES/Seasonality_upload/(\d+)\.zip", r[col].strip('"'))
    if not m:
        raise SystemExit(f"unexpected FID path {r[col]!r}")
    ids.append(m.group(1))
if len(ids) != len(set(ids)):
    raise SystemExit("duplicate FID paths")
for i in sorted(ids, key=int):
    print(i)
PY
echo "samples in assay table: $(wc -l < "${WORK}/ids.txt")"

run_stage() {  # stage validator
  local round pending
  for round in 1 2 3 4 5 6 7 8; do
    python3 -I "${HELPER}" cfg --stage "$1" --dir "${D}" --ids "${WORK}/ids.txt" --base "${RAW}" \
      --out-prefix "${WORK}/$1" --chunks "${JOBS}"
    local pids=() cfg pid
    for cfg in "${WORK}/$1".*.cfg; do
      [ -e "${cfg}" ] || continue
      curl -K "${cfg}" > /dev/null 2> "${cfg}.err" &
      pids+=("$!")
    done
    for pid in "${pids[@]}"; do wait "${pid}" || true; done
    pending="$(python3 -I "${HELPER}" "$2" --dir "${D}" --ids "${WORK}/ids.txt" | tail -1)"
    echo "stage $1 round ${round}: ${pending}"
    [ "${pending}" = "pending=0" ] && return 0
    sleep $((round * 20))
  done
  echo "FATAL: stage $1 still ${pending} after 8 rounds"; return 1
}
run_stage tail resolve-all
run_stage params params-all

python3 -I - "${D}" "${WORK}/ids.txt" "${WORK}" <<'PY'
import json, os, sys
d, idf, work = sys.argv[1:4]
cols = ["id", "zip_bytes", "etag", "range_a_start", "range_a_end", "r1_csz", "r1_crc", "procs_off", "procs_csz",
        "procs_usz", "procs_crc", "acqus_off", "acqus_end", "acqus_csz", "acqus_usz", "acqus_crc"]
keep, excl = [], []
for sid in [l.strip() for l in open(idf) if l.strip()]:
    plan = json.load(open(f"{d}/{sid}.plan.json"))
    verdict = json.load(open(f"{d}/{sid}.verdict.json"))
    if verdict["ok"]:
        keep.append("\t".join(str(plan[c]) for c in cols))
    else:
        excl.append(f"{sid}\t{'; '.join(verdict['reasons'])}")
with open(os.path.join(work, "members.tsv"), "w") as fh:
    fh.write("\t".join(cols) + "\n" + "".join(r + "\n" for r in keep))
with open(os.path.join(work, "excluded.tsv"), "w") as fh:
    fh.write("id\treason\n" + "".join(r + "\n" for r in excl))
print(f"selected {len(keep)}, excluded {len(excl)}")
PY
awk -F'\t' 'NR>1 { a += $5 - $4 + 1; b += $13 - $12 + 1 } END { print "range A bytes", a, "range B bytes", b, "total", a + b }' "${WORK}/members.tsv"
