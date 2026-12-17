#!/usr/bin/env bash
# Fetch the nf-core/test-datasets (demultiplex branch, MIT) MiSeq run-folder
# fixture 220422_M11111_0222_000000000-K9H97 as one pinned tar.gz, plus the
# repository LICENSE and the run's RunInfo.xml, all from one immutable commit.
# Resumable (curl -C -), stall-bounded (no --max-time on the big transfer).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nfcore_demultiplex_miseq_bcl_basecall_bytes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Immutable commit of the 'demultiplex' branch (branch head on 2026-12-16).
COMMIT="309b5c50fc636fc634cab9ab05cc73825d63b960"
RAW="https://raw.githubusercontent.com/nf-core/test-datasets/$COMMIT"
RUN_ID="220422_M11111_0222_000000000-K9H97"

TAR_URL="$RAW/testdata/MiSeq/$RUN_ID.tar.gz"
TAR_BYTES=42674625
# SHA-256 of the tarball, pinned from the first download (2026-12-16). GitHub's
# raw ETag is NOT the content SHA-256. A mismatch is rejected and the file
# renamed *.rejected.
TAR_SHA256="${TAR_SHA256:-8502d4dfae37b7b05f4c6e0f4f5905ea4745682dfcbea509476e4f9a19f2b8d7}"

LICENSE_URL="$RAW/LICENSE"
LICENSE_BYTES=1064
LICENSE_SHA256="1fa2a62f20d23902c7aad04f3d728fbfc9d153df472e8f2ef163322a8c5557c8"
RUNINFO_URL="$RAW/testdata/MiSeq/$RUN_ID/RunInfo.xml"
RUNINFO_BYTES=506
RUNINFO_SHA256="68e1373358f73b0f3007d07197d9570bb5967ac23c5259a1c97b7b424d865d3f"

TAR="$DOWNLOAD_DIR/$RUN_ID.tar.gz"
LICENSE="$DOWNLOAD_DIR/LICENSE"
RUNINFO="$DOWNLOAD_DIR/RunInfo.xml"

fetch_small() {  # url out bytes sha256
  local url="$1" out="$2" bytes="$3" sha="$4"
  if [[ -f "$out" && "$(sha256sum "$out" | awk '{print $1}')" == "$sha" ]]; then
    echo "cache_hit path=$out"; return 0
  fi
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize 1000000 -o "$out.part" "$url"
  local got; got="$(wc -c < "$out.part" | tr -d ' ')"
  local h; h="$(sha256sum "$out.part" | awk '{print $1}')"
  if [[ "$got" != "$bytes" || "$h" != "$sha" ]]; then
    echo "FATAL: $url size/sha256 mismatch: $got/$h (expected $bytes/$sha)" >&2
    mv "$out.part" "$out.rejected"; exit 1
  fi
  mv "$out.part" "$out"
  echo "downloaded path=$out bytes=$got sha256=$h"
}

# 1. License and run metadata (small, hash-pinned).
fetch_small "$LICENSE_URL" "$LICENSE" "$LICENSE_BYTES" "$LICENSE_SHA256"
fetch_small "$RUNINFO_URL" "$RUNINFO" "$RUNINFO_BYTES" "$RUNINFO_SHA256"
head -1 "$LICENSE" | grep -qx "MIT License" || { echo "FATAL: LICENSE is not MIT" >&2; exit 1; }
grep -q 'Permission is hereby granted, free of charge' "$LICENSE" || { echo "FATAL: LICENSE text changed" >&2; exit 1; }

# 2. The run-folder tarball (resumable).
if [[ -f "$TAR" && "$(wc -c < "$TAR" | tr -d ' ')" == "$TAR_BYTES" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
  echo "cache_hit path=$TAR"
else
  code="$(curl -sSL -r 0-0 -o /dev/null -w '%{http_code}' --max-time 60 "$TAR_URL" || true)"
  [[ "$code" == "206" || "$code" == "200" ]] || { echo "FATAL: liveness check HTTP $code" >&2; exit 1; }
  if [[ -f "$TAR.part" && "$(wc -c < "$TAR.part" | tr -d ' ')" -gt "$TAR_BYTES" ]]; then rm -f "$TAR.part"; fi
  curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
    --max-filesize $((TAR_BYTES + 1)) -o "$TAR.part" "$TAR_URL"
  mv "$TAR.part" "$TAR"
fi
ACTUAL_BYTES="$(wc -c < "$TAR" | tr -d ' ')"
[[ "$ACTUAL_BYTES" == "$TAR_BYTES" ]] || { echo "FATAL: tarball size $ACTUAL_BYTES != $TAR_BYTES" >&2; mv "$TAR" "$TAR.rejected"; exit 1; }
[[ "$(head -c 2 "$TAR" | od -An -tx1 | tr -d ' \n')" == "1f8b" ]] || { echo "FATAL: tarball is not gzip" >&2; mv "$TAR" "$TAR.rejected"; exit 1; }
ACTUAL_SHA256="$(sha256sum "$TAR" | awk '{print $1}')"
echo "tarball_sha256=$ACTUAL_SHA256"
if [[ -n "$TAR_SHA256" && "$ACTUAL_SHA256" != "$TAR_SHA256" ]]; then
  echo "FATAL: tarball sha256 mismatch: $ACTUAL_SHA256 != $TAR_SHA256" >&2
  mv "$TAR" "$TAR.rejected"; exit 1
fi

# 3. Semantic validation: the tar must list exactly cycles 1..110 of
#    BaseCalls/L001/C<n>.1/s_1_1101.bcl[.gz], each with a plausible size.
export TAR RUNINFO DOWNLOAD_DIR TAR_URL ACTUAL_BYTES ACTUAL_SHA256 COMMIT LICENSE_SHA256 RUNINFO_SHA256
python3 -I -B - <<'PY'
import json, os, re, tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

root = ET.parse(os.environ["RUNINFO"]).getroot()
run = root.find("Run")
reads = run.findall("Reads/Read")
if run.get("Id") != "220422_M11111_0222_000000000-K9H97" or len(reads) != 1:
    raise SystemExit("RunInfo.xml identity changed")
ncyc = int(reads[0].get("NumCycles"))
if ncyc != 110:
    raise SystemExit(f"RunInfo NumCycles {ncyc} != 110")

pat = re.compile(r"^(?:\./)?220422_M11111_0222_000000000-K9H97/Data/Intensities/BaseCalls/L001/C(\d+)\.1/s_1_1101\.bcl(\.gz)?$")
cycles = {}
n_members = 0
with tarfile.open(os.environ["TAR"], mode="r|gz") as tf:
    for m in tf:
        n_members += 1
        mm = pat.match(m.name)
        if not mm or not m.isfile():
            continue
        c = int(mm.group(1))
        if c in cycles:
            raise SystemExit(f"duplicate BCL member for cycle {c}")
        cycles[c] = (m.name, m.size)
missing = sorted(set(range(1, ncyc + 1)) - set(cycles))
extra = sorted(set(cycles) - set(range(1, ncyc + 1)))
if missing or extra:
    raise SystemExit(f"cycle set mismatch: missing={missing} extra={extra}")
gz = sum(1 for n, _ in cycles.values() if n.endswith(".gz"))
if gz == 0 and len({s for _, s in cycles.values()}) != 1:
    raise SystemExit("uncompressed BCL members differ in size")
print(f"tar_validation=ok members={n_members} bcl_cycles={len(cycles)} gz_members={gz} sizes={sorted({s for _, s in cycles.values()})[:3]}")

inv = {
    "dataset_id": "nfcore_demultiplex_miseq_bcl_basecall_bytes_u8",
    "commit": os.environ["COMMIT"],
    "tarball_url": os.environ["TAR_URL"],
    "tarball_bytes": int(os.environ["ACTUAL_BYTES"]),
    "tarball_sha256": os.environ["ACTUAL_SHA256"],
    "license_sha256": os.environ["LICENSE_SHA256"],
    "runinfo_sha256": os.environ["RUNINFO_SHA256"],
    "tar_members": n_members,
    "bcl_cycles": len(cycles),
    "bcl_gz_members": gz,
}
Path(os.environ["DOWNLOAD_DIR"], "download_inventory.json").write_text(json.dumps(inv, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$ACTUAL_BYTES"
