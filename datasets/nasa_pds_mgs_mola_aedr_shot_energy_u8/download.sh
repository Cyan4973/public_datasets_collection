#!/usr/bin/env bash
# Fetch the pinned MOLA AEDR UTC-day files listed in selection.tsv, plus the
# volume index and md5 list used to cross-check them.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="nasa_pds_mgs_mola_aedr_shot_energy_u8"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR/data" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

ROOT="https://pds-geosciences.wustl.edu/mgs/mgs-m-mola-1-aedr-l0-v1"
SELECTION="$RECIPE_DIR/selection.tsv"
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small() {  # url dest
  if [[ ! -s "$2" || "${FORCE_DOWNLOAD:-0}" == "1" ]]; then
    curl -fL --retry 6 --retry-delay 5 --max-time 600 -o "$2.part" "$1"
    mv "$2.part" "$2"
  fi
}
small "$ROOT/mgsl_1xxx/index/aedindex.tab" "$DOWNLOAD_DIR/aedindex.tab"
small "$ROOT/mgsl_1xxx_201102.md5" "$DOWNLOAD_DIR/mgsl_1xxx_201102.md5"

# Liveness check on the first data file (one-byte range GET).
first_url="$(awk -F'\t' 'NR==2{print $4}' "$SELECTION")"
curl -fsSL --max-time 60 -r 0-0 -o /dev/null "$first_url" || { echo "source not reachable: $first_url" >&2; exit 1; }

n=0
while IFS=$'\t' read -r file day size url md5 _rest; do
  [[ "$file" == "file" ]] && continue
  n=$((n + 1))
  dest="$DOWNLOAD_DIR/data/$file"
  if [[ -s "$dest" && "$(wc -c < "$dest")" -eq "$size" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "cache_hit $file"
  else
    attempt=0
    while :; do
      attempt=$((attempt + 1))
      if curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
          --max-filesize 10000000 -o "$dest.part" "$url"; then
        break
      fi
      if (( attempt >= 3 )); then echo "download failed: $url" >&2; exit 1; fi
      sleep 10
    done
    got="$(wc -c < "$dest.part")"
    if (( got != size )); then
      echo "size mismatch $file expected=$size got=$got" >&2; rm -f "$dest.part"; exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  echo "[$n] $file day=$day size=$size"
done < "$SELECTION"

export DOWNLOAD_DIR SELECTION
python3 -I - <<'PY'
import hashlib, json, os, re
from pathlib import Path
dl = Path(os.environ["DOWNLOAD_DIR"])
sel = [l.split("\t") for l in Path(os.environ["SELECTION"]).read_text().splitlines()[1:]]
md5_list = {}
for line in (dl / "mgsl_1xxx_201102.md5").read_text(encoding="ascii").splitlines():
    if "\\data\\" in line.lower():
        h, p = line.split(None, 1)
        md5_list[p.strip().rsplit("\\", 1)[1].upper()] = h.lower()
index = {}
for line in (dl / "aedindex.tab").read_text(encoding="ascii").splitlines():
    f = [x.strip().strip('"').strip() for x in line.split(",")]
    index[f[1].rsplit("/", 1)[1].upper()] = f
if len(md5_list) < 2700 or len(index) != 2766:
    raise SystemExit(f"unexpected md5 list ({len(md5_list)}) or index ({len(index)}) size")
records = []
for row in sel:
    file, day, size, url, md5 = row[:5]
    path = dl / "data" / file
    data = path.read_bytes()
    if len(data) != int(size) or len(data) % 1230:
        raise SystemExit(f"{file}: bad size {len(data)}")
    h = hashlib.md5(data).hexdigest()
    if h != md5 or md5_list.get(file) != h:
        raise SystemExit(f"{file}: md5 {h} != pinned {md5} / volume list {md5_list.get(file)}")
    f = index.get(file)
    if not f or f[10] != "MAPPING" or not f[5].startswith(day):
        raise SystemExit(f"{file}: index row mismatch {f}")
    head = data[: 4 * 1230].decode("latin-1")
    if not head.startswith("CCSD") or f'PRODUCT_ID = "MOLA-{file}"' not in head \
            or not re.search(r'MISSION_PHASE_NAME\s*=\s*"MAPPING"', head) \
            or not re.search(r"(?m)^RECORD_BYTES\s*=\s*1230", head):
        raise SystemExit(f"{file}: attached PDS label does not match a MAPPING AEDR product")
    if data[4 * 1230 + 161] != 0 or data[4 * 1230 + 151] != 0x23:
        raise SystemExit(f"{file}: first data record is not a MOLA science packet")
    records.append({"file": file, "utc_day": day, "bytes": len(data), "md5": h,
                    "sha256": hashlib.sha256(data).hexdigest()})
total = sum(r["bytes"] for r in records)
(dl / "download_inventory.json").write_text(json.dumps(
    {"dataset_id": "nasa_pds_mgs_mola_aedr_shot_energy_u8", "files": len(records),
     "total_bytes": total, "records": records}, indent=1) + "\n")
print(f"semantic_validation=ok files={len(records)} bytes={total}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
