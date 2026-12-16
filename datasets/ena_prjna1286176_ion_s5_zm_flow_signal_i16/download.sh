#!/usr/bin/env bash
# Fetch the 10 pinned original submitted Torrent Suite BAMs of ENA/SRA study
# PRJNA1286176 (olive microbiome, Ion GeneStudio S5 Plus, Ion 530 chips) plus
# the ENA filereport used to pin them. Each file is checked against the ENA
# submitted_bytes / submitted_md5, must start with a BGZF block that inflates to
# the BAM magic, and must end with the 28-byte BGZF EOF block.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ena_prjna1286176_ion_s5_zm_flow_signal_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

FILEREPORT_URL="https://www.ebi.ac.uk/ena/portal/api/filereport?accession=PRJNA1286176&result=read_run&fields=run_accession,sample_accession,library_name,instrument_model,read_count,base_count,submitted_ftp,submitted_bytes,submitted_md5&format=tsv"
FILEREPORT="$DOWNLOAD_DIR/filereport_PRJNA1286176.tsv"
if [[ ! -s "$FILEREPORT" ]]; then
  echo "fetch filereport"
  curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -o "$FILEREPORT.part" "$FILEREPORT_URL"
  mv "$FILEREPORT.part" "$FILEREPORT"
else
  echo "filereport cache hit bytes=$(stat -c %s "$FILEREPORT")"
fi

export DOWNLOAD_DIR FILEREPORT
python3 -I - "$RECIPE_DIR/sources.tsv" <<'PY'
import csv
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

sources_path = Path(sys.argv[1])
download_dir = Path(os.environ["DOWNLOAD_DIR"])
filereport = Path(os.environ["FILEREPORT"])
EXPECTED_FILES = 10
EXPECTED_BYTES = 710_447_362
INSTRUMENT = "Ion GeneStudio S5 Plus"
MAX_ATTEMPTS = 8
BGZF_EOF = bytes.fromhex("1f8b08040000000000ff0600424302001b0003000000000000000000")

with sources_path.open(newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t"))
if len(sources) != EXPECTED_FILES or sum(int(r["submitted_bytes"]) for r in sources) != EXPECTED_BYTES:
    raise SystemExit("sources.tsv does not match the pinned file count / byte total")

with filereport.open(newline="") as handle:
    report = list(csv.DictReader(handle, delimiter="\t"))
if not report or "submitted_ftp" not in report[0]:
    raise SystemExit("filereport is not the expected ENA TSV")
listed = {}
for row in report:
    for path, size, md5 in zip(row["submitted_ftp"].split(";"), row["submitted_bytes"].split(";"),
                               row["submitted_md5"].split(";")):
        if path:
            listed[path] = (row["run_accession"], int(size), md5.lower(), row["instrument_model"], row["read_count"])
for src in sources:
    got = listed.get(src["submitted_path"])
    want = (src["run_accession"], int(src["submitted_bytes"]), src["submitted_md5"].lower(), INSTRUMENT,
            src["ena_read_count"])
    if got != want:
        raise SystemExit(f"filereport drift for {src['bam_file']}: {got} != {want}")
print(f"filereport ok: {len(sources)} pinned BAMs listed with matching run/size/md5/instrument/read_count")


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 22), b""):
            digest.update(chunk)
    return digest.hexdigest()


def first_block_is_bam(path: Path) -> bool:
    with path.open("rb") as handle:
        head = handle.read(18)
        if len(head) < 18 or head[:4] != b"\x1f\x8b\x08\x04" or head[12:14] != b"BC":
            return False
        bsize = struct.unpack_from("<H", head, 16)[0]
        handle.seek(0)
        block = handle.read(bsize + 1)
    xlen = struct.unpack_from("<H", block, 10)[0]
    try:
        payload = zlib.decompressobj(-15).decompress(block[12 + xlen:-8])
    except zlib.error:
        return False
    return payload[:4] == b"BAM\x01"


def has_eof_block(path: Path) -> bool:
    with path.open("rb") as handle:
        handle.seek(-len(BGZF_EOF), os.SEEK_END)
        return handle.read() == BGZF_EOF


def payload_ok(path: Path, src: dict) -> bool:
    if not path.is_file() or path.stat().st_size != int(src["submitted_bytes"]):
        return False
    return first_block_is_bam(path) and has_eof_block(path) and md5_file(path) == src["submitted_md5"].lower()


def fetch(src: dict, target: Path) -> None:
    size = int(src["submitted_bytes"])
    part = target.with_name(target.name + ".part")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        # https://ftp.sra.ebi.ac.uk intermittently fails (proxy 503 / 403 pages);
        # alternate ftp:// and http:// (integrity is enforced by size + MD5).
        scheme = "ftp" if attempt % 2 == 1 else "http"
        url = f"{scheme}://{src['submitted_path']}"
        if part.exists():
            with part.open("rb") as handle:
                lead = handle.read(4)
            if part.stat().st_size > size or (len(lead) == 4 and lead != b"\x1f\x8b\x08\x04"):
                print(f"  discard invalid partial {part.name} bytes={part.stat().st_size}")
                part.unlink()
        have = part.stat().st_size if part.exists() else 0
        if have < size:
            print(f"  attempt {attempt} {url} resume_from={have}")
            rc = subprocess.run(
                ["curl", "-fL", "-sS", "-C", "-", "--retry", "10", "--retry-delay", "5",
                 "--speed-limit", "1024", "--speed-time", "120", "-o", str(part), url],
                check=False,
            ).returncode
            if rc != 0:
                print(f"  curl rc={rc}; retrying")
                time.sleep(min(60, 5 * attempt))
                continue
        if not part.exists() or part.stat().st_size != size:
            print(f"  size mismatch {part.stat().st_size if part.exists() else 0} != {size}; retrying")
            continue
        if not first_block_is_bam(part) or not has_eof_block(part):
            print("  not a complete BGZF BAM (magic or EOF block); discarding")
            part.unlink()
            continue
        got_md5 = md5_file(part)
        if got_md5 != src["submitted_md5"].lower():
            print(f"  md5 mismatch {got_md5}; discarding")
            part.unlink()
            continue
        part.replace(target)
        return
    raise SystemExit(f"failed to fetch {src['bam_file']} after {MAX_ATTEMPTS} attempts")


inventory = []
for index, src in enumerate(sources, 1):
    target = download_dir / src["bam_file"]
    if payload_ok(target, src):
        print(f"[{index}/{len(sources)}] cache hit {src['bam_file']} bytes={src['submitted_bytes']}")
    else:
        print(f"[{index}/{len(sources)}] fetch {src['bam_file']} ({src['run_accession']}) bytes={src['submitted_bytes']}")
        if target.exists():
            target.unlink()
        fetch(src, target)
        print(f"  ok {src['bam_file']} md5={src['submitted_md5']}")
    inventory.append({k: src[k] for k in ("bam_file", "run_accession", "submitted_bytes", "submitted_md5", "ena_read_count")})

total = sum(int(r["submitted_bytes"]) for r in inventory)
if len(inventory) != EXPECTED_FILES or total != EXPECTED_BYTES:
    raise SystemExit("aggregate inventory mismatch")
(download_dir / "download_inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")
print(f"download complete files={len(inventory)} bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
