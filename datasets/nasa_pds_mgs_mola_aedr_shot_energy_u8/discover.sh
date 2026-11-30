#!/usr/bin/env bash
# Documents how selection.tsv was resolved. Not part of the download/build
# path: it re-derives the candidate list from the PDS index, the volume md5
# list and the directory listings, range-probes 4 x 10 science packets of
# every candidate day file (~49 KB per file), and writes an evenly spread
# selection of days whose probe looks unsaturated. build.sh re-applies the
# authoritative day rule on the full files.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="nasa_pds_mgs_mola_aedr_shot_energy_u8"
WORK="${DISCOVER_DIR:-$DATA_DIR/discover/$DATASET_ID}"
TARGET="${TARGET_DAYS:-120}"
mkdir -p "$WORK/probe"

ROOT="https://pds-geosciences.wustl.edu/mgs/mgs-m-mola-1-aedr-l0-v1"
VOL="$ROOT/mgsl_1xxx"
CURL=(curl -fsS --retry 4 --retry-delay 3 --max-time 120)

"${CURL[@]}" -o "$WORK/aedindex.tab" "$VOL/index/aedindex.tab"
"${CURL[@]}" -o "$WORK/mgsl_1xxx_201102.md5" "$ROOT/mgsl_1xxx_201102.md5"
: > "$WORK/listing.tsv"
for d in 10 11 12 13 14 15 16 17 18 19 20; do
  "${CURL[@]}" "$VOL/data/AA${d}XXX/" | sed 's/<br>/\n/g' \
    | grep -o '[0-9]\+ <A HREF="[^"]*"' \
    | sed -E 's/^([0-9]+) <A HREF="(.*)"/\1\t\2/' >> "$WORK/listing.tsv"
done

# candidates.tsv: name day size url md5
python3 -I - "$WORK" <<'PY'
import sys
from pathlib import Path
work = Path(sys.argv[1])
sizes = {}
for line in (work / "listing.tsv").read_text().splitlines():
    s, p = line.split("\t")
    sizes[p.rsplit("/", 1)[1].upper()] = (int(s), p)
md5 = {}
for line in (work / "mgsl_1xxx_201102.md5").read_text().splitlines():
    if "\\data\\" in line.lower():
        h, path = line.split(None, 1)
        md5[path.strip().rsplit("\\", 1)[1].upper()] = h.lower()
rows = []
for line in (work / "aedindex.tab").read_text().splitlines():
    f = [x.strip().strip('"').strip() for x in line.split(",")]
    dirn, name = f[1].split("/")[1], f[1].rsplit("/", 1)[1]
    start, stop, phase = f[5], f[6], f[10]
    if phase != "MAPPING" or dirn not in {"AA%02dXXX" % d for d in range(10, 21)}:
        continue
    day = start[:8]
    if not ("1999-001" <= day <= "2001-180"):  # through 2001-06-29
        continue
    if not (start.endswith("T00:00:00.000") and stop.startswith(day)):
        continue  # whole-UTC-day products only
    size, url = sizes[name]
    if size < 5_000_000 or size % 1230:
        continue  # skip short / partial days
    rows.append((name, day, size, "https://pds-geosciences.wustl.edu" + url, md5[name]))
with open(work / "candidates.tsv", "w") as out:
    for r in rows:
        out.write("\t".join(map(str, r)) + "\n")
print(f"candidates={len(rows)}", file=sys.stderr)
PY

probe_one() {
  local name="$1" size="$2" url="$3" work="$4"
  local nrec=$(( size / 1230 ))
  for q in 125 375 625 875; do
    local out="$work/probe/${name}_$q"
    [[ -s "$out" ]] && continue
    local st=$(( (nrec * q / 1000) * 1230 ))
    curl -fsS --retry 4 --retry-delay 3 --max-time 120 -r "$st-$((st + 12299))" -o "$out.part" "$url" && mv "$out.part" "$out"
  done
}
export -f probe_one
cut -f1,3,4 "$WORK/candidates.tsv" | xargs -P 8 -L 1 bash -c 'probe_one "$0" "$1" "$2" "'"$WORK"'"'

python3 -I - "$WORK" "$RECIPE_DIR/scripts" "$TARGET" <<'PY'
import sys
from pathlib import Path
work, scripts, target = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
sys.path.insert(0, scripts)
import aedr
rows = [l.split("\t") for l in (work / "candidates.tsv").read_text().splitlines()]
scored = []
for name, day, size, url, md5 in rows:
    en = bytearray(); ok = 0
    for q in (125, 375, 625, 875):
        d = (work / "probe" / f"{name}_{q}").read_bytes()
        for i in range(len(d) // 1230):
            p = d[i * 1230:(i + 1) * 1230]
            if aedr.packet_status(p) == "ok":
                ok += 1; en += aedr.packet_energies(p)
    s255 = en.count(255) / len(en) if en else 1.0
    s0 = en.count(0) / len(en) if en else 1.0
    scored.append((name, day, size, url, md5, ok, s255, s0))
with open(work / "probe_scores.tsv", "w") as out:
    for r in scored:
        out.write("\t".join(map(str, r[:6])) + "\t%.4f\t%.4f\n" % r[6:])
# Probe margin: stricter than the build rule (0.50 / 0.20) to limit wasted downloads.
passing = [r for r in scored if r[5] >= 36 and r[6] <= 0.40 and r[7] <= 0.10]
if len(passing) > target:
    step = len(passing) / target
    passing = [passing[int(k * step)] for k in range(target)]
with open(work / "selection.tsv", "w") as out:
    out.write("file\tutc_day\tsize_bytes\turl\tmd5\tprobe_packets\tprobe_share_255\tprobe_share_0\n")
    for r in passing:
        out.write("\t".join(map(str, r[:6])) + "\t%.4f\t%.4f\n" % r[6:])
print(f"scored={len(scored)} selected={len(passing)} bytes={sum(int(r[2]) for r in passing)}", file=sys.stderr)
PY
echo "selection written to $WORK/selection.tsv (copy to $RECIPE_DIR/selection.tsv to pin)"
